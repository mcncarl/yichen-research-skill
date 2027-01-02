"""Policy on actual destinations, including redirects. No URLs or query text in the journal."""
from contextvars import ContextVar
from functools import wraps
from urllib.parse import urlsplit

from ...core.interface import ResearchEnvelope, utc_now_iso
from .discovery import PublicSourceError

TINYFISH_CONSENT = (
    "TinyFish may bill your wallet even with zero SocialBatchAPI credits. "
    "For free-only work skip TinyFish. Otherwise obtain separate approval for potential wallet charges "
    "before adding --accept-tinyfish-charges. 仅限免费时请跳过 TinyFish，使用前须另行同意第三方可能扣费。"
)


# host -> (public id, request fields, activation, use boundary)
SOURCES = {
    "api.anysearch.com": ("anysearch", "site, keyword", "opt_in", "no API resale"),
    "api.keenable.ai": ("keenable", "site, keyword", "opt_in", "review"),
    "nitter.mie.foundation": ("nitter", "keyword", "opt_in", "review"),
    "api.carryfeed.com": ("carryfeed", "Threads author URL", "opt_in", "review"),
    "api.search.tinyfish.ai": ("tinyfish", "social site and public search terms", "explicit", "BYOK, possible wallet charges, separate approval"),
    "api.fetch.tinyfish.ai": ("tinyfish-fetch", "verified search result URLs", "opt_in", "BYOK, possible wallet charges, separate approval"),
    "uapis.cn": ("uapi", "video, account or chart ID", "fallback", "credit source, no API resale"),
    "arctic-shift.photon-reddit.com": ("arctic", "query, post, account or community", "automatic", "noncommercial"),
    "api.pullpush.io": ("pullpush", "post, account or community", "fallback", "noncommercial"),
    "redlib.hbubli.cc": ("redlib", "RSS search, account or community", "automatic", "noncommercial"),
    "www.wikidata.org": ("wikidata", "person name", "fallback", "structured CC0 data only"),
    "api.fxtwitter.com": ("fx", "post, handle or chart", "automatic", "review"),
    "www.tikwm.com": ("tikwm", "keyword, topic, video ID or URL", "automatic", "review"),
    "mastodon.social": ("fediverse", "Threads handle, post URL or ID", "automatic", "review"),
    "newsnow.busiyi.world": ("newsnow", "chart ID", "fallback", "review"),
    "trends24.in": ("trends24", "chart", "fallback", "review"),
    "qnmlgb.tech": ("wechat-curated", "chart", "automatic", "review"),
    "getdaytrends.com": ("getdaytrends", "chart", "special_board", "review"),
}
OPT_IN = tuple(row[0] for row in SOURCES.values() if row[2] == "opt_in") + ("grok",)
_CURRENT = ContextVar("research_source_policy", default=None)


def catalog():
    rows = [dict(host=h, source=n, sends=f, activation=a, use=u)
            for h, (n, f, a, u) in SOURCES.items()]
    return dict(auxiliary_http=rows, optional_cli=["yt-dlp"],
                optional_skills=[
                    dict(skill="yichen-content-archive", activation="separate, explicit request",
                         sends="public links to their platforms, X links to FxTwitter"),
                    dict(skill="yichen-bookmarks-export", activation="separate, explicit permission for this export",
                         sends="exported links stay local unless separately approved for reading"),
                    dict(skill="yichen-asr", activation="separate, explicit request",
                         sends="local Whisper or audio to the selected transcription service"),
                    dict(skill="yichen-grok-consult", activation="opt_in",
                         sends="public X search terms through the optional Grok plugin"),
                ],
                optional_mcp=[dict(source="grok", tool="search_x_with_grok", activation="opt_in",
                                   sends="public X keyword, time window and limit to xAI via Grok Consult",
                                   use="per request, user account quota, noncommercial, URL leads only")],
                note="Free tier only. Endpoints inside external programs depend on their own configuration. "
                     "Use --tier free --platform-only for platform HTTP without these helpers. "
                     "Companions require separate written authorization for commercial use. "
                     "Check platform and content permissions separately.")


def restricted(message):
    return PublicSourceError("source_restricted", message)


