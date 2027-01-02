"""Zero-dependency HTTP, SSR extraction, anti-SSRF validation, and optional yt-dlp helpers.

All network calls go through an injectable ``HttpTransport`` so 100% of unit tests
run deterministically offline while production uses pure Python stdlib ``urllib``.
"""

from __future__ import annotations

import gzip
import html as html_lib
import ipaddress
import json
import os
import re
import stat
import socket
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_6 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Mobile/15E148 Safari/604.1"
)

MAX_HTTP_BYTES = 8 * 1024 * 1024
MAX_REDIRECT_HOPS = 5
_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")

# Supplemental services are exact-host only. They must not broaden the
# general-purpose redirect or media allowlist to other subdomains.
_PUBLIC_SOURCE_HOSTS = {
    "redlib.hbubli.cc", "api.anysearch.com", "api.keenable.ai", "uapis.cn", "api.search.tinyfish.ai", "api.fetch.tinyfish.ai", "api.carryfeed.com",
    "api.pullpush.io", "www.wikidata.org", "getdaytrends.com", "arctic-shift.photon-reddit.com",
    "api.fxtwitter.com", "trends24.in", "nitter.mie.foundation", "www.tikwm.com", "mastodon.social",
    "newsnow.busiyi.world", "qnmlgb.tech", "www.googleapis.com", "socialbatchapi.com",
}

# Strict outbound domain allowlist for public platforms, official APIs, CDNs, and discovery endpoints.
_ALLOWED_OUTBOUND_HOST_RE = re.compile(
    r"(?:^|\.)(?:"
    r"bilibili\.com|b23\.tv|hdslb\.com|bilivideo\.com|bilivideo\.cn|"
    r"weibo\.com|weibo\.cn|t\.cn|sinaimg\.cn|weibocdn\.com|"
    r"weixin\.qq\.com|qq\.com|qpic\.cn|"
    r"zhihu\.com|zhimg\.com|"
    r"douyin\.com|iesdouyin\.com|douyincdn\.com|byteimg\.com|"
    r"xiaohongshu\.com|xhslink\.com|xhslink\.cn|rednote\.com|xhscdn\.com|"
    r"kuaishou\.com|chenzhongtech\.com|gifshow\.com|yximgs\.com|"
    r"youtube\.com|youtu\.be|googlevideo\.com|ytimg\.com|"
    r"reddit\.com|redd\.it|redditmedia\.com|"
    r"x\.com|twitter\.com|twimg\.com|"
    r"tiktok\.com|tiktokcdn\.com|tiktokv\.com|"
    r"linkedin\.com|licdn\.com|"
    r"instagram\.com|cdninstagram\.com|"
    r"facebook\.com|fb\.com|fb\.watch|fbcdn\.net|"
    r"threads\.com|threads\.net"
    r")$",
    re.IGNORECASE,
)

# Never submit an accidental credential as a search term or include it in a public import.
PRIVATE_TEXT = re.compile(
    r"(?i)(?:\bbearer\s+\S+|\bbasic\s+[a-z0-9+/]{8,}={0,2}|"
    r"\b(?:password|token|api[_-]?key|cookie|secret|xsec_token|access_token|client_secret|"
    r"authorization|signature|chksm|sessionid)\s*[:=])"
)
_SECRET_QUERY_RE = re.compile(
    r"((?:[?&]|^)(?:key|api_key|apikey|access_token|token|xsec_token|chksm|client_secret|secret|auth|sig|signature)=)([^&\s\"']+)",
    re.IGNORECASE,
)
_SECRET_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_SECRET_BASIC_RE = re.compile(r"(Basic\s+)[A-Za-z0-9+/=]+", re.IGNORECASE)


_SENSITIVE_OPTION = re.compile(
    r"(?i)^--?(?:[a-z0-9]+[-_])*(?:token|key|password|passwd|secret|cookie[s]?|session|"
    r"authorization|auth|header[s]?|proxy|netrc|credential[s]?)(?:[-_=:\s]|$)"
)
_PRIVATE_ARG = re.compile(
    r"""(?ix)(?:\b(?:x-goog-api-key|api[_-]?key|access[_-]?token|auth[_-]?token|refresh[_-]?token|
    client[_-]?secret|token|secret|key|sig|auth|password|passwd|cookie|sessionid|authorization)
    ['"]?\s*[:=]|\b[a-z]+://[^\s/]+@|\b(?:sb_live_|sk-[a-z0-9]{12}|AIza[\w-]{30}))"""
)


def sensitive_argument(value: str) -> bool:
    decoded = urllib.parse.unquote(value)
    return bool(re.search(r"[\x00-\x1f\x7f]", value) or PRIVATE_TEXT.search(decoded)
                or _PRIVATE_ARG.search(decoded) or _SENSITIVE_OPTION.match(decoded.strip()))


