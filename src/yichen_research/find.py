"""Find public GitHub repositories and Xiaoyuzhou podcast pages. Both sit outside the 16 × 9 social matrix."""

from __future__ import annotations

import re
import time
import urllib.parse
from typing import Any, Callable, Dict, List, Tuple

from .core.interface import utc_now_iso
from .core.normalize import clean_text
from .providers.social_free.discovery import PublicSourceError, _query_anonymous, classify
from .providers.social_free.http_utils import PRIVATE_TEXT

GITHUB = "https://api.github.com/search/repositories"
SORTS = {"best": "", "stars": "stars", "updated": "updated", "forks": "forks"}
_PAGE = re.compile(r"https?://(?:www\.)?xiaoyuzhoufm\.com/(episode|podcast)/([0-9a-f]{16,32})(?:[/?#].*)?", re.I)


def register(sub: Any, shared: Any) -> None:
    cmd = sub.add_parser("find", parents=[shared], help="Find public GitHub repositories or Xiaoyuzhou podcast pages")
    cmd.add_argument("source", choices=("github", "xiaoyuzhou"))
    cmd.add_argument("query", help="Public keywords. GitHub search qualifiers such as language:python also work")
    cmd.add_argument("--limit", type=int, default=10, help="1 to 50 repositories, or 1 to 10 podcast pages")
    cmd.add_argument("--sort", choices=tuple(SORTS), default="best", help="GitHub only")


def _github(query: str, limit: int, sort: str, transport: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    params = {"q": query, "per_page": limit, **({"sort": SORTS[sort], "order": "desc"} if SORTS[sort] else {})}
    response = transport("GET", GITHUB + "?" + urllib.parse.urlencode(params),
                         {"Accept": "application/vnd.github+json", "User-Agent": "yichen-research"}, None, 20.0, False)
    if response.status in {403, 429}:
        reset = response.headers.get("x-ratelimit-reset", "")
        wait = max(1, int(reset) - int(time.time())) if reset.isdigit() else 60
        raise PublicSourceError("public_read_limited", f"GitHub limits anonymous searches. Try again in about {wait} seconds.",
                                delay=wait)
    if response.status == 422:
        raise PublicSourceError("unsupported_filter", "GitHub rejected this query. Simplify the search qualifiers.")
    if response.status != 200:
        raise PublicSourceError("public_search_unavailable", f"GitHub answered HTTP {response.status}.")
    data = response.json()
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise PublicSourceError("public_parse_failed", "GitHub returned an unexpected response.")
    items = []
    for row in data["items"][:limit]:
        name = row.get("full_name") if isinstance(row, dict) else None
        # The anonymous endpoint only lists public repositories. Refuse anything that says otherwise.
        if not isinstance(name, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", name) or row.get("private") is not False:
            continue
        license_id = (row.get("license") or {}).get("spdx_id") if isinstance(row.get("license"), dict) else None
        items.append({"name": name, "url": "https://github.com/" + name, "description": clean_text(row.get("description")),
                      "stars": row.get("stargazers_count"), "forks": row.get("forks_count"),
                      "open_issues": row.get("open_issues_count"), "language": row.get("language"),
                      "license": None if license_id == "NOASSERTION" else license_id,
                      "topics": [t for t in row.get("topics") or [] if isinstance(t, str)][:10],
                      "archived": bool(row.get("archived")), "fork": bool(row.get("fork")),
                      "created_at": row.get("created_at"), "pushed_at": row.get("pushed_at")})
    notes = ["GitHub stopped this search early, so the list may miss matches."] if data.get("incomplete_results") else []
    return items, notes


def _xiaoyuzhou(query: str, limit: int, transport: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    items, seen = [], set()
    for row in _query_anonymous("site:xiaoyuzhoufm.com " + query, limit=limit, transport=transport):
        match = _PAGE.fullmatch(str(row.get("url") or "").strip())
        if not match or match.groups() in seen:
            continue
        seen.add(match.groups())
        kind = match.group(1).lower()
        items.append({"kind": kind, "url": f"https://www.xiaoyuzhoufm.com/{kind}/{match.group(2).lower()}",
                      "title": clean_text(row.get("title")), "snippet": clean_text(row.get("description")),
                      "published_at": row.get("published"), "content_scope": "snippet"})
    return items[:limit], ["A public web index supplied these pages. It is not Xiaoyuzhou's own complete search."]


def run(args: Any, transport: Callable[..., Any]) -> Tuple[int, Dict[str, Any]]:
    query, sharing = re.sub(r"\s+", " ", args.query).strip(), set(getattr(args, "allow_source", None) or ())
    if args.tier not in {"auto", "free"} or getattr(args, "state_file", None):
        raise ValueError("find is free. Use it without other tiers or cursors.")
    if not query or len(query) > 200 or PRIVATE_TEXT.search(query):
        raise ValueError("Give public keywords of at most 200 characters, without credentials.")
    top = 50 if args.source == "github" else 10
    if not 1 <= args.limit <= top:
        raise ValueError(f"limit must be between 1 and {top} for {args.source}.")
    if args.source == "xiaoyuzhou":
        if any(getattr(args, name, False) for name in ("commercial", "platform_only", "no_index", "no_primary_index")):
            raise ValueError("Podcast pages are found through a public index, which this mode disables.")
        if sharing != {"anysearch"}:
            raise ValueError("This search sends the keywords to AnySearch. Add --allow-source anysearch once the user agrees.")
        if args.sort != "best":
            raise ValueError("--sort applies to GitHub only.")
    elif sharing:
        raise ValueError("GitHub search needs no sharing option.")
    base = {"action": "find", "source": args.source, "query": query, "retrieved_at": utc_now_iso(),
            "billing": {"charged_credits": 0}}
    try:
        items, notes = (_github(query, args.limit, args.sort, transport) if args.source == "github"
                        else _xiaoyuzhou(query, args.limit, transport))
    except Exception as exc:
        failure = classify(exc)
        return 2, {**base, "status": "failed", "items": [],
                   "errors": [{"code": failure.code, "message": str(failure),
                               **({"retry_after_seconds": failure.delay} if failure.delay else {})}]}
    return 0, {**base, "status": "completed" if items else "empty", "count": len(items), "items": items,
               **({"notes": notes} if notes else {})}
