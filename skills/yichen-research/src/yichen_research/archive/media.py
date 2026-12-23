"""Download public images and MP4 files. Each platform may only be served by its own media hosts."""

from __future__ import annotations

import http.client
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..providers.social_free.http_utils import (DEFAULT_UA, _check_resolved_host, _note_network_failure,
                                                PublicTransportError, proxy_opener)
from .files import SaveError, finish_part, write_bytes

MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGES = 200
MAX_VIDEO_BYTES = 4 * 1024 ** 3
WORKERS = 4
PAGE_PAUSES, MEDIA_PAUSES = (1.0,), (1.0, 3.0)  # seconds before each repeat
TRANSIENT = frozenset({"network_error", "timeout", "incomplete_download"})

# Suffixes seen serving each platform's public media. Anything else stays a link in the saved text.
MEDIA_HOSTS: Dict[str, Tuple[str, ...]] = {
    "wechat": ("mmbiz.qpic.cn", "res.wx.qq.com"),
    "x": ("pbs.twimg.com", "video.twimg.com"),
    "weibo": ("sinaimg.cn", "weibocdn.com"),
    "xiaohongshu": ("xhscdn.com",),
    "bilibili": ("hdslb.com", "bilivideo.com", "bilivideo.cn"),
    "zhihu": ("zhimg.com",),
    "kuaishou": ("yximgs.com", "kwaicdn.com"),
    "douyin": ("douyinpic.com", "byteimg.com"),
    "youtube": ("ytimg.com",),
    "reddit": ("i.redd.it", "preview.redd.it", "external-preview.redd.it", "v.redd.it"),
    "tiktok": ("tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com"),
    "instagram": ("cdninstagram.com", "fbcdn.net"),
    "threads": ("cdninstagram.com", "fbcdn.net"),
    "facebook": ("fbcdn.net",),
    "linkedin": ("licdn.com",),
}
REFERERS = {"wechat": "https://mp.weixin.qq.com/", "weibo": "https://weibo.com/", "bilibili": "https://www.bilibili.com/",
            "zhihu": "https://www.zhihu.com/", "xiaohongshu": "https://www.xiaohongshu.com/"}
# SVG is left out on purpose. A local SVG can carry script.
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/jpg": ".jpg", "image/pjpeg": ".jpg", "image/png": ".png",
               "image/gif": ".gif", "image/webp": ".webp", "image/bmp": ".bmp", "image/avif": ".avif",
               "image/heic": ".heic", "image/heif": ".heic"}
IMAGE_MAGIC = ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG\r\n\x1a\n", ".png"), (b"GIF87a", ".gif"),
               (b"GIF89a", ".gif"), (b"BM", ".bmp"))
VIDEO_TYPES = {"video/mp4", "application/octet-stream", "binary/octet-stream"}
# Query names that identify a page or an image variant. Any other one may be a signature, a session or a share token.
# Those are used in memory only and never written down.
_RECORDED_NAMES = frozenset({"__biz", "mid", "idx", "sn", "v", "list", "p", "id", "fbid", "story_fbid", "layerid", "modal_id",
                             "vid", "aweme_id", "photoId", "objectId", "feedId", "eid", "type", "format", "name", "wx_fmt",
                             "action", "album_id", "hid", "voice_id", "q", "query", "keyword", "topic"})


def approved(url: Any, platform: str) -> Optional[str]:
    """The https address to fetch, or None when this platform does not serve media from that host."""
    if not isinstance(url, str) or not url.strip() or re.search(r"[\s\x00-\x1f\\]", url.strip()):
        return None
    value = url.strip()
    if value.startswith("//"):
        value = "https:" + value
    try:
        parts = urllib.parse.urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").lower().rstrip(".")
    if (parts.scheme.lower() not in {"http", "https"} or "@" in parts.netloc or port not in {None, 80, 443}
            or not any(host == suffix or host.endswith("." + suffix) for suffix in MEDIA_HOSTS.get(platform, ()))):
        return None
    # Some hosts put readable names into the path. HTTP needs them percent-encoded.
    path, query = (urllib.parse.quote(part, safe="/%:@!$&'()*+,;=~?-._") for part in (parts.path, parts.query))
    return urllib.parse.urlunsplit(("https", host, path, query, ""))