def redact_secrets(text: Any) -> str:
    """Remove query tokens, Bearer/Basic credentials, and URL secrets from error text."""
    s = str(text or "").strip()
    if not s:
        return "Request failed"
    s = _SECRET_QUERY_RE.sub(r"\1[REDACTED]", s)
    s = _SECRET_BEARER_RE.sub(r"\1[REDACTED]", s)
    s = _SECRET_BASIC_RE.sub(r"\1[REDACTED]", s)
    # Do not try to split cookie jars, proxy credentials or an echoed argv.
    decoded = urllib.parse.unquote(s)
    if (_PRIVATE_ARG.search(decoded) or any(_SENSITIVE_OPTION.match(w.strip("'\"[],"))
                                             for w in decoded.split() if "-" in w)):
        return "[REDACTED]"
    return s


def safe_url_for_log(url: str) -> str:
    """Return scheme://host/path with query string, fragment, and userinfo stripped."""
    try:
        p = urllib.parse.urlparse(url)
        host = p.hostname or ""
        port = f":{p.port}" if p.port and p.port not in {80, 443} else ""
        return f"{p.scheme}://{host}{port}{p.path}"
    except Exception:
        return "<url>"


def sanitize_public_target(value: Any) -> str:
    """Sanitize a target/URL before exposing it in public error envelopes or Markdown."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    qualified = re.fullmatch(r"([\w-]+:)(https?://.+)", raw, re.I)
    if qualified:
        return qualified[1] + safe_url_for_log(qualified[2])
    if raw.lower().startswith(("http://", "https://")):
        return safe_url_for_log(raw)
    return redact_secrets(raw)


def _url_origin(url: str) -> Tuple[str, str, int]:
    p = urllib.parse.urlparse(url)
    scheme = (p.scheme or "").lower()
    host = (p.hostname or "").lower().rstrip(".")
    try:
        port = p.port or (443 if scheme == "https" else 80)
    except ValueError:
        port = 443 if scheme == "https" else 80
    return (scheme, host, port)


@dataclass
class HttpResponse:
    status: int
    url: str
    headers: Dict[str, str]
    body: bytes

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text())


HttpTransport = Callable[
    [str, str, Dict[str, str], Optional[bytes], float, bool],
    HttpResponse,
]
CmdRunner = Callable[[List[str], float], Tuple[int, str, str]]


def _is_forbidden_resolved_ip(ip: ipaddress._BaseAddress, *, allow_tun_fake_ip: bool = False) -> bool:
    if allow_tun_fake_ip and isinstance(ip, ipaddress.IPv4Address) and ip in _FAKE_IP_NET:
        return False
    return not ip.is_global


def validate_public_url(
    url: str,
    *,
    enforce_allowlist: bool = False,
    check_dns: bool = False,
) -> str:
    """Reject non-HTTP(S) schemes, non-standard ports, userinfo, and private/non-public hosts."""
    raw = (url or "").strip()
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Only public http/https URLs are allowed.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URLs containing credentials are not allowed.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid URL port.") from exc
    if port not in {None, 80, 443}:
        raise ValueError(f"Blocked non-standard port: {port}")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("URL is missing a hostname.")
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError(f"Blocked non-public host: {host!r}")
    is_literal_ip = False
    try:
        ip = ipaddress.ip_address(host)
        is_literal_ip = True
        if not ip.is_global:
            raise ValueError(f"Blocked non-public IP address: {host!r}")
    except ValueError as exc:
        if "Blocked non-public" in str(exc):
            raise
        if host.isdigit() or re.fullmatch(r"0x[0-9a-f]+", host):
            raise ValueError(f"Blocked numeric host: {host!r}")

    if enforce_allowlist:
        if is_literal_ip or (host not in _PUBLIC_SOURCE_HOSTS
                             and not _ALLOWED_OUTBOUND_HOST_RE.search(host)):
            raise ValueError(f"Blocked unapproved outbound host: {host!r}")

    if check_dns and not is_literal_ip:
        _check_resolved_host(host, port or (443 if parsed.scheme == "https" else 80), required=True)
    return raw


PROXY_SWITCH = "YICHEN_RESEARCH_PROXY"
_PROXY_KEYS = ("https_proxy", "http_proxy", "no_proxy")


def _proxy_env() -> Dict[str, str]:
    """Explicit proxy variables read like the standard library: a lowercase name wins, an empty lowercase value
    cancels the uppercase one, and uppercase HTTP_PROXY is ignored under CGI (httpoxy). Never read OS-wide
    proxy settings or a project file."""
    found: Dict[str, str] = {}
    lower: Dict[str, str] = {}
    for name, value in os.environ.items():
        key = name.lower()
        if key not in _PROXY_KEYS:
            continue
        if name == key:
            lower[key] = value
        elif value.strip():
            found[key] = value.strip()
    if "REQUEST_METHOD" in os.environ:
        found.pop("http_proxy", None)
    for key, value in lower.items():
        if value.strip():
            found[key] = value.strip()
        else:
            found.pop(key, None)
    return found


def _proxy_address(value: str) -> Optional[str]:
    """An http:// proxy rebuilt as http://[userinfo@]host[:port], or None when unusable.

    urllib cannot speak TLS to a proxy, so an https:// proxy URL would send its credentials in clear text: refused.
    Paths, queries, fragments and control characters are refused, and the address is rebuilt from its parts, so
    the proxy shown is the proxy used, here and in child tools."""
    raw = value.strip()
    if not raw or re.search(r"[\s\x00-\x1f\\]", raw):
        return None
    try:
        p = urllib.parse.urlsplit(raw if "://" in raw else "http://" + raw)
        port = p.port
    except ValueError:
        return None
    if (p.scheme != "http" or not p.hostname or p.path not in {"", "/"} or p.query or p.fragment
            or port == 0):
        return None
    userinfo = p.netloc.rpartition("@")[0] if "@" in p.netloc else ""
    host = f"[{p.hostname}]" if ":" in p.hostname else p.hostname
    return f"http://{userinfo + '@' if userinfo else ''}{host}{':' + str(port) if port else ''}"


def proxy_status() -> Dict[str, Any]:
    """What the free tier does with proxy variables. Values are shown without userinfo."""
    env = _proxy_env()
    mode = (os.environ.get(PROXY_SWITCH) or "env").strip().lower()
    mode = "off" if mode in {"off", "0", "false", "no", "direct"} else "env"
    proxies = {k[:-6]: v for k, v in env.items() if k != "no_proxy"}
    usable = {scheme: url for scheme, url in ((s, _proxy_address(v)) for s, v in proxies.items()) if url}
    # Rebuilt addresses always start with http://. Drop userinfo; IPv6 hosts keep their brackets.
    shown = {scheme: "http://" + url[len("http://"):].rpartition("@")[2] for scheme, url in usable.items()}
    status: Dict[str, Any] = {"mode": mode, "detected": sorted(k.upper() for k in env),
                              "active": mode == "env" and bool(usable), "proxies": shown,
                              "switch": PROXY_SWITCH}
    unusable = sorted(k.upper() + "_PROXY" for k in proxies if k not in usable)
    if unusable:
        status["unsupported"] = unusable  # e.g. socks5://, which urllib cannot use
    return status


_LAN_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home.arpa", ".localdomain")


def _proxies_for(url: str) -> Dict[str, str]:
    """Per-hop proxy for this URL's own scheme only. Empty means direct (with the strict local DNS check).
    Loopback, private, single-label LAN names and NO_PROXY hosts stay direct."""
    status = proxy_status()
    if not status["active"]:
        return {}
    parts = urllib.parse.urlsplit(url)
    scheme, host = parts.scheme.lower(), (parts.hostname or "").lower().rstrip(".")
    try:
        if not ipaddress.ip_address(host).is_global:
            return {}
    except ValueError:
        if "." not in host or host == "localhost" or host.endswith(_LAN_SUFFIXES):
            return {}
    env = _proxy_env()
    if env.get("no_proxy") and urllib.request.proxy_bypass_environment(host, {"no": env["no_proxy"]}):
        return {}
    address = _proxy_address(env.get(scheme + "_proxy", "")) if scheme in ("http", "https") else None
    return {scheme: address} if address else {}


def proxy_opener(url: str, *handlers: Any) -> Tuple[Any, bool]:
    """Build a urllib opener that honours explicit proxy variables for this URL only."""
    proxies = _proxies_for(url)
    return urllib.request.build_opener(urllib.request.ProxyHandler(proxies), *handlers), bool(proxies)


def proxy_hint() -> str:
    """One sentence for network failures. Empty when proxies are neither set nor relevant."""
    status = proxy_status()
    if status.get("unsupported"):
        return (f"检测到 {'、'.join(status['unsupported'])}，但无法使用：免费层只支持 http://主机:端口 形式的代理地址，"
                "不带路径，账号密码要百分号编码。到网站的连接仍是 HTTPS；https:// 代理地址会让 Python 明文发送代理密码，"
                "SOCKS 代理请换成 HTTP 代理端口。")
    if status["detected"] and status["mode"] == "off" and any(k != "NO_PROXY" for k in status["detected"]):
        return f"检测到代理环境变量，但 {PROXY_SWITCH}=off 让免费层直连。代理型网络请去掉该设置。"
    if status["active"]:
        return "免费层正经由代理 " + "、".join(sorted(set(status["proxies"].values()))) + " 出网，请确认代理可用。"
    return ""


_NETWORK_FAILURES: Dict[str, int] = {}


def _note_network_failure(url: str) -> None:
    host = (urllib.parse.urlsplit(url).hostname or "?").lower()
    _NETWORK_FAILURES[host] = _NETWORK_FAILURES.get(host, 0) + 1


def network_report(*, reset: bool = False) -> Optional[Dict[str, Any]]:
    """Connection failures in this process (not HTTP errors). Free-tier error codes alone cannot show them."""
    if not _NETWORK_FAILURES:
        return None
    hosts = sorted(_NETWORK_FAILURES, key=lambda h: -_NETWORK_FAILURES[h])
    status = proxy_status()
    report: Dict[str, Any] = {"failed_connections": sum(_NETWORK_FAILURES.values()), "hosts": hosts[:8],
                              "proxy": {k: status[k] for k in ("mode", "active", "detected", "proxies") if status.get(k)}}
    hint = proxy_hint()
    if not hint:
        hint = ("未检测到 HTTPS_PROXY/HTTP_PROXY。若这台机器只能经代理出网，请在运行命令的环境里设置 "
                "HTTPS_PROXY=http://主机:端口 后重试；直连网络请检查 DNS 与防火墙。")
    report["hint"] = hint
    report["note"] = ("这些失败是连接层错误，结果里的 public_search_unavailable 等代码在此情况下不代表平台或索引本身不可用。")
    if reset:
        _NETWORK_FAILURES.clear()
    return report


def _check_resolved_host(host: str, port: int, *, required: bool) -> None:
    """Reject private resolutions. Behind a proxy, a local DNS failure is left to the proxy."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        if required:
            raise PublicTransportError(f"DNS lookup failed for {host}") from exc
        return
    if not infos and required:
        raise PublicTransportError(f"DNS returned no addresses for {host}")
    for info in infos:
        resolved_ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        if _is_forbidden_resolved_ip(resolved_ip, allow_tun_fake_ip=True):
            raise ValueError(f"Blocked non-public DNS resolution for {host!r}")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


