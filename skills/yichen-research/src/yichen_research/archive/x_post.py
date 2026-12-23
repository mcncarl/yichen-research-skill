"""Read one public X post or long-form Article and render it as Markdown.

FxTwitter supplies the public copy. The returned post must be the requested one. An Article whose blocks could not
all be rendered is reported as incomplete instead of passing for the full text.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from .files import SaveError, fence, plain

API = "https://api.fxtwitter.com/2"
HOSTS = {"x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}
_ID = re.compile(r"[1-9][0-9]{0,19}")
_PREFIX = {"header-one": "# ", "header-two": "## ", "header-three": "### ", "unordered-list-item": "- "}
_STYLES = {"Bold": "**", "BOLD": "**", "Italic": "*", "ITALIC": "*", "Strikethrough": "~~", "STRIKETHROUGH": "~~"}
_HARMLESS = {"TWEMOJI", "MENTION", "HASHTAG", "CASHTAG"}


def _text(value: Any) -> Optional[str]:
    return value.strip() or None if isinstance(value, str) else None


def parse(url: str) -> Tuple[str, str]:
    """('status' | 'article', id) for an exact link. Profiles, searches and lists are refused."""
    try:
        parts = urllib.parse.urlsplit((url or "").strip())
    except ValueError as exc:
        raise SaveError("invalid_url", "The X link cannot be parsed.") from exc
    if parts.scheme not in {"http", "https"} or (parts.hostname or "").lower() not in HOSTS:
        raise SaveError("unsupported_url", "Use an exact x.com post or Article link.")
    path = parts.path.rstrip("/")
    match = (re.fullmatch(r"/(?:i|i/web|[A-Za-z0-9_]{1,15})/status/([0-9]+)(?:/.*)?", path)
             or re.fullmatch(r"/[A-Za-z0-9_]{1,15}/article/([0-9]+)(?:/.*)?", path))
    kind = "status"
    if re.fullmatch(r"/i/article/[0-9]+(?:/.*)?", path):
        match, kind = re.fullmatch(r"/i/article/([0-9]+)(?:/.*)?", path), "article"
    if not match or not _ID.fullmatch(match.group(1)):
        raise SaveError("unsupported_url", "Use an exact x.com post or Article link.")
    return kind, match.group(1)


def _get(path: str, transport: Any, timeout: float) -> Dict[str, Any]:
    response = transport("GET", API + path, {"Accept": "application/json"}, None, timeout, True)
    if response.status != 200:
        code = {404: "not_found", 429: "rate_limited"}.get(response.status, "http_error")
        raise SaveError(code, f"The public X reader answered HTTP {response.status}.")
    try:
        payload = json.loads(response.body)
    except (UnicodeDecodeError, ValueError) as exc:
        raise SaveError("invalid_response", "The public X reader returned invalid JSON.") from exc
    if not isinstance(payload, dict) or payload.get("code") != 200:
        raise SaveError("invalid_response", "The public X reader returned no usable post.")
    return payload


def _status(status_id: str, transport: Any, timeout: float) -> Dict[str, Any]:
    status = _get("/status/" + status_id, transport, timeout).get("status")
    if not isinstance(status, dict) or status.get("type") == "tombstone":
        raise SaveError("not_found", "This post is not publicly available.")
    if str(status.get("id")) != status_id:
        raise SaveError("target_mismatch", "The public X reader returned a different post.")
    return status


def read(url: str, transport: Any, timeout: float = 30.0) -> Dict[str, Any]:
    """The public payload of exactly the requested post, or of the post that carries the requested Article."""
    kind, identifier = parse(url)
    if kind == "status":
        return _status(identifier, transport, timeout)
    try:
        found = _get("/search?" + urllib.parse.urlencode({"q": identifier, "feed": "latest", "count": 10}),
                     transport, timeout).get("results")
    except SaveError as exc:
        if exc.code != "not_found":
            raise
        found = None  # The search index is often unavailable. That says nothing about the Article itself.
    for row in found if isinstance(found, list) else []:
        for candidate in (row, row.get("quote")) if isinstance(row, dict) else ():
            article = candidate.get("article") if isinstance(candidate, dict) else None
            if isinstance(article, dict) and str(article.get("id")) == identifier and _ID.fullmatch(str(candidate.get("id"))):
                status = _status(str(candidate["id"]), transport, timeout)
                if str((status.get("article") or {}).get("id")) == identifier:
                    return status
    raise SaveError("article_post_needed", "Pass the x.com/<name>/status/<id> link of the post that published this Article.")


def _boundaries(text: str) -> Dict[int, int]:
    """UTF-16 offsets, as X counts them, to Python indexes. An offset inside a surrogate pair is absent."""
    table, used = {0: 0}, 0
    for index, char in enumerate(text, 1):
        used += 2 if ord(char) > 0xFFFF else 1
        table[used] = index
    return table


def _range(value: Any, table: Dict[int, int]) -> Optional[Tuple[int, int]]:
    offset, length = (value.get("offset"), value.get("length")) if isinstance(value, dict) else (None, None)
    if type(offset) is not int or type(length) is not int or length <= 0:
        return None
    start, end = table.get(offset), table.get(offset + length)
    return (start, end) if start is not None and end is not None else None


def _inline(block: Dict[str, Any], entities: Dict[str, Any], problems: List[str]) -> str:
    """Apply links and simple styles. A style that would cut through another span is dropped, a bad link is reported."""
    text = block.get("text")
    if not isinstance(text, str):
        problems.append("text_missing")
        return ""
    table, spans = _boundaries(text), []
    for value in block.get("entityRanges") or []:
        entity = entities.get(str(value.get("key"))) if isinstance(value, dict) else None
        kind = entity.get("type") if isinstance(entity, dict) else None
        if kind in _HARMLESS:
            continue
        where, data = _range(value, table), (entity or {}).get("data")
        url = _text(data.get("url")) if isinstance(data, dict) else None
        if kind != "LINK" or not url or not where or any(s < where[1] and where[0] < e for s, e, _, _ in spans):
            problems.append("link_unreadable" if kind in (None, "LINK") else "inline_entity:" + str(kind)[:30])
            continue
        spans.append((where[0], where[1], "[", f"]({url.replace(' ', '%20').replace(')', '%29')})"))
    for value in block.get("inlineStyleRanges") or []:
        mark = _STYLES.get(value.get("style")) if isinstance(value, dict) else None
        where = _range(value, table) if mark else None
        if not where:
            continue
        start, end = where
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        crosses = any((s < start < e < end) or (start < s < end < e) or (s, e) == (start, end) and a == mark
                      for s, e, a, _ in spans)
        if start < end and not crosses:
            spans.append((start, end, mark, mark))
    out, open_spans, cursor = [], [], 0
    for position in sorted({p for s, e, _, _ in spans for p in (s, e)}):
        out.append(plain(text[cursor:position]))
        cursor = position
        while open_spans and open_spans[-1][1] == position:
            out.append(open_spans.pop()[3])
        for span in sorted((s for s in spans if s[0] == position), key=lambda s: -s[1]):
            out.append(span[2])
            open_spans.append(span)
    return "".join(out) + plain(text[cursor:])


def _media(article: Dict[str, Any]) -> Dict[str, str]:
    """Photo addresses by every identifier a block may use. Video covers are not photos of the text."""
    found: Dict[str, str] = {}
    for entity in article.get("media_entities") or []:
        info = entity.get("media_info") if isinstance(entity, dict) else None
        url = _text(info.get("original_img_url") or info.get("media_url_https")) if isinstance(info, dict) else None
        if not url:
            continue
        for key in ("media_id", "media_key", "id"):
            identifier = _text(str(entity.get(key) or ""))
            if identifier:
                found[identifier] = url
                tail = re.search(r"(\d{8,})$", identifier)
                if tail:
                    found[tail.group(1)] = url
    return found


def _atomic(block: Dict[str, Any], entities: Dict[str, Any], media: Dict[str, str], problems: List[str]) -> str:
    parts = []
    for value in block.get("entityRanges") or []:
        entity = entities.get(str(value.get("key"))) if isinstance(value, dict) else None
        kind, data = (entity.get("type"), entity.get("data") or {}) if isinstance(entity, dict) else (None, {})
        if kind == "MEDIA":
            caption = re.sub(r"[\[\]\s]+", " ", _text(data.get("caption")) or "").strip()
            for item in data.get("mediaItems") or [{}]:
                url = media.get(str(item.get("mediaId"))) if isinstance(item, dict) else None
                if url:
                    parts.append(f"![{caption}]({url})")
                else:
                    problems.append("media_missing")
        elif kind == "TWEET" and _ID.fullmatch(str(data.get("tweetId"))):
            parts.append(f"[嵌入的帖子](https://x.com/i/status/{data['tweetId']})")
        elif kind == "DIVIDER":
            parts.append("---")
        elif kind == "MARKDOWN" and _text(data.get("markdown")):
            parts.append(data["markdown"].strip())
        else:
            problems.append("embed:" + str(kind)[:30])
    if not parts and not block.get("entityRanges"):
        problems.append("embed:None")
    return "\n\n".join(parts)


def article_markdown(article: Dict[str, Any]) -> Tuple[str, List[str]]:
    """Body Markdown plus the reasons, if any, why it is not the complete Article."""
    problems: List[str] = []
    content = article.get("content")
    blocks = content.get("blocks") if isinstance(content, dict) else None
    if not isinstance(blocks, list) or not blocks:
        return "", ["body_missing"]
    raw = content.get("entityMap")
    pairs = raw.items() if isinstance(raw, dict) else [(e.get("key"), e.get("value")) for e in raw or [] if isinstance(e, dict)]
    entities = {str(key): value for key, value in pairs if isinstance(value, dict)}
    media, lines, number = _media(article), [], 0
    for block in blocks:
        if not isinstance(block, dict):
            problems.append("block_invalid")
            continue
        kind = block.get("type") or "unstyled"
        number = number + 1 if kind == "ordered-list-item" else 0
        if kind == "atomic":
            line = _atomic(block, entities, media, problems)
        elif kind == "code-block":
            code = str(block.get("text") or "")
            line = f"{fence(code, 3)}\n{code}\n{fence(code, 3)}"
        else:
            text = _inline(block, entities, problems)
            if kind == "blockquote":
                line = "\n".join("> " + row for row in text.splitlines())
            elif kind == "ordered-list-item":
                line = f"{number}. {text}"
            else:
                line = _PREFIX.get(kind, "") + text if text.strip() else ""
                if kind != "unstyled" and kind not in _PREFIX:
                    problems.append("block:" + str(kind)[:30])
        if line.strip():
            lines.append(line)
    return "\n\n".join(lines), sorted(set(problems))


def _photos(status: Dict[str, Any]) -> List[str]:
    media = status.get("media")
    rows = media.get("photos") if isinstance(media, dict) else None
    found = [_text(row.get("url")) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    return [f"![]({url})" for url in found if url]


def _poll(value: Any) -> str:
    """The options of a poll. They are part of the post and appear nowhere in its text."""
    rows = value.get("choices") if isinstance(value, dict) else None
    lines = []
    for row in rows if isinstance(rows, list) else []:
        label, share = (_text(row.get("label")), row.get("percentage")) if isinstance(row, dict) else (None, None)
        if label:
            lines.append(f"- {plain(label)}" + (f"（{share}%）" if type(share) in (int, float) else ""))
    if not lines:
        return ""
    total = value.get("total_votes")
    return "\n".join(["投票" + (f"（共 {total} 票）" if type(total) is int else "") + "：", "", *lines])


def _handle(status: Dict[str, Any]) -> Optional[str]:
    author = status.get("author")
    handle = _text(author.get("screen_name")) if isinstance(author, dict) else None
    return handle if handle and re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle) else None


def videos(status: Dict[str, Any]) -> List[str]:
    """The best public MP4 of each attached video. Playlists are ignored."""
    chosen = []
    for video in ((status.get("media") or {}).get("videos") or []) if isinstance(status.get("media"), dict) else []:
        if not isinstance(video, dict):
            continue
        formats = [(f.get("bitrate") if type(f.get("bitrate")) is int else 0, f.get("url"))
                   for f in video.get("formats") or [] if isinstance(f, dict) and f.get("container") == "mp4"]
        formats += [(0, video.get("url"))]
        url = max((f for f in formats if isinstance(f[1], str)), key=lambda f: f[0], default=(0, None))[1]
        if url:
            chosen.append(url)
    return chosen


def render(status: Dict[str, Any]) -> Dict[str, Any]:
    """Title, Markdown body, image addresses in reading order, video addresses and completeness problems."""
    author = status.get("author") if isinstance(status.get("author"), dict) else {}
    article = status.get("article") if isinstance(status.get("article"), dict) else None
    title, problems, parts, images = None, [], [], []
    if article:
        title = _text(article.get("title"))
        cover = ((article.get("cover_media") or {}).get("media_info") or {}) if isinstance(article.get("cover_media"), dict) else {}
        cover_url = _text(cover.get("original_img_url"))
        body, problems = article_markdown(article)
        if cover_url:
            parts.append(f"![封面]({cover_url})")
        parts.append(body)
    else:
        parts.append(plain(_text(status.get("text"))))
        parts.extend(_photos(status))
        if status.get("poll"):
            parts.append(_poll(status["poll"]))
            if not parts[-1]:
                problems.append("poll_unreadable")
    quote = status.get("quote")
    if isinstance(quote, dict) and quote.get("type") != "tombstone" and _ID.fullmatch(str(quote.get("id"))):
        name, essay = _handle(quote), quote.get("article")
        text = _text(quote.get("text")) or (_text(essay.get("title")) if isinstance(essay, dict) else None)
        lines = [f"引用 @{name}：" if name else "引用：", *plain(text).splitlines(), *_photos(quote),
                 f"https://x.com/{name or 'i'}/status/{quote['id']}"]
        parts.append("\n".join("> " + line for line in lines))
    body = "\n\n".join(part for part in parts if part)
    for url in re.findall(r"!\[[^\]]*\]\((https://pbs\.twimg\.com/[^)\s]+)\)", body):
        if url not in images:
            images.append(url)
    handle, post_id = _handle(status), str(status.get("id"))
    counts = {"views": "views", "likes": "likes", "comments": "replies", "shares": "reposts", "bookmarks": "bookmarks"}
    metrics = {name: status[key] for name, key in counts.items() if type(status.get(key)) is int}
    return {"title": title, "body": body, "images": images, "videos": videos(status), "problems": problems,
            "kind": "article" if article else "post", "id": post_id,
            "author_name": _text(author.get("name")), "author_handle": handle,
            "url": f"https://x.com/{handle or 'i'}/status/{post_id}", "metrics": metrics,
            "created_at": status.get("created_at"), "created_timestamp": status.get("created_timestamp")}
