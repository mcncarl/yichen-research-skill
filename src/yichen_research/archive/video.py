"""Download the video or audio of one public page with yt-dlp, without cookies, plugins or playlists.

yt-dlp first describes the page. Every address it selected must belong to the platform's own media hosts. The
download then replays exactly that checked description, so it cannot pick a different or freshly resolved address.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
import urllib.parse
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from ..providers.social_free.http_utils import (_check_resolved_host, _proxies_for, _ytdlp_reason, PublicTransportError,
                                                resolve_binary, sensitive_argument, tool_environment,
                                                validate_public_url, ytdlp_command)
from .files import SaveError
from .media import MAX_VIDEO_BYTES

VIDEO_HOSTS: Dict[str, Tuple[str, ...]] = {
    "youtube": ("googlevideo.com",),
    "bilibili": ("bilivideo.com", "bilivideo.cn", "upos-hz-mirrorakam.akamaized.net"),
    "weibo": ("weibocdn.com", "video.weibo.com", "sinaimg.cn"),
    "tiktok": ("tiktok.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com", "tiktokv.com"),
    "reddit": ("v.redd.it",),
    "instagram": ("cdninstagram.com", "fbcdn.net"),
    "threads": ("cdninstagram.com", "fbcdn.net"),
    "facebook": ("fbcdn.net",),
    "linkedin": ("licdn.com",),
    "zhihu": ("vzuu.com", "zhimg.com"),
    "xiaohongshu": ("xhscdn.com",),
}
# 1080p keeps a research copy readable without filling the disk with 4K streams.
FORMATS = {"video": "bv*[height<=1080]+ba/b[height<=1080]/b", "audio": "ba[ext=m4a]/ba/b"}
DESCRIBE_SECONDS = 180
DOWNLOAD_SECONDS = 2 * 60 * 60
POLL_SECONDS = 2.0


def _largest(folder: Path) -> int:
    sizes = [0]
    for entry in os.scandir(folder):
        try:
            if entry.is_file(follow_symlinks=False):
                sizes.append(entry.stat(follow_symlinks=False).st_size)
        except OSError:
            continue
    return max(sizes)


def _stop(process: Any) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (OSError, AttributeError):  # no process groups on Windows
        process.kill()
    process.communicate()


_held: Optional[List[int]] = None  # signals that arrive while a program is being started


def _leave(number: int, _frame: Any = None) -> None:
    if _held is not None:  # between fork and return nobody could stop the new program yet
        _held.append(number)
        return
    raise KeyboardInterrupt if number == signal.SIGINT else SystemExit(128 + number)


@contextmanager
def stop_signals() -> Iterator[None]:
    """Raise when this process is told to end, so the tool it started ends with it."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    names = [getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)]
    # nohup, background jobs and callers with a handler of their own keep what they chose.
    usual = {signal.SIG_DFL, signal.default_int_handler, _leave}
    before = {number: signal.signal(number, _leave) for number in names if signal.getsignal(number) in usual}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def run_tool(argv: List[str], timeout: float, text: Optional[str] = None, watch: Optional[Path] = None,
             env: Optional[Dict[str, str]] = None) -> Tuple[int, str, str]:
    """Run a local tool with a wall-clock limit and a size cap on whatever it writes. Tests replace this function."""
    with stop_signals():
        return _run(argv, timeout, text, watch, env)