def _read_bounded(stream: Any, max_bytes: int = MAX_HTTP_BYTES) -> bytes:
    chunk = stream.read(max_bytes + 1)
    if len(chunk) > max_bytes:
        raise PublicTransportError("Upstream response exceeded size limit.")
    return chunk


def _decompress_bounded_gzip(raw: bytes, max_bytes: int) -> bytes:
    import io

    out = bytearray()
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
        while True:
            buf = gz.read(65536)
            if not buf:
                break
            out.extend(buf)
            if len(out) > max_bytes:
                raise PublicTransportError("Decompressed response exceeded size limit.")
    return bytes(out)


def _decompress_bounded_zlib(raw: bytes, wbits: int, max_bytes: int) -> bytes:
    decomp = zlib.decompressobj(wbits)
    out = decomp.decompress(raw, max_bytes + 1)
    if len(out) > max_bytes or decomp.unconsumed_tail:
        raise PublicTransportError("Decompressed response exceeded size limit.")
    return out


def _decompress_body(raw: bytes, headers: Dict[str, str], max_bytes: int = MAX_HTTP_BYTES) -> bytes:
    enc = ""
    for k, v in headers.items():
        if k.lower() == "content-encoding":
            enc = v.lower().strip()
            break
    if not raw or not enc:
        return raw
    try:
        if "gzip" in enc:
            return _decompress_bounded_gzip(raw, max_bytes)
        if "deflate" in enc:
            try:
                return _decompress_bounded_zlib(raw, zlib.MAX_WBITS, max_bytes)
            except zlib.error:
                return _decompress_bounded_zlib(raw, -zlib.MAX_WBITS, max_bytes)
    except PublicTransportError:
        raise
    except Exception as exc:
        raise PublicTransportError(f"Corrupt compressed response ({type(exc).__name__}).") from None
    return raw