def check_hop(url, previous=None):
    active = _CURRENT.get()
    if active is None:
        return
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    entry = SOURCES.get(host)
    if previous:
        origin = (urlsplit(previous).hostname or "").lower().rstrip(".")
        if origin != host and (entry or origin in SOURCES):
            active.blocked.add((entry or SOURCES[origin])[0])
            active.reasons.setdefault((entry or SOURCES[origin])[0], "redirect")
            raise restricted("Cross-service redirects are disabled for auxiliary sources.")
    if not entry:
        if active.strict:
            from .http_utils import _ALLOWED_OUTBOUND_HOST_RE
            if not _ALLOWED_OUTBOUND_HOST_RE.search(host):
                active.blocked.add("external")
                active.reasons.setdefault("external", "strict")
                raise restricted("Only platform requests are allowed.")
        return
    name = entry[0]
    blocked = (active.strict or (name in OPT_IN and name not in active.allowed)
               or (active.no_index and name in {"anysearch", "keenable", "wikidata", "tinyfish", "tinyfish-fetch"})
               or (name in {"tinyfish", "tinyfish-fetch"} and (active.explicit != "tinyfish" or not active.wallet_consent))
               or (name == "getdaytrends" and active.board != "global-links"))
    if blocked:
        active.blocked.add(name)
        active.reasons.setdefault(name, "strict" if active.strict else
                                  "opt_in" if name in OPT_IN and name not in active.allowed else
                                  "no_index" if active.no_index else "policy")
        raise restricted("Source disabled by the current sharing policy: " + name)
    active.attempted.append(name)


def guarded(transport):
    def send(method, url, *args, **kwargs):
        check_hop(url)
        return transport(method, url, *args, **kwargs)
    return send


def _deny_command(*args, **kwargs):
    raise restricted("External tools disabled for this request.")


# Platform answers kept verbatim when a source was disabled. Every code here must also be in the router's
# _NO_AUTO_CHARGE, so a disabled source never leads to an automatic charge (0.13.0 rule). cooldown and
# fresh_share_required may still buy a paid read in ordinary runs, so they are rewritten below.
_PLATFORM_ANSWERS = frozenset({"public_login_required", "public_access_required", "public_read_limited",
                               "wrong_link_type", "public_profile_not_found", "yt_dlp_missing"})


class ReadScope:
    def __init__(self, provider, options):
        self.commercial = provider.commercial or bool(options.get("commercial"))
        self.strict = self.commercial or provider.platform_only or bool(options.get("platform_only"))
        self.explicit = options.get("free_source") or provider.free_source
        self.wallet_consent = options.get("accept_tinyfish_charges") is True
        self.search_calls = 0
        self.fetch_urls = 0
        self.no_index = provider.no_index or provider.no_primary_index or options.get("no_index") or options.get("no_primary_index")
        self.board = options.get("board")
        self.allowed = set(provider.allow_sources) | set(options.get("allow_sources") or ())
        if self.explicit:
            self.allowed.add(self.explicit)
        self.attempted = []
        self.blocked = set()
        self.reasons = {}

    def begin(self, platform):
        self.attempted.clear()
        self.blocked.clear()
        self.reasons.clear()
        return not (platform == "reddit" and self.commercial)

    def blocked_message(self):
        """Name what was switched off and the one flag that switches it on."""
        names = sorted(self.blocked)
        why = {n: self.reasons.get(n, "policy") for n in names}
        group = lambda reason: [n for n in names if why[n] == reason]  # noqa: E731
        parts = []
        if group("opt_in"):
            parts.append("This lookup needs " + ", ".join(group("opt_in")) + ", which is off by default (anonymous, free). "
                         "Add " + " ".join("--allow-source " + n for n in group("opt_in")) + " and retry.")
        if group("redirect"):
            parts.append(", ".join(group("redirect")) + " redirected to another service, which is never followed. "
                         "The source may have moved; retry later.")
        if group("strict"):
            parts.append("--platform-only or --commercial disabled " + ", ".join(group("strict")) + ".")
        if group("no_index"):
            parts.append("--no-index disabled " + ", ".join(group("no_index")) + ".")
        if group("policy"):
            parts.append("The current source policy disabled " + ", ".join(group("policy")) + ". See sources.")
        return " ".join(parts) or "An auxiliary source was disabled. See sources."

    def finish(self, items, meta, errors, warnings):
        if self.blocked:
            warnings.extend("source_disabled:" + name for name in sorted(self.blocked))
            if not items:
                for err in errors:
                    # A platform's own answer (login wall, rate limit, wrong link) is the real cause. Keep it.
                    if err["code"] in _PLATFORM_ANSWERS:
                        err["message"] = f"{err.get('message') or ''} {self.blocked_message()}".strip()
                    elif err["code"] not in ("invalid_target", "unsupported_filter"):
                        cause = err["code"]
                        err.update(code="source_restricted", message=self.blocked_message() + (
                            f" Other routes ended with {cause}." if cause != "source_restricted" else ""))
        backend = str(meta.get("backend") or "")
        chain = list(dict.fromkeys(self.attempted))
        stamp = utc_now_iso()
        for item in items:
            extra = item.extra
            if item.platform == "reddit":
                extra["non_commercial_only"] = True
            if chain:
                extra["source_chain"] = list(dict.fromkeys(extra.get("source_chain", []) + chain))
            extra.setdefault("retrieved_at", stamp)
            if "uapi" in chain:
                extra.setdefault("source_credit", "UAPI https://uapis.cn")
            if extra.get("public_source") not in (None, "direct"):
                continue
            source = None
            for token, label in (("arctic", "arctic"), ("reddit_feed", "redlib"),
                                 ("pullpush", "pullpush"), ("redlib", "redlib"), ("carryfeed", "carryfeed"),
                                 ("uapi", "uapi"),
                                 ("fxtwitter", "fx"), ("nitter", "nitter"), ("tikwm", "tikwm"),
                                 ("federated", "fediverse"), ("ytdlp", "ytdlp"), ("curated_articles", "wechat-curated"),
                                 ("newsnow", "newsnow"), ("trends24", "trends24")):
                if token in backend:
                    source = label
                    break
            if backend == "public_discovery":
                index = next((name for name in ("anysearch", "keenable") if name in chain), None)
                if index and extra.get("content_scope") in ("snippet", "indexed_links"):
                    source = index
            if backend == "history":
                source = "history"
            if source:
                extra["public_source"] = source
            elif not chain and backend not in {"public_discovery", "within"}:
                extra.setdefault("public_source", "direct")