def recorded(url: str) -> str:
    """The address as written to disk and shown to the user."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    kept = [chunk for chunk in parts.query.split("&")
            if urllib.parse.unquote(chunk.partition("=")[0]) in _RECORDED_NAMES]
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "&".join(kept), ""))


class _MediaRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 3

    def __init__(self, platform: str) -> None:
        self.platform = platform

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        target = approved(urllib.parse.urljoin(req.full_url, newurl), self.platform)
        if target is None:
            fp.close()
            raise SaveError("redirect_rejected", "The media host redirected to an unapproved address.")
        _guard(target)
        return super().redirect_request(req, fp, code, msg, headers, target)


def _guard(url: str) -> None:
    """Refuse media hosts that resolve to a private address. A proxy resolves names itself."""
    _, proxied = proxy_opener(url)
    try:
        _check_resolved_host(urllib.parse.urlsplit(url).hostname or "", 443, required=not proxied)
    except ValueError as exc:
        raise SaveError("non_public_host", "The media host does not resolve to a public address.") from exc


def open_media(url: str, platform: str, headers: Dict[str, str], timeout: float) -> Any:
    """Network seam. Tests replace this function."""
    _guard(url)
    opener, _ = proxy_opener(url, _MediaRedirects(platform))
    return opener.open(urllib.request.Request(url, headers=headers, method="GET"), timeout=timeout)


def _open(url: str, platform: str, accept: str, timeout: float) -> Any:
    headers = {"User-Agent": DEFAULT_UA, "Accept": accept}
    if platform in REFERERS:
        headers["Referer"] = REFERERS[platform]
    try:
        return open_media(url, platform, headers, timeout)
    except SaveError:
        raise
    except urllib.error.HTTPError as exc:
        exc.close()
        raise SaveError("rate_limited" if exc.code == 429 else "http_error", f"The media host answered HTTP {exc.code}.",
                        http_status=exc.code) from None
    except (PublicTransportError, OSError, http.client.HTTPException) as exc:
        raise _transport(exc, url) from None


def _transport(exc: BaseException, url: str) -> SaveError:
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return SaveError("timeout", "The media host did not finish in time.")
    _note_network_failure(url)
    return SaveError("network_error", "The media host could not be reached.")


def _declared(response: Any) -> Optional[int]:
    raw = (response.headers.get("Content-Length") or "").strip()
    encoding = (response.headers.get("Content-Encoding") or "").strip().lower()
    return int(raw) if raw.isdigit() and encoding in {"", "identity"} else None


def _type(response: Any) -> str:
    return (response.headers.get("Content-Type") or "").partition(";")[0].strip().lower()


def image_extension(content_type: str, body: bytes) -> Optional[str]:
    if content_type in IMAGE_TYPES:
        return IMAGE_TYPES[content_type]
    if content_type in {"", "application/octet-stream", "binary/octet-stream"}:
        for magic, extension in IMAGE_MAGIC:
            if body.startswith(magic):
                return extension
        if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
            return ".webp"
    return None


def fetch_image(url: str, platform: str, timeout: float = 30.0) -> Tuple[str, bytes]:
    """One complete image in memory, or a reason why it was not usable."""
    with _open(url, platform, "image/avif,image/webp,image/*;q=0.8", timeout) as response:
        expected = _declared(response)
        if expected is not None and expected > MAX_IMAGE_BYTES:
            raise SaveError("image_too_large", "The image exceeds 20 MiB.")
        try:
            body = response.read(MAX_IMAGE_BYTES + 1)
        except (OSError, http.client.HTTPException) as exc:
            raise _transport(exc, url) from None
        content_type = _type(response)
    if len(body) > MAX_IMAGE_BYTES:
        raise SaveError("image_too_large", "The image exceeds 20 MiB.")
    if not body or (expected is not None and len(body) != expected):
        raise SaveError("incomplete_download", "The image arrived empty or cut short.")
    extension = image_extension(content_type, body)
    if extension is None:
        raise SaveError("unexpected_type", "The response is not a supported bitmap image.")
    return extension, body


def retry(call: Any, pauses: Tuple[float, ...] = PAGE_PAUSES) -> Any:
    """Repeat a free read after a dropped connection. A refusal is final, and a slow host gets one second chance."""
    for number, pause in enumerate((*pauses, None)):
        try:
            return call()
        except SaveError as exc:
            if pause is None or exc.code not in TRANSIENT or (number and exc.code == "timeout"):
                raise
            time.sleep(pause)


def _image(index: int, src: Any, platform: str, folder: Path) -> str:
    """Fetch and write one image, so no more than a few are ever held in memory."""
    if index > MAX_IMAGES:
        raise SaveError("image_limit", f"Only the first {MAX_IMAGES} images are stored.")
    url = approved(src, platform)
    if url is None:
        raise SaveError("host_not_allowed", "This image is served from an unapproved host.")
    extension, body = retry(lambda: fetch_image(url, platform), MEDIA_PAUSES)
    (folder / "images").mkdir(mode=0o700, exist_ok=True)
    relative = f"images/{index:03d}{extension}"
    write_bytes(folder / relative, body)
    return relative


def save_images(urls: List[str], platform: str, folder: Path) -> Tuple[Dict[str, str], List[Dict[str, Any]]]:
    """Store images under folder/images. Return {original address: relative path} and one record per image.

    A few downloads run side by side and are numbered in reading order. One failure never stops the rest.
    Records keep the public address without its signature.
    """
    mapping: Dict[str, str] = {}
    records: List[Dict[str, Any]] = []
    pool = ThreadPoolExecutor(max_workers=WORKERS)
    try:
        jobs = [pool.submit(_image, index, src, platform, folder) for index, src in enumerate(urls, 1)]
        for index, (src, job) in enumerate(zip(urls, jobs), 1):
            record: Dict[str, Any] = {"index": index, "source": recorded(src) if isinstance(src, str) else "",
                                      "status": "failed"}
            records.append(record)
            try:
                relative = job.result()
            except SaveError as exc:
                record["reason"] = exc.code
                continue
            except OSError:
                record["reason"] = "write_failed"
                continue
            except Exception:  # an odd address costs one image, never the text
                record["reason"] = "unreadable_address"
                continue
            record.update(status="saved", path=relative)
            mapping[src] = relative
    except BaseException:  # interrupted. The text must reach the disk before a running download ends
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown(wait=True)
    return mapping, records


def save_video(url: Any, platform: str, path: Path, timeout: float = 60.0) -> Path:
    """Stream one direct MP4 into place through a .part file."""
    target = approved(url, platform)
    if target is None:
        raise SaveError("host_not_allowed", "This video is served from an unapproved host.")
    partial = path.with_name(path.name + ".part")
    # Only the connection is repeated. Once bytes arrive, a break leaves the .part file and is reported.
    with retry(lambda: _open(target, platform, "video/mp4", timeout), MEDIA_PAUSES) as response:
        if _type(response) not in VIDEO_TYPES:
            raise SaveError("unexpected_type", "The response is not an MP4 video.")
        expected = _declared(response)
        if expected is not None and expected > MAX_VIDEO_BYTES:
            raise SaveError("video_too_large", "The video exceeds 4 GiB.")
        written = 0
        try:
            with partial.open("xb") as handle:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_VIDEO_BYTES:
                        raise SaveError("video_too_large", "The video exceeds 4 GiB.")
                    handle.write(chunk)
        except FileExistsError as exc:
            raise SaveError("write_failed", "An unfinished download already uses this name.") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise _transport(exc, target) from None
    if not written or (expected is not None and written != expected):
        raise SaveError("incomplete_download", "The video arrived empty or cut short. The .part file was kept.")
    try:
        return finish_part(partial, path)
    except OSError as exc:
        raise SaveError("write_failed", "The video could not be given its final name.") from exc