class PublicTransportError(RuntimeError):
    """No conclusive public response. Never use this failure to authorise a purchase."""

    def __init__(self, message, *, is_timeout=False):
        super().__init__(message)
        self.is_timeout = is_timeout


def default_http_transport(
    method: str,
    url: str,
    headers: Dict[str, str],
    body: Optional[bytes],
    timeout: float,
    follow_redirects: bool = True,
) -> HttpResponse:
    """Pure stdlib HTTP transport with per-hop SSRF validation, bounded reads, and secret redaction."""
    cur_method = method.upper()
    cur_url = url
    cur_body = body
    cur_headers = {
        "User-Agent": DEFAULT_UA,
        "Accept-Encoding": "gzip, deflate",
    }
    cur_headers.update(headers)

    from .source_policy import check_hop
    previous = None
    for _hop in range(MAX_REDIRECT_HOPS + 1):
        check_hop(cur_url, previous)
        previous = cur_url
        # Policy and the host allowlist always run first. Explicit proxy variables are honoured per hop.
        opener, proxied = proxy_opener(cur_url, _NoRedirectHandler())
        safe_url = validate_public_url(cur_url, enforce_allowlist=True, check_dns=not proxied)
        if proxied:
            parsed_hop = urllib.parse.urlsplit(safe_url)
            _check_resolved_host(parsed_hop.hostname or "", parsed_hop.port or
                                 (443 if parsed_hop.scheme == "https" else 80), required=False)
        req = urllib.request.Request(safe_url, data=cur_body, headers=cur_headers, method=cur_method)
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = int(resp.status)
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                raw = _decompress_body(_read_bounded(resp), resp_headers)
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            try:
                raw = _decompress_body(_read_bounded(exc), resp_headers) if exc.fp else b""
            except Exception:
                raw = b""
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            _note_network_failure(safe_url)
            hint = proxy_hint()
            _is_to = isinstance(exc, (socket.timeout, TimeoutError)) or isinstance(
                getattr(exc, "reason", None), (socket.timeout, TimeoutError))
            raise PublicTransportError(f"Network error contacting {safe_url_for_log(safe_url)} ({type(exc).__name__})"
                                       + (f". {hint}" if hint else ""), is_timeout=_is_to) from None

        if follow_redirects and status in {301, 302, 303, 307, 308} and resp_headers.get("location"):
            next_url = urllib.parse.urljoin(safe_url, resp_headers["location"])
            if _url_origin(safe_url) != _url_origin(next_url):
                for hdr_key in [k for k in list(cur_headers) if k.lower() in {"authorization", "cookie", "x-goog-api-key", "x-api-key", "proxy-authorization"}]:
                    cur_headers.pop(hdr_key, None)
            if status == 303 or (status in {301, 302} and cur_method == "POST"):
                cur_method = "GET"
                cur_body = None
            cur_url = next_url
            continue

        if _SECRET_QUERY_RE.search(safe_url):
            safe_url = safe_url_for_log(safe_url)
            if not follow_redirects:
                resp_headers.pop("location", None)
        return HttpResponse(status=status, url=safe_url, headers=resp_headers, body=raw)

    raise PublicTransportError(f"Too many redirects calling {safe_url_for_log(cur_url)}")