def scoped(fn):
    @wraps(fn)
    def run(self, *args, **options):
        parent = _CURRENT.get()
        scope = ReadScope(self, options)
        if parent:
            scope.allowed.update(parent.allowed)
            scope.strict |= parent.strict
            scope.commercial |= parent.commercial
            scope.no_index = scope.no_index or parent.no_index
        token = _CURRENT.set(scope)
        try:
            # Retired opt-ins must never silently become an automatic search.
            if options.get("browser_read") or options.get("allow_monid"):
                raise ValueError("This free read option is no longer available.")
            if scope.explicit:
                from .routes import SOURCES as route_names
                if scope.explicit not in route_names:
                    action = "search" if fn.__name__ == "search" else (args[0] if args else options.get("action"))
                    return ResearchEnvelope(self.provider_id, self.domain, action, "failed",
                                            billing={"charged_credits": 0, "charged_usd": 0.0},
                                            errors=[{"code": "unsupported_filter", "message": "Unknown free source."}])
            if scope.explicit == "tinyfish" and (fn.__name__ != "search" or scope.strict or scope.no_index
                    or self.candidates is not None or self.within or options.get("within")
                    or self.cache_hours or options.get("cache_hours")):
                raise ValueError("TinyFish requires a separate free social search with public indexes enabled.")
            if scope.explicit == "tinyfish":
                if not scope.wallet_consent:
                    raise ValueError(TINYFISH_CONSENT)
                queries = args[0] if args else options.get("queries")
                if (not isinstance(queries, (list, tuple)) or len(queries) != 1
                        or options.get("tier", "free") != "free"):
                    raise ValueError("Approve one TinyFish search at a time on the explicit public route.")
            if "tinyfish-fetch" in scope.allowed and scope.explicit != "tinyfish":
                raise ValueError("TinyFetch only reads results of a TinySearch request.")
            if scope.strict and scope.explicit == "ytdlp":
                raise ValueError("External tools conflict with platform-only or commercial mode.")
            result = fn(self, *args, **options)
            if scope.search_calls or scope.fetch_urls:
                result.billing.pop("charged_usd", None)
                result.coverage["third_party_billing"] = dict(
                    provider="TinyFish", status="unknown", search_requests=scope.search_calls,
                    requested_urls=scope.fetch_urls, socialbatch_credits=0)
                result.coverage.setdefault("warnings", []).append(
                    "TinyFish wallet cost unknown. Check your TinyFish account. SocialBatchAPI credits used: 0.")
            if self.explain or options.get("explain"):
                result.coverage["source_contribution"] = True
            return result
        finally:
            _CURRENT.reset(token)
            if parent:
                parent.attempted.extend(scope.attempted)
                parent.blocked.update(scope.blocked)
                for name, reason in scope.reasons.items():
                    parent.reasons.setdefault(name, reason)
    return run


def current():
    return _CURRENT.get()


def runner(command):
    scope = current()
    return _deny_command if scope and scope.strict else command