def _run(argv: List[str], timeout: float, text: Optional[str], watch: Optional[Path],
         env: Optional[Dict[str, str]]) -> Tuple[int, str, str]:
    global _held
    process, _held = None, []
    try:
        process = subprocess.Popen(argv, env=env or tool_environment(), text=True, start_new_session=True,
                                   stdin=subprocess.PIPE if text is not None else subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except (OSError, ValueError) as exc:
        raise SaveError("tool_unavailable", "The local tool could not be started.") from exc
    finally:
        waiting, _held = _held, None
        if waiting and process is None:
            _leave(waiting[0])
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _stop(process)
            raise SaveError("timeout", "The local tool did not finish within the time limit.")
        try:
            if waiting:
                _leave(waiting.pop())
            out, err = process.communicate(text, timeout=min(POLL_SECONDS, remaining))
            return process.returncode, out or "", err or ""
        except subprocess.TimeoutExpired:
            text = None  # already queued. communicate keeps unsent input across retries
            if watch is not None and _largest(watch) > MAX_VIDEO_BYTES:
                _stop(process)
                raise SaveError("video_too_large", "The video exceeds 4 GiB.") from None
        except BaseException:  # interrupted. The tool has its own process group and would keep running
            _stop(process)
            raise


def _base(platform: str) -> List[str]:
    prefix = ytdlp_command()
    if not prefix:
        raise SaveError("yt_dlp_missing", "yt-dlp is needed for this video. Install it, then run doctor.")
    argv = [*prefix, "--ignore-config", "--no-plugin-dirs", "--no-playlist", "--no-cookies", "--no-cookies-from-browser",
            "--no-cache-dir", "--no-warnings", "--use-extractors", "default,-generic", "--socket-timeout", "30",
            "--max-filesize", "4G"]
    node = resolve_binary("node") if platform == "youtube" else ""
    return argv + (["--js-runtimes", "node:" + node] if node else [])


def _call(argv: List[str], timeout: float, **options: Any) -> str:
    code, out, err = run_tool(argv, timeout, **options)
    if code and "no such option: --js-runtimes" in err:  # an older yt-dlp
        at = argv.index("--js-runtimes")
        code, out, err = run_tool(argv[:at] + argv[at + 2:], timeout, **options)
    if code and "no such option" in err:
        raise SaveError("yt_dlp_outdated", "This yt-dlp is too old for a safe download. Update it, then run doctor.")
    if code:
        reason = _ytdlp_reason(err)
        if reason == "bot_check":
            raise SaveError("login_required", "The platform asked yt-dlp to sign in. Public downloads never do.")
        raise SaveError("rate_limited" if reason == "rate_limited" else "video_unavailable",
                        "yt-dlp could not read this public video.")
    return out


def _check(url: Any, platform: str, seen: set) -> None:
    parts = urllib.parse.urlsplit(url) if isinstance(url, str) else None
    host = (parts.hostname or "").lower().rstrip(".") if parts else ""
    if (not parts or parts.scheme != "https" or "@" in parts.netloc
            or not any(host == suffix or host.endswith("." + suffix) for suffix in VIDEO_HOSTS.get(platform, ()))):
        raise SaveError("host_not_allowed", "yt-dlp selected media outside this platform's own hosts.")
    if host in seen:
        return
    try:
        _check_resolved_host(host, parts.port or 443, required=not _proxies_for(url))
    except (ValueError, PublicTransportError) as exc:
        raise SaveError("non_public_host", "The media host does not resolve to a public address.") from exc
    seen.add(host)


def _bind(info: Any, platform: str) -> Dict[str, Any]:
    """Keep only the selected formats and verify every address they contain."""
    if not isinstance(info, dict) or info.get("_type") in {"playlist", "multi_video"} or not info.get("id"):
        raise SaveError("video_unavailable", "The page holds no single public video.")
    chosen = info.get("requested_formats") or [info]
    ids = {str(item.get("format_id")) for item in chosen if isinstance(item, dict)}
    kept = [item for item in info.get("formats") or chosen if isinstance(item, dict) and str(item.get("format_id")) in ids]
    if not kept:
        raise SaveError("video_unavailable", "yt-dlp did not list its selected formats.")
    seen: set = set()
    for item in [*kept, *([info] if info.get("url") else [])]:
        for key in ("url", "manifest_url", "fragment_base_url"):
            if key == "url" or item.get(key) is not None:
                _check(item.get(key), platform, seen)
        for fragment in item.get("fragments") or []:
            address = (fragment.get("url") or fragment.get("path")) if isinstance(fragment, dict) else None
            if address is not None:  # a path is joined to the base the same way yt-dlp does it
                _check(urllib.parse.urljoin(item.get("fragment_base_url") or item.get("url") or "", str(address)), platform, seen)
    sizes = [item.get("filesize") or item.get("filesize_approx") for item in chosen if isinstance(item, dict)]
    if all(isinstance(size, (int, float)) for size in sizes) and sum(sizes) > MAX_VIDEO_BYTES:
        raise SaveError("video_too_large", "The video exceeds 4 GiB.")
    # Without webpage_url, yt-dlp cannot fall back to reading the page again.
    bound = {key: value for key, value in info.items() if key not in {"webpage_url", "requested_formats"}}
    bound["formats"] = kept
    return bound


def save_page_media(url: str, platform: str, folder: Path, kind: str = "video") -> Path:
    """Store the page's video (up to 1080p) or its audio in folder. Return the finished file."""
    if platform not in VIDEO_HOSTS or sensitive_argument(url):
        raise SaveError("unsupported_video", "Video downloads are not available for this link.")
    try:
        validate_public_url(url, enforce_allowlist=True)
    except ValueError as exc:
        raise SaveError("unsupported_url", "Use a public link on the platform itself.") from exc
    if os.path.expandvars(os.path.expanduser(str(folder))) != str(folder):  # yt-dlp would write somewhere else
        raise SaveError("output_unavailable", "Choose an output directory without $NAME, %NAME% or ~ in its path.")
    base = _base(platform)
    try:
        info = json.loads(_call([*base, "--format", FORMATS[kind], "--skip-download", "--dump-single-json", "--", url],
                                DESCRIBE_SECONDS))
    except ValueError as exc:
        raise SaveError("video_unavailable", "yt-dlp returned no usable description.") from exc
    bound = _bind(info, platform)
    out = _call([*base, "--no-overwrites", "--no-write-info-json", "--no-write-comments", "--no-write-playlist-metafiles",
                 "--format", FORMATS[kind], *(["--merge-output-format", "mp4"] if kind == "video" else []),
                 "--paths", f"home:{folder}", "--output", kind + ".%(ext)s", "--print", "after_move:filepath",
                 "--no-simulate", "--load-info-json", "-"],
                DOWNLOAD_SECONDS, text=json.dumps(bound, ensure_ascii=True), watch=folder)
    root = folder.resolve()
    files = [Path(line.strip()) for line in out.splitlines() if line.strip()]
    files = [path.resolve() for path in files if path.is_file() and not path.is_symlink()]
    if len(files) != 1 or files[0].parent != root or not files[0].stat().st_size:
        raise SaveError("video_unavailable", "yt-dlp did not produce exactly one media file.")
    return files[0]