def trusted_tool_path(path: Path, *, directory: bool = False) -> bool:
    """Check both a launcher (including npm/Homebrew links) and its destination."""
    if not path.is_absolute() or ".." in path.parts:
        return False
    try:
        resolved = path.resolve(strict=True)
        cwd = Path.cwd()
        if cwd not in {Path(cwd.anchor), Path.home()} and (cwd in resolved.parents or cwd == resolved or cwd in path.parents):
            return False
        if not (resolved.is_dir() if directory else resolved.is_file()):
            return False
        for entry in {path, *path.parents, resolved, *resolved.parents}:
            info = entry.stat()
            # macOS installs app bundles and their helpers as admin (gid 80) writable.
            app_admin = (sys.platform == "darwin" and info.st_gid == 80
                         and entry.resolve().is_relative_to("/Applications"))
            if ((hasattr(os, "geteuid") and info.st_uid not in {0, os.geteuid()})
                    or info.st_mode & stat.S_IWOTH or (info.st_mode & stat.S_IWGRP and not app_admin)):
                return False
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def _tool_dirs() -> List[str]:
    # Never search the working tree, empty/relative entries, or temporary PATH overrides.
    home = Path.home()
    roots = {Path(p) for p in ("/bin", "/usr/bin", "/usr/local/bin", "/opt/homebrew/bin", "/opt/local/bin")}
    roots.update(home / p for p in ("bin", ".local/bin", ".npm-global/bin", ".cargo/bin", ".volta/bin"))
    return [p for p in os.get_exec_path() if (Path(p) in roots or
            (p.endswith("/bin") and home / ".nvm/versions/node" in Path(p).parents))
            and trusted_tool_path(Path(p), directory=True)]


def resolve_binary(name: str) -> str:
    """Resolve an installed tool or a user-specified absolute executable, never a relative path."""
    if not name or sensitive_argument(name):
        return ""
    if name.startswith("~") and not name.startswith("~/"):
        return ""
    binary = Path(name).expanduser()
    if binary.is_absolute():
        candidates = [binary]
    elif re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", name):
        home = Path.home()
        candidates = [Path(d) / name for d in _tool_dirs()]
        candidates.extend(d / name for d in (home / ".local/bin", home / ".npm-global/bin", Path("/opt/homebrew/bin")))
    else:
        return ""
    for candidate in candidates:
        if trusted_tool_path(candidate) and os.access(candidate, os.X_OK):
            return str(candidate)
    return ""


