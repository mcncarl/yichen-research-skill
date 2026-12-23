"""The save command. Known public links, or results already fetched, become Markdown files with local media."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import __version__
from ..core.interface import NormalizedItem
from ..core.normalize import normalize_timestamp
from ..core.provenance import enforce, nested_limits
from ..providers.social_free.catalog import WRONG_LINK_HINTS, detect_platform_from_url, link_kind
from ..providers.social_free.discovery import PublicSourceError, classify
from ..providers.social_free.http_utils import PublicTransportError, network_report, redact_secrets
from . import companions, media, video, wechat, x_post
from .files import SaveError, describe, document, new_dir, safe_name, write_json, write_text

MAX_LINKS = 100
WECHAT_GAP = 1.5  # seconds between two article pages
BLOCK_LIMIT = 3
ALWAYS_VIDEO = {"youtube", "bilibili", "tiktok"}
# The reader only obtained a pointer to the work, not its text.
THIN = {"title", "snippet", "share_metadata", "embedded_card", "embed_link", "suggestion", "feed_title", "chart_title",
        "historical_link", "indexed_links", "live_room"}
_MEDIA_KEYS = re.compile(r"(?:image|video|audio|photo|subtitle|cover|play|media).*(?:url|urls)$|^(?:images|hdplay)$")


@dataclass
class Content:
    """One work ready to be written, whichever reader supplied it."""
    platform: str
    url: str
    item_id: str = ""
    title: Optional[str] = None
    author: Optional[str] = None
    handle: Optional[str] = None
    published_at: Optional[str] = None
    body: str = ""
    images: List[str] = field(default_factory=list)
    videos: List[str] = field(default_factory=list)
    page_video: bool = False
    transcript: Optional[str] = None
    problems: List[str] = field(default_factory=list)
    facts: Dict[str, Any] = field(default_factory=dict)
    localize: Optional[Callable[[Dict[str, str]], str]] = None

    def text(self, stored: Dict[str, str]) -> str:
        """Body with stored images pointing at local files. The rest keep a link without its signature."""
        if self.localize:
            return self.localize(stored)
        text = self.body
        for src in self.images:
            text = text.replace(f"]({src})", f"]({stored.get(src) or media.recorded(src)})")
        return text


def register(sub: Any, shared: Any) -> None:
    cmd = sub.add_parser("save", parents=[shared],
                         help="Save known public links as local Markdown with images and optional video")
    cmd.add_argument("urls", nargs="*", help="Exact public post, article or video links")
    cmd.add_argument("--input-file", metavar="LINKS_TXT", help="One link per line, such as an exported bookmark list")
    cmd.add_argument("--from-results", metavar="RESULTS_JSON",
                     help="Write results you already fetched. Nothing is requested again unless --media is given")
    cmd.add_argument("--output-dir", help="New directory for this run. An existing one is never reused")
    cmd.add_argument("--media", choices=("none", "images", "all"),
                     help="images (default for links), all (adds video up to 1080p), none (default for results)")
    cmd.add_argument("--transcribe", choices=companions.ENGINES,
                     help="Transcribe videos without captions through an installed yichen-asr. stepfun uses your paid key")
    cmd.add_argument("--limit", type=int, default=20, help="Refuse to start with more links than this (1 to 100)")
    cmd.add_argument("--preview", action="store_true", help="Offline. Show the route and recipients of every link")


def route(url: str) -> Tuple[str, str, str]:
    """(platform, reader, reason). An empty reader means the link cannot be saved here."""
    platform = detect_platform_from_url(url)
    host = re.sub(r"^https?://([^/?#]*).*$", r"\1", url.strip(), flags=re.I | re.S).lower()
    if host in {"xiaoyuzhoufm.com", "www.xiaoyuzhoufm.com"}:
        return "xiaoyuzhou", "", "companion_needed"
    if not platform:
        return "web", "", "ordinary_page"
    if platform == "x" and host.endswith(("x.com", "twitter.com")):
        try:
            x_post.parse(url)
        except SaveError:
            return "x", "", "wrong_link_type"
        return "x", "fxtwitter", ""
    if platform == "wechat":
        try:
            wechat.normalize_article_url(url)
        except SaveError:
            return "wechat", "", "wrong_link_type"
        return "wechat", "article_page", ""
    if link_kind(platform, url) == "profile":
        return platform, "", "wrong_link_type"
    return platform, "public_reader", ""


REASONS = {
    "companion_needed": "小宇宙单集要下载音频再转写，请用 yichen-content-archive。",
    "ordinary_page": "普通网页由当前 Agent 直接读取并保存，本命令只处理 16 个社媒平台。",
    "wrong_link_type": WRONG_LINK_HINTS["profile"],
}


def _recipients(platform: str, reader: str, want: str) -> List[str]:
    names = {"fxtwitter": ["api.fxtwitter.com"], "article_page": ["mp.weixin.qq.com"],
             "public_reader": [platform + " public pages and the sources listed by the sources command"]}.get(reader, [])
    if reader and want != "none":
        names = names + [suffix for suffix in media.MEDIA_HOSTS.get(platform, ())]
    if reader and want == "all" and platform in video.VIDEO_HOSTS:
        names = names + ["yt-dlp (local program)"]
    return names


def _from_item(item: NormalizedItem) -> Content:
    extra = item.extra
    images = [u for u in extra.get("image_urls") or [] if isinstance(u, str)]
    direct = extra.get("video_url") if isinstance(extra.get("video_url"), str) else None
    scope = extra.get("content_scope")
    text = (item.text or "").strip()
    body = "\n\n".join(part for part in (text, "\n\n".join(f"![]({src})" for src in images)) if part)
    return Content(
        platform=item.platform, url=item.canonical_url or "", item_id=str(item.item_id or ""), title=item.title,
        author=item.author_name, handle=item.author_handle, published_at=item.published_at, body=body, images=images,
        videos=[direct] if direct else [], page_video=item.platform in ALWAYS_VIDEO or bool(direct),
        transcript=(item.transcript or "").strip() or None,
        problems=["reader:" + scope] if scope in THIN else [],
        facts={"item_type": item.item_type, "content_scope": scope, "metrics": {k: v for k, v in item.metrics.items() if v is not None},
               "read_with": extra.get("public_source") or item.provider_id,
               **{k: extra[k] for k in ("tags", "duration", "length_seconds", "ip_location", "source_chain", "source_credit",
                                        "usage_restricted", "non_commercial_only") if extra.get(k)}})


def _comments(items: List[NormalizedItem]) -> Content:
    """Comments are one readable document, not one file each."""
    lines = []
    for item in items:
        likes = item.metrics.get("likes")
        meta = "，".join(str(part) for part in (item.published_at, f"{likes} 赞" if likes is not None else None) if part)
        lines.append(f"- **{item.author_name or item.author_handle or '匿名'}**{f'（{meta}）' if meta else ''}："
                     + re.sub(r"\s+", " ", item.text or "").strip())
    first = items[0]
    return Content(platform=first.platform, url=first.extra.get("post_url") or first.canonical_url or "",
                   item_id="comments", title=f"评论 {len(items)} 条", body="\n".join(lines),
                   facts={"item_type": "comments", "count": len(items)})


def _read(url: str, platform: str, reader: str, provider: Any) -> Content:
    """One work, with a single repeat after a dropped connection."""
    def once() -> Content:
        try:
            return _read_once(url, platform, reader, provider)
        except PublicTransportError as exc:  # its message names the host and proxy state, never the full link
            raise SaveError("timeout" if exc.is_timeout else "network_error", str(exc)) from exc
    return media.retry_once(once)


def _read_once(url: str, platform: str, reader: str, provider: Any) -> Content:
    if reader == "article_page":
        article, page = wechat.read(url, provider.transport)
        return Content(platform=platform, url=article.canonical_url, item_id=article.identity[0], title=page.title,
                       author=page.account_name or page.author, published_at=page.published_at, body=page.markdown,
                       images=page.images, localize=lambda stored: wechat.localized(page, stored),
                       facts={"item_type": page.content_type, "byline": page.author, "embedded_videos": page.videos,
                              "read_with": "direct"})
    if reader == "fxtwitter":
        post = x_post.render(x_post.read(url, provider.transport))
        if not post["body"] and not post["videos"]:
            raise SaveError("empty_result", "The public copy of this post holds no text or media.")
        return Content(platform=platform, url=post["url"], item_id=post["id"], title=post["title"], author=post["author_name"],
                       handle=post["author_handle"], published_at=normalize_timestamp(post["created_timestamp"]),
                       body=post["body"], images=post["images"], videos=post["videos"], problems=post["problems"],
                       facts={"item_type": post["kind"], "metrics": post["metrics"], "read_with": "fx"})
    envelope = provider.fetch("post", [url], include_media=True, include_transcript=platform in {"youtube", "bilibili", "xiaohongshu"})
    if not envelope.items:
        error = (envelope.errors or [{}])[0]
        code = {"public_timeout": "timeout", "public_fetch_failed": "network_error"}.get(error.get("code"), error.get("code"))
        message = redact_secrets(error.get("message") or "No public content was returned.")
        raise SaveError("network_error" if "Network error" in message else str(code or "empty_result"), message)
    return _from_item(envelope.items[0])


def _transcript(content: Content, folder: Path, saved: List[Path], engine: str) -> Tuple[str, Dict[str, Any]]:
    source = next((path for path in saved if path.suffix.lower() in {".mp4", ".m4a", ".webm", ".mkv"}), None)
    if source is None:
        source = video.save_page_media(content.url, content.platform, folder, "audio")
        saved.append(source)
    return companions.transcribe(source, folder, engine, content.title or "")


def _store(content: Content, run_dir: Path, number: int, want: str, engine: Optional[str]) -> Dict[str, Any]:
    """Write one work. Text comes first, so a failed image or video never costs the text."""
    label = safe_name(content.title, content.item_id or "post", chars=40, size=110)
    folder = new_dir(run_dir / f"{number:03d}-{content.platform}-{label}")
    stored, records, saved, problems = {}, [], [], list(content.problems)
    if want != "none" and content.images:
        stored, records = media.save_images(content.images, content.platform, folder)
        if len(stored) < len(set(content.images)):
            problems.append("images_incomplete")
    if want == "all" and (content.videos or content.page_video):
        try:
            if content.platform == "x" or (content.videos and content.platform not in ALWAYS_VIDEO):
                for index, src in enumerate(content.videos, 1):
                    saved.append(media.save_video(src, content.platform, folder / f"video{'' if index == 1 else '-' + str(index)}.mp4"))
            else:
                saved.append(video.save_page_media(content.url, content.platform, folder))
        except SaveError as exc:
            problems.append("video:" + exc.code)
    transcript, voice, install = content.transcript, None, None
    if engine and not transcript and (content.videos or content.page_video):
        try:
            transcript, voice = _transcript(content, folder, saved, engine)
        except SaveError as exc:
            problems.append("transcript:" + exc.code)
            install = exc.details.get("install")
    fields = [("title", content.title), ("platform", content.platform), ("author", content.author),
              ("author_handle", content.handle), ("published_at", content.published_at), ("source", content.url),
              ("saved_at", datetime.now().astimezone().isoformat(timespec="seconds")), ("incomplete", problems)]
    body = content.text(stored)
    if saved:
        body += "\n\n" + "\n".join(f"[{path.name}](./{path.name})" for path in saved)
    if transcript:
        body += "\n\n## 文字稿\n\n" + transcript
    write_text(folder / "content.md", document(fields, content.title, body))
    write_json(folder / "metadata.json", {
        "platform": content.platform, "id": content.item_id, "source": content.url, "title": content.title,
        "author": content.author, "author_handle": content.handle, "published_at": content.published_at,
        **{key: value for key, value in content.facts.items() if value not in (None, "", [], {})},
        "images": records, "transcript": {"source": "yichen-asr", **voice} if voice else ("captions" if transcript else None),
        "incomplete": problems})
    files = [describe(path, run_dir) for path in sorted(folder.rglob("*")) if path.is_file() and not path.is_symlink()]
    return {"status": "partial" if problems else "saved", "title": content.title, "path": folder.name,
            "files": files, "has_transcript": bool(transcript),
            "video": bool(content.videos or content.page_video), **({"incomplete": problems} if problems else {}),
            **({"install": install} if install else {})}


def _index(payload: Dict[str, Any]) -> str:
    names = {"saved": "已保存", "partial": "部分保存", "failed": "失败", "unsupported": "不支持", "skipped": "重复，已跳过"}
    lines = ["| # | 状态 | 平台 | 内容 | 说明 |", "| --- | --- | --- | --- | --- |"]
    for row in payload["items"]:
        title = re.sub(r"[|\[\]\s]+", " ", row.get("title") or row.get("source") or "").strip()[:80]
        link = f"[{title or '打开'}]({row['path'].replace(' ', '%20').replace('(', '%28').replace(')', '%29')}/content.md)" if row.get("path") else title
        note = row.get("message") or "、".join(row.get("incomplete") or []) or ""
        lines.append(f"| {row['input']} | {names[row['status']]} | {row['platform']} | {link} | {note.replace('|', ' ')[:160]} |")
    return document([("saved_at", payload["saved_at"]), ("version", __version__)], "保存记录", "\n".join(lines))


def _follow_up(rows: List[Dict[str, Any]], engine: Optional[str]) -> Dict[str, Any]:
    """Say once what is missing and which choices exist. Nothing is quoted, installed or bought here."""
    silent = [row["input"] for row in rows if row.get("video") and not row.get("has_transcript")]
    out: Dict[str, Any] = {}
    if silent:
        out["missing_transcripts"] = {
            "inputs": silent,
            "local": ("--transcribe whisper (free, needs the yichen-asr Skill)" if not engine else "Check the transcript reason of each input."),
            "install": companions.ASR_INSTALL if companions.find_asr() is None else None,
            "paid": "SocialBatchAPI can transcribe public links per minute. Quote first with "
                    "quote --action post --target <link> --include-transcript."}
        out["missing_transcripts"] = {k: v for k, v in out["missing_transcripts"].items() if v is not None}
    if any(row.get("reason") == "companion_needed" or (row["platform"] == "douyin" and row.get("video") is not None
                                                       and "video.mp4" not in str(row.get("files"))) for row in rows):
        out["companion"] = {"for": "Douyin video files, Xiaoyuzhou episodes and whole-site archives",
                            "install": companions.ARCHIVE_INSTALL}
    return out


def _load(name: str, load_item: Callable[[Dict[str, Any]], NormalizedItem], commercial: bool) -> List[Content]:
    raw = json.loads(Path(name).expanduser().read_text(encoding="utf-8"))
    rows = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(rows, list) or not rows:
        raise ValueError("The results file must contain a non-empty items list.")
    enforce(nested_limits(raw), commercial)
    items = [load_item(row) for row in rows if isinstance(row, dict)]
    for item in items:
        enforce(item.extra, commercial)
    comments = [item for item in items if item.item_type == "comment"]
    contents = [_from_item(item) for item in items if item.item_type != "comment"]
    return contents + ([_comments(comments)] if comments else [])


def run(args: Any, *, load_item: Callable[[Dict[str, Any]], NormalizedItem], provider: Callable[[], Any]) -> Tuple[int, Dict[str, Any]]:
    commercial = bool(getattr(args, "commercial", False))
    strict = commercial or bool(getattr(args, "platform_only", False))
    if args.tier not in {"auto", "free"} or getattr(args, "allow_source", None) or getattr(args, "state_file", None):
        raise ValueError("save reads known public links for free. Use it without other tiers, sharing options or cursors.")
    if args.from_results and (args.urls or args.input_file):
        raise ValueError("Use either links or --from-results.")
    if args.from_results and args.preview:
        raise ValueError("--preview applies to links.")
    if not 1 <= args.limit <= MAX_LINKS:
        raise ValueError(f"limit must be between 1 and {MAX_LINKS}.")
    if args.transcribe and strict:
        raise ValueError("--transcribe runs an external program. Do not combine it with platform-only or commercial mode.")
    want = args.media or ("none" if args.from_results else "images")
    loaded = _load(args.from_results, load_item, commercial) if args.from_results else []
    links = [] if loaded else [*args.urls, *(companions.read_links(args.input_file) if args.input_file else [])]
    if not links and not loaded:
        raise ValueError("Give at least one public link, --input-file or --from-results.")
    if max(len(links), len(loaded)) > args.limit:
        raise ValueError(f"{max(len(links), len(loaded))} items exceed --limit {args.limit}. Raise it up to {MAX_LINKS} or split the input.")
    if args.preview:
        rows = []
        for number, url in enumerate(links, 1):
            platform, reader, reason = route(url)
            rows.append({"input": number, "source": media.recorded(url), "platform": platform,
                         "route": reader or None, "recipients": _recipients(platform, reader, want),
                         **({"reason": reason, "message": REASONS[reason]} if reason else {})})
        return 0, {"action": "save", "mode": "offline_preview", "media": want, "items": rows}

    stamp = datetime.now().astimezone()
    run_dir = new_dir(Path(args.output_dir) if args.output_dir else Path.cwd() / f"yichen-saved-{stamp:%Y%m%d-%H%M%S}")
    rows, seen, blocked, waited = [], {}, 0, False
    reader_of = provider() if links or want != "none" else None
    for number, target in enumerate(loaded or links, 1):
        content = target if isinstance(target, Content) else None
        platform, reader, reason = (content.platform, "saved_results", "") if content else route(target)
        row: Dict[str, Any] = {"input": number, "platform": platform,
                               "source": content.url if content else media.recorded(target)}
        rows.append(row)
        if reason:
            row.update(status="unsupported", reason=reason, message=REASONS[reason])
            continue
        try:
            if content is None:
                if strict and reader == "fxtwitter":
                    raise SaveError("source_restricted", "X posts are read through FxTwitter, which this mode disables.")
                if platform == "wechat":
                    if blocked >= BLOCK_LIMIT:
                        raise SaveError("stopped_after_blocking", "Several articles in a row were blocked. Try again later.")
                    if waited:
                        time.sleep(WECHAT_GAP)
                    waited = True
                content = _read(target, platform, reader, reader_of)
                blocked = 0 if platform == "wechat" else blocked
            row["source"] = content.url or row["source"]
            if row["source"] and row["source"] in seen:
                row.update(status="skipped", reason="duplicate", message=f"与第 {seen[row['source']]} 条相同")
                continue
            seen[row["source"]] = number
            if strict and want == "all" and platform in video.VIDEO_HOSTS and not content.videos:
                content.page_video = False
                content.problems.append("video:source_restricted")
            row.update(_store(content, run_dir, number, want, args.transcribe))
        except SaveError as exc:
            if exc.code in wechat.BLOCKING:
                blocked += 1
            row.update(status="failed", reason=exc.code, message=exc.message,
                       **{k: v for k, v in exc.details.items() if k in {"migrated_to", "install", "http_status"} and v})
        except OSError:
            row.update(status="failed", reason="write_failed", message="文件写入失败，请检查磁盘空间和目录权限。")
        except (PublicSourceError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            failure = classify(exc)
            row.update(status="failed", reason=failure.code, message=redact_secrets(failure))
    counts = {name: sum(row["status"] == name for row in rows) for name in ("saved", "partial", "failed", "unsupported", "skipped")}
    kept = counts["saved"] + counts["partial"]
    payload = {"action": "save", "status": "failed" if not kept else "completed" if counts["saved"] + counts["skipped"] == len(rows) else "partial",
               "output_dir": str(run_dir), "saved_at": stamp.isoformat(timespec="seconds"), "media": want,
               "counts": {"requested": len(rows), **counts}, "items": rows, "billing": {"charged_credits": 0}}
    network = network_report(reset=True)
    if network and payload["status"] != "completed":
        payload["network"] = network
    write_text(run_dir / "index.md", _index(payload))
    write_json(run_dir / "manifest.json", {"schema": "yichen-research/saved/1", "version": __version__,
                                           **{k: v for k, v in payload.items() if k != "output_dir"}})
    follow = _follow_up(rows, args.transcribe)
    if follow:
        payload["follow_up"] = follow
    payload["open_first"] = "index.md"
    return (0 if kept else 2), payload