def configured_tool(value: str, name: str, runner: CmdRunner) -> str:
    """A custom runner owns its own filesystem. Never fall back from a rejected override."""
    if not value:
        return resolve_binary(name)
    if (sensitive_argument(value) or (value != Path(value).name and not Path(value).is_absolute()
                                      and not value.startswith("~/"))):
        return ""
    if Path(value).name not in {name, name + ".exe"}:
        # Adapter tests and remote runners can supply an opaque tool identifier.
        return value if runner is not default_cmd_runner and re.fullmatch(r"[\w.-]+", value) else ""
    if runner is not default_cmd_runner:
        return value
    return resolve_binary(value)


def tool_environment() -> Dict[str, str]:
    """The minimal environment every local tool receives. No credentials, only an explicit usable proxy."""
    allowed = ("HOME", "USER", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT", "TEMP", "TMP")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    env["PATH"] = os.pathsep.join(_tool_dirs()) or os.defpath
    if proxy_status()["active"]:
        # Same explicit proxy as the HTTP transport. Malformed or SOCKS values are not passed on.
        for key, value in _proxy_env().items():
            if key == "no_proxy" or _proxy_address(value):
                env[key.upper()] = env[key] = value if key == "no_proxy" else _proxy_address(value) or ""
    return env


def default_cmd_runner(argv: List[str], timeout: float = 25.0) -> Tuple[int, str, str]:
    """Run array argv with a minimal environment. Never echo commands on failure."""
    if not argv or not argv[0] or sensitive_argument(argv[0]):
        raise ValueError("Missing local tool.")
    # The interpreter already running this CLI may run its own yt_dlp module, nothing else.
    own = bool(sys.executable) and argv[0] == sys.executable and argv[1:4] == ["-I", "-m", "yt_dlp"]
    binary = argv[0] if own else resolve_binary(argv[0])
    if not binary:
        # Do not retry a rejected explicit path or an unsafe link via PATH.
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", argv[0])
                or any(os.path.lexists(os.path.join(d, argv[0])) for d in _tool_dirs())):
            raise ValueError("Untrusted local tool.")
        binary = argv[0]
    for arg in argv[1:]:
        if arg == "--no-cookies":
            continue
        if sensitive_argument(arg):
            raise ValueError("Refusing private command arguments.")
    try:
        proc = subprocess.run(
            [binary, *argv[1:]], env=tool_environment(), stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired:
        raise subprocess.TimeoutExpired("local tool", timeout) from None
    except (OSError, UnicodeError):
        raise OSError("Local tool failed.") from None
    if proc.stderr and _ytdlp_reason(proc.stderr) in {"bot_check", "rate_limited"}:
        # A fixed phrase: the raw text names cookie options and would be redacted as a whole.
        return proc.returncode, proc.stdout, {"bot_check": "Sign in to confirm you're not a bot",
                                              "rate_limited": "HTTP Error 429"}[_ytdlp_reason(proc.stderr)]
    return proc.returncode, proc.stdout, redact_secrets(proc.stderr) if proc.stderr else ""


def has_binary(name: str) -> bool:
    if name == "yt-dlp":
        return bool(ytdlp_command())
    return bool(resolve_binary(name))


YTDLP_SWITCH = "YICHEN_RESEARCH_YTDLP"


def _interpreter_has_ytdlp() -> bool:
    """yt-dlp installed into the interpreter that runs this CLI (for example its virtualenv)."""
    import importlib.util
    try:
        return importlib.util.find_spec("yt_dlp") is not None
    except (ImportError, ValueError):
        return False


def ytdlp_command() -> List[str]:
    """argv prefix for yt-dlp. Checked in order: explicit path, PATH tools, the running interpreter's
    bin directory and active virtualenv, then ``python -m yt_dlp`` in the running interpreter."""
    configured = os.environ.get(YTDLP_SWITCH, "").strip()
    if configured:
        # An explicit setting never falls back silently to another copy.
        path = resolve_binary(configured) if Path(configured).expanduser().is_absolute() else ""
        return [path] if path else []
    found = resolve_binary("yt-dlp")
    if found:
        return [found]
    exe = Path(sys.executable) if sys.executable else None
    dirs = [exe.parent] if exe and exe.is_absolute() else []
    venv = os.environ.get("VIRTUAL_ENV", "")
    if venv and Path(venv).is_absolute():
        dirs.append(Path(venv) / ("Scripts" if os.name == "nt" else "bin"))
    for folder in dirs:
        for name in ("yt-dlp", "yt-dlp.exe"):
            candidate = folder / name
            if trusted_tool_path(candidate) and os.access(candidate, os.X_OK):
                return [str(candidate)]
    if exe and exe.is_absolute() and _interpreter_has_ytdlp():
        return [str(exe), "-I", "-m", "yt_dlp"]
    return []


def ytdlp_location() -> str:
    """Where the yt-dlp that would run comes from. A category only, never a local path."""
    cmd = ytdlp_command()
    if not cmd:
        return ""
    if cmd[1:] == ["-I", "-m", "yt_dlp"]:
        return "当前 Python 的 yt_dlp 模块"
    if os.environ.get(YTDLP_SWITCH, "").strip():
        return YTDLP_SWITCH + " 指定路径"
    exe = Path(sys.executable).parent if sys.executable else None
    venv = os.environ.get("VIRTUAL_ENV", "")
    if exe and Path(cmd[0]).parent == exe:
        return "当前 Python 所在目录"
    if venv and Path(cmd[0]).parent.parent == Path(venv):
        return "当前虚拟环境"
    return "系统 PATH"


_YTDLP_LAST: Dict[str, str] = {}


def ytdlp_failure() -> Tuple[str, str]:
    """(code, message) for the latest failed yt-dlp read in this process."""
    reason = _YTDLP_LAST.get("reason", "")
    if reason == "missing":
        return ("yt_dlp_missing", "yt-dlp was not found. Install it for this Python (python -m pip install yt-dlp) "
                                  f"or set {YTDLP_SWITCH} to its absolute path, then run doctor.")
    if reason == "bot_check":
        return ("public_login_required", "The platform asked yt-dlp to sign in to confirm it is not a bot. "
                                         "This depends on the network's IP reputation. The free tier never uses "
                                         "cookies. Retry later, from another network, or use an official key.")
    if reason == "rate_limited":
        return ("public_read_limited", "The platform rate limited yt-dlp. Wait before retrying.")
    return ("public_access_required", "yt-dlp could not read this public item.")


def _ytdlp_reason(stderr: str) -> str:
    text = (stderr or "").casefold()
    if "confirm you" in text and "not a bot" in text or "sign in to confirm" in text:
        return "bot_check"
    if "http error 429" in text or "too many requests" in text:
        return "rate_limited"
    return "failed"


def run_ytdlp_json(
    target: str,
    *,
    cmd_runner: CmdRunner = default_cmd_runner,
    extra_args: Optional[List[str]] = None,
    timeout: float = 30.0,
) -> Optional[Dict[str, Any]]:
    """Invoke local yt-dlp safely (--ignore-config --no-cookies --dump-single-json)."""
    clean_target = (target or "").strip()
    if sensitive_argument(clean_target):
        raise ValueError("Refusing private media arguments.")
    if clean_target.lower().startswith(("http://", "https://")):
        proxied = bool(_proxies_for(clean_target))
        validate_public_url(
            clean_target,
            enforce_allowlist=True,
            check_dns=(cmd_runner is default_cmd_runner and not proxied),
        )
        if proxied and cmd_runner is default_cmd_runner:
            hop = urllib.parse.urlsplit(clean_target)
            _check_resolved_host(hop.hostname or "", 443 if hop.scheme == "https" else 80, required=False)
    elif not re.fullmatch(r"ytsearch[1-9][0-9]?:.+|[A-Za-z0-9_][A-Za-z0-9_-]{10}", clean_target):
        raise ValueError("Invalid yt-dlp target.")
    if cmd_runner is default_cmd_runner:
        prefix = ytdlp_command()
        if not prefix:
            _YTDLP_LAST["reason"] = "missing"
            return None
    else:
        prefix = ["yt-dlp"]
    argv = [
        *prefix,
        "--ignore-config",
        "--no-plugin-dirs",
        "--no-cookies",
        "--skip-download",
        "--dump-single-json",
        "--no-warnings",
        "--socket-timeout",
        "15",
    ]
    if extra_args:
        options = iter(extra_args)
        for opt in options:
            if opt in {"--no-playlist", "--simulate", "--no-cache-dir", "--flat-playlist", "--write-comments"}:
                continue
            if opt in {"--retries", "--playlist-end"} and re.fullmatch(r"[0-9]+", next(options, "")):
                continue
            if opt == "--extractor-args" and re.fullmatch(
                    r"youtube:comment_sort=(?:top|new);max_comments=\d+(?:,\d+){4}", next(options, "")):
                continue
            raise ValueError("Unsupported media option.")
        argv.extend(extra_args)
    argv.extend(["--", clean_target])
    rc, stdout, stderr = cmd_runner(argv, timeout)
    if rc and "no such option: --no-plugin-dirs" in (stderr or ""):  # older than the switch
        rc, stdout, stderr = cmd_runner([arg for arg in argv if arg != "--no-plugin-dirs"], timeout)
    if rc != 0 or not stdout.strip():
        _YTDLP_LAST["reason"] = _ytdlp_reason(stderr)
        return None
    try:
        data = json.loads(stdout)
    except ValueError:
        _YTDLP_LAST["reason"] = "failed"
        return None
    _YTDLP_LAST.pop("reason", None)
    return data


# ---------- Lightweight HTML / SSR / JSON-LD extraction helpers ----------

_SCRIPT_JSON_LD_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_META_TAG_RE = re.compile(r"<meta\s+([^>]+?)/?>", re.IGNORECASE | re.DOTALL)
_ATTR_RE = re.compile(r'([a-zA-Z0-9_:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    text = re.sub(r"<(?:br|/p|/div|/li)\s*/?>", "\n", raw, flags=re.IGNORECASE)
    text = _HTML_TAG_RE.sub("", text)
    text = html_lib.unescape(text)
    return text.strip() or None


def extract_meta_tags(page_html: str) -> Dict[str, str]:
    """Extract OpenGraph / standard <meta property/name=... content=...> pairs."""
    out: Dict[str, str] = {}
    for match in _META_TAG_RE.finditer(page_html):
        attrs: Dict[str, str] = {}
        for k, v1, v2 in _ATTR_RE.findall(match.group(1)):
            attrs[k.lower()] = html_lib.unescape(v1 if v1 != "" else v2)
        key = attrs.get("property") or attrs.get("name")
        val = attrs.get("content")
        if key and val is not None:
            out[key.lower()] = val
    return out


def extract_json_ld(page_html: str) -> List[Any]:
    """Extract all valid JSON-LD payloads embedded in an HTML document."""
    results: List[Any] = []
    for match in _SCRIPT_JSON_LD_RE.finditer(page_html):
        raw = match.group(1).strip()
        if not raw:
            continue
        try:
            results.append(json.loads(raw))
        except ValueError:
            continue
    return results


def extract_assigned_json(page_html: str, marker: str) -> Optional[Any]:
    """Extract a balanced JSON object assigned after ``marker`` (e.g. ``window.__INITIAL_STATE__=``)."""
    idx = page_html.find(marker)
    if idx < 0:
        return None
    start = page_html.find("{", idx + len(marker))
    if start < 0:
        return None
    # Most pages hold plain JSON, which the built-in scanner reads far faster than the loop below.
    # Pages with JavaScript values (undefined, new Set) fail here and are repaired as before.
    try:
        return json.JSONDecoder().raw_decode(page_html, start)[0]
    except (ValueError, RecursionError):
        pass
    depth = 0
    in_str = False
    escape = False
    end = -1
    for i in range(start, len(page_html)):
        ch = page_html[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end <= start:
        return None
    snippet = page_html[start:end]
    # Handle JS literals common in Vue/Pinia __INITIAL_STATE__ (undefined, new Set([...]), new Map([...]))
    snippet = re.sub(r"\bnew\s+(?:Set|Map)\s*\(\s*(\[[^\]]*\])\s*\)", r"\1", snippet)
    snippet = re.sub(r"\bnew\s+(?:Set|Map)\s*\(\s*\)", "[]", snippet)
    snippet = re.sub(r":\s*undefined\b", ": null", snippet)
    snippet = re.sub(r"(?<=[\[,])\s*undefined\b", " null", snippet)
    try:
        return json.loads(snippet)
    except (ValueError, RecursionError):
        return None


def extract_script_by_id(page_html: str, script_id: str) -> Optional[Any]:
    """Extract JSON from <script id="...">...</script>."""
    pattern = re.compile(
        rf'<script[^>]+id=["\']{re.escape(script_id)}["\'][^>]*>(.*?)</script>',
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(page_html)
    if not match:
        return None
    try:
        return json.loads(match.group(1).strip())
    except ValueError:
        return None


def extract_data_sjs_blocks(page_html: str) -> List[Any]:
    """Extract Meta/IG/Threads/FB <script type="application/json" data-sjs> JSON blobs."""
    pattern = re.compile(
        r'<script[^>]+type=["\']application/json["\'][^>]*>(.*?)</script>',
        re.IGNORECASE | re.DOTALL,
    )
    blocks: List[Any] = []
    for match in pattern.finditer(page_html):
        raw = match.group(1).strip()
        if not raw or not raw.startswith(("{", "[")):
            continue
        try:
            blocks.append(json.loads(raw))
        except ValueError:
            continue
    return blocks


def deep_find_dicts(obj: Any, predicate: Callable[[Dict[str, Any]], bool], max_hits: int = 20) -> List[Dict[str, Any]]:
    """Iteratively traverse nested JSON structures and return dicts matching predicate."""
    hits: List[Dict[str, Any]] = []
    stack: List[Any] = [obj]
    while stack and len(hits) < max_hits:
        cur = stack.pop()
        if isinstance(cur, dict):
            if predicate(cur):
                hits.append(cur)
                if len(hits) >= max_hits:
                    break
            for val in cur.values():
                if isinstance(val, (dict, list)):
                    stack.append(val)
        elif isinstance(cur, list):
            for val in reversed(cur):
                if isinstance(val, (dict, list)):
                    stack.append(val)
    return hits
