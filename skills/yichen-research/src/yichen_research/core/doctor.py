"""Minimal, zero-leak diagnostic & capability check (`yichen-research doctor`)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import re
import time
from typing import Any, Dict, List

from .products import requested_products
from .matrix import matrix_summary
from .delivery import delivery_report
from ..providers.social_free.catalog import ALL_SOCIAL_PLATFORMS, PLATFORM_FUNCTION_MATRIX, paid_availability
from ..providers.social_free.http_utils import (HttpTransport, default_http_transport, has_binary,
                                                network_report, proxy_status, ytdlp_location)
from .registry import ProviderRegistry

_OFFICIAL_LABELS: List[tuple[str, str]] = [
    ("threads_api", "Threads 官方免费钥匙"),
    ("youtube_data_api_v3", "YouTube 官方免费钥匙"),
    ("reddit_official_oauth", "Reddit 官方免费钥匙"),
    ("meta_graph_and_ads", "Meta 官方广告库与商业号钥匙"),
    ("zhihu_open_cli", "知乎官方开放接口"),
    ("douyin_open_cli", "抖音官方开放工具"),
]


# One sample is evidence for that operation only.
_FREE_SAMPLES = {
    # Official Accounts have a public hot sample. Channels free search exists only via the opt-in index.
    "wechat": ("hot", ""), "wechat_channels": ("search", "腾讯"),
    "youtube": ("profile", "@3blue1brown"), "reddit": ("collection", "r/MachineLearning"),
    "linkedin": ("search", "OpenAI"), "instagram": ("profile", "instagram"),
    "facebook": ("profile", "facebook"), "threads": ("profile", "@mosseri"),
}
# Free keyword search on these platforms exists only through the anonymous index, which is opt-in.
_INDEX_ONLY_SAMPLES = {"wechat", "wechat_channels"}
_ACTION_LABELS = {"hot": "热榜", "search": "搜作品", "profile": "账号资料", "collection": "合集"}
_ACTION_PRODUCTS = {"hot": "trending", "search": "search_posts", "profile": "profile", "collection": "collection"}
# Why a sample failed, in words a user can act on. Codes are kept in the JSON.
_REASON_HINTS = {
    "needs_authorization": "未抽测：该平台免费搜索只走匿名索引 AnySearch，经用户同意分享公开检索词后，加 --allow-source anysearch 再跑 doctor。"
                           "已知分享链接或文章链接直读不受影响。",
    "source_restricted": "所需辅助来源未授权或被当前模式关闭，见 sources。",
    "public_search_unavailable": "公开路线或索引本次未响应。若同时出现网络提示，先查出网；否则多为上游临时不可用。",
    "public_timeout": "上游超时。",
    "public_read_limited": "平台限流，已进入冷却，稍后再试。",
    "cooldown": "仍在上次限流的冷却期内。",
    "public_login_required": "平台要求登录或人机验证，免费层不带 cookie。",
    "public_access_required": "平台不对匿名访问开放该内容。",
    "empty_result": "上游有响应但没有可核验的记录。",
    "no_usable_items": "有响应但记录不符合样本要求。",
    "probe_failed": "自检程序异常，请附 JSON 输出反馈。",
}
_SAMPLE_QUERY = "AI"

_OFFICIAL_SAMPLES = {
    "threads_api": ("threads", "search", "technology"),
    "youtube_data_api_v3": ("youtube", "hot", ""),
    "reddit_official_oauth": ("reddit", "hot", ""),
    "meta_graph_and_ads": ("facebook", "search", "technology"),
    "zhihu_open_cli": ("zhihu", "search", "人工智能"),
}

_META_ACCESS_HINTS = {
    "meta_ad_library_permission_denied": (
        "Meta 拒绝了广告库权限请求。请核对身份、真实常住地和应用授权。"
        "若常住中国大陆且验证页无此选项，请暂停申请。美国手机号不能替代住址核验。"
        "--region 只筛选广告触达地。可在能访问时用[广告资料库网页版](https://www.facebook.com/ads/library/)查在投广告。"
    ),
    "meta_graph_token_invalid": "Meta 用户口令无效或已过期。请为广告库应用重新授权。",
}

_THREADS_ACCESS_HINTS = {
    "threads_keyword_search_permission_denied": "缺少关键词搜索权限",
    "threads_profile_discovery_permission_denied": "公开主页查询权限不足",
    "threads_trending_topics_permission_denied": "热榜权限不足",
    "threads_token_invalid": "口令无效或已过期",
}


def _probe(provider: Any, platform: str, action: str, value: str, **options: Any) -> Dict[str, Any]:
    started = time.monotonic()
    result: Dict[str, Any] = {"platform": platform, "action": action, "target": f"{platform}_{action}",
                              "ok": False, "items": 0}
    try:
        target = f"{platform}:{value}" if value else platform
        if action == "search":
            env = provider.search([target], limit=2, read_limit=options.pop("read_limit", 0), **options)
        else:
            env = provider.fetch(action, [target], limit=2, include_posts=False, **options)
        expected = {"profile": {"profile"}, "hot": {"hot_topic", "post", "topic"}}
        good = [it for it in env.items if it.platform == platform and (it.title or it.text or it.author_name)
                and it.extra.get("query_match") != "unverified" and not it.extra.get("cached_at")
                and (action not in expected or it.item_type in expected[action])]
        result.update(ok=bool(good) and env.status != "failed", status=env.status, items=len(good),
                      warnings=env.coverage.get("warnings", []),
                      types=sorted({it.item_type for it in good}))
        result["product_delivery"] = delivery_report(requested_products(action, options), env.items,
                                                     action=action, warnings=result["warnings"])
        if env.coverage.get("attempts"):
            result["attempts"] = env.coverage["attempts"]
        scopes = sorted({it.extra["content_scope"] for it in good if it.extra.get("content_scope")})
        result["scopes"] = scopes
        result["index_only"] = bool(good) and all(
            it.extra.get("content_scope") in {"snippet", "indexed_links"} for it in good)
        if not result["ok"]:
            result["reason"] = env.errors[0].get("code") if env.errors else "no_usable_items"
            flags = sorted(set(re.findall(r"--allow-source [a-z-]+", str(env.errors[0].get("message", "")))))
            if env.errors and flags:
                result["needs_flags"] = flags
    except Exception:
        result["reason"] = "probe_failed"
    result["latency_ms"] = int((time.monotonic() - started) * 1000)
    return result


def _threads_check(official: Any, sample: Dict[str, Any]) -> Dict[str, Any]:
    # Standard access can restrict queries to the account's own posts.
    # Preserve the original sample and try one fixed alternative only on a valid empty result.
    sample["sample_query"] = _OFFICIAL_SAMPLES["threads_api"][2]
    search = sample
    if sample.get("reason") == "empty_result":
        search = _probe(official, "threads", "search", "AI")
        search["sample_query"] = "AI"
    operations = {
        "search": search,
        "hot": _probe(official, "threads", "hot", "", region="US"),
        "profile": _probe(official, "threads", "profile", "@threads"),
    }
    for row in operations.values():
        row["authorized"] = True if row["ok"] else None
        if row.get("reason") in _THREADS_ACCESS_HINTS:
            row["authorized"] = False
    passed = sum(row["ok"] for row in operations.values())
    complete = passed == len(operations)
    denied = all(row["authorized"] is False for row in operations.values())
    return {"authorized": True if complete else False if denied else None, "data_ok": complete,
            "partial": 0 < passed < len(operations), "sample": sample, "operations": operations}


def _explain(row: Dict[str, Any], search_type: str = "") -> None:
    """Attach what was sampled, what was not, and why a sample is red."""
    platform, action = row["platform"], row["action"]
    product = "search_accounts" if search_type == "company" else _ACTION_PRODUCTS.get(action, action)
    if search_type == "company":
        row["label"] = "搜公司"
    cells = PLATFORM_FUNCTION_MATRIX[platform]["products"]
    row["product"] = product
    row["untested_products"] = [k for k, v in cells.items() if v["free"] != "unsupported" and k != product]
    if not row.get("ok"):
        row["reason_hint"] = _REASON_HINTS.get(row.get("reason", ""), "见 attempts 与 errors。")
        if row.get("needs_flags"):
            row["reason_hint"] = ("依赖默认关闭的匿名来源，加 " + " ".join(row["needs_flags"]) + " 再跑。"
                                  + ("平台另要求登录。" if row.get("reason") == "public_login_required" else ""))


def run_doctor(
    reg: ProviderRegistry, *, live: bool = False, tier: str = "auto",
    transport: HttpTransport = default_http_transport, probe: str = "default",
) -> Dict[str, Any]:
    """Run only explicit read-only probes. No raw account or sample data leaves this function."""
    tiered = reg.get("social_tiered")
    free, official, client = tiered.free, tiered.official, tiered.sba.client
    if transport is not default_http_transport:
        from ..providers.social_free.adapter import SocialFreeProvider
        free = SocialFreeProvider(transport=transport)
    channels = official.configured_channels()
    configured = {key: bool(channels.get(key)) for key, _ in _OFFICIAL_LABELS}
    setup = official.setup_status()
    checks = {key: {"configured": flag, "authorized": None, "data_ok": None, **setup[key]}
              for key, flag in configured.items()}
    paid: Dict[str, Any] = {"configured": client.has_api_key, "authorized": None, "status_ok": None}
    report: Dict[str, Any] = {
        "ok": True, "live": live, "tier": tier, "matrix": matrix_summary(PLATFORM_FUNCTION_MATRIX),
        "network": {"proxy": proxy_status()},
        "free_tier": {"ready": None, "platforms": len(ALL_SOCIAL_PLATFORMS), "yt_dlp": has_binary("yt-dlp"),
                      "yt_dlp_source": ytdlp_location() or None, "probe": probe,
                      "tinyfish_key_present": bool(os.environ.get("TINYFISH_API_KEY")),
                      "declared_actions": sum(len(row["free"]) for row in PLATFORM_FUNCTION_MATRIX.values()),
                      "sampled_actions": 0, "index_only": None},
        "official_keys": {"configured": sum(configured.values()), "total": len(configured),
                          "channels": configured, "checks": checks},
        "paid_api": paid,
    }
    hints = []
    if not report["free_tier"]["yt_dlp"]:
        hints.append("yt-dlp not found: install with `python -m pip install yt-dlp` or set YICHEN_RESEARCH_YTDLP=/abs/path to improve YouTube/TikTok search, comments and transcripts.")
    report["hints"] = hints
    if not live:
        return report
    if tier == "local":
        raise ValueError("Live checks are available for free, official, sba and auto tiers.")
    if tier in {"auto", "free"}:
        index_allowed = bool({"anysearch", "keenable"} & set(getattr(free, "allow_sources", ()) or ()))

        def public_sample(platform: str) -> Dict[str, Any]:
            if probe == "search":
                action, value = "search", _SAMPLE_QUERY
            else:
                action, value = _FREE_SAMPLES.get(platform, ("hot", ""))
            if action == "search" and platform in _INDEX_ONLY_SAMPLES and not index_allowed:
                row = {"platform": platform, "action": action, "target": f"{platform}_{action}", "ok": False,
                       "skipped": True, "items": 0, "reason": "needs_authorization", "latency_ms": 0}
                _explain(row)
                return row
            options: Dict[str, Any] = {}
            if platform == "linkedin":
                options["search_type"] = "company" if probe != "search" else "posts"
            if platform in _INDEX_ONLY_SAMPLES:
                options["read_limit"] = 1
            row = _probe(free, platform, action, value, **options)
            _explain(row, options.get("search_type", ""))
            return row
        network_report(reset=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            probes = list(pool.map(public_sample, ALL_SOCIAL_PLATFORMS))
        network = network_report(reset=True)
        if network:
            report["network"].update(network)
        passed = sum(row["ok"] for row in probes)
        skipped = sum(bool(row.get("skipped")) for row in probes)
        report["live_probes"] = probes
        partial = sum(row.get("status") == "partial" for row in probes)
        index_only = sum(bool(row.get("index_only")) for row in probes)
        report["free_tier"].update(ready=passed == len(probes) and not partial and not index_only,
                                   passed=passed, partial=partial, skipped=skipped,
                                   sampled_actions=len(probes) - skipped, index_only=index_only,
                                   cells_tested=len(probes) - skipped,
                                   cells_declared=sum(v["free"] != "unsupported" for row in PLATFORM_FUNCTION_MATRIX.values()
                                                      for v in row["products"].values()))
        report["ok"] = report["free_tier"]["ready"]
    if tier in {"auto", "official"}:
        if tier == "official" and not any(configured.values()):
            report["ok"] = False
        for key, check in checks.items():
            if not check["configured"]:
                continue
            if key == "douyin_open_cli":
                try:
                    check["authorized"] = official.douyin_authorized()
                except Exception:
                    check["authorized"] = False
                if not check["authorized"]:
                    report["ok"] = False
                continue
            options = {"search_type": "ads", "region": "DE"} if key == "meta_graph_and_ads" else {}
            probe = _probe(official, *_OFFICIAL_SAMPLES[key], **options)
            if key == "threads_api":
                check.update(_threads_check(official, probe))
                if not check["data_ok"]:
                    report["ok"] = False
                continue
            # An explicit denial concerns this operation, not the entire login.
            authorized = True if probe["ok"] else None
            if key == "meta_graph_and_ads" and probe.get("reason") in _META_ACCESS_HINTS:
                authorized = False
                if probe["reason"] == "meta_ad_library_permission_denied":
                    check["guidance"] = _META_ACCESS_HINTS[probe["reason"]]
            check.update(authorized=authorized, data_ok=probe["ok"], sample=probe)
            if not probe["ok"]:
                report["ok"] = False
    if tier in {"auto", "sba"}:
        try:
            matrix = paid_availability(client.status())
            report["matrix"] = matrix_summary(matrix)
            count = sum(len(row["paid_available"] or []) for row in matrix.values())
            paid.update(status_ok=count == sum(len(row["paid"]) for row in matrix.values()), available_actions=count)
        except Exception:
            paid["status_ok"] = False
        if client.has_api_key:
            try:
                paid["authorized"] = "balance_credits" in client.account()
            except Exception:
                paid["authorized"] = False
        if not paid["status_ok"] or paid["authorized"] is False or (tier == "sba" and not client.has_api_key):
            report["ok"] = False
    return report


def render_doctor_markdown(report: Dict[str, Any]) -> str:
    ft, official, paid = report["free_tier"], report["official_keys"], report["paid_api"]

    def mark(value: Any) -> str:
        return "未验证" if value is None else "通过" if value else "未通过"

    if ft["ready"] is not None:
        public = (f"{ft['passed']}/{ft['platforms']} 个样本有数据，其中 {ft['partial']} 个为部分结果"
                  + (f"，{ft['skipped']} 个因未授权索引未抽测" if ft.get("skipped") else ""))
    else:
        public = "未联网实测"
    summary = report["matrix"]
    network = report.get("network") or {}
    proxy = network.get("proxy") or {}
    if proxy.get("active"):
        proxy_line = "- 代理：遵守 " + "、".join(proxy["detected"]) + "，经 " + "、".join(sorted(set(proxy["proxies"].values()))) + " 出网。"
    elif proxy.get("detected") and proxy.get("mode") == "off":
        proxy_line = f"- 代理：检测到 {'、'.join(proxy['detected'])}，但 {proxy['switch']}=off，免费层直连。"
    else:
        proxy_line = "- 代理：未设置 HTTPS_PROXY/HTTP_PROXY，免费层直连。只能经代理出网的机器请先设置后再跑。"
    if proxy.get("unsupported"):
        proxy_line += " " + "、".join(proxy["unsupported"]) + " 不是 http(s) 代理，未使用。"
    ytdlp = ("已找到（" + ft["yt_dlp_source"] + "）") if ft.get("yt_dlp_source") else (
        "未找到，YouTube 评论、部分视频详情、合集和字幕会受限。可在运行本工具的 Python 里 "
        "python -m pip install yt-dlp，或设置 YICHEN_RESEARCH_YTDLP=绝对路径")
    lines = [
        "# yichen-research 状态自检", "",
        f"- {summary['platforms']} 平台 × {summary['products']} 类能力，共 {summary['cells']} 格。"
        f"公开原生 {summary['free'].get('native', 0)} 格，受限 {summary['free'].get('limited', 0)} 格。"
        "声明的路径与本次抽查结果分别统计。",
        f"- 免费层覆盖 {ft['platforms']} 个平台，{public}。",
    ]
    if ft["ready"] is not None:
        label = "关键词搜作品（查询词 AI）" if ft.get("probe") == "search" else "每平台一项（多为热榜、账号资料这类较易通过的格子）"
        lines.append(f"- 抽测范围：{label}，实测 {ft.get('cells_tested', ft['sampled_actions'])}/"
                     f"{ft.get('cells_declared', summary['cells'])} 个免费能力格。分数只说明被抽到的格子，"
                     "不代表搜作品、评论、文字稿等其余格子可用。"
                     + ("要看关键词搜索能力，运行 doctor --live --probe search。" if ft.get("probe") != "search" else ""))
    lines += [
        f"- 公开层声明 {ft['declared_actions']} 个操作（含预览），本次抽测 {ft['sampled_actions']} 项。"
        + (f"其中 {ft['index_only']} 项仅有索引或摘要。" if ft["index_only"] is not None else ""),
        proxy_line,
    ]
    if network.get("failed_connections"):
        lines.append(f"- 网络：本次 {network['failed_connections']} 次连接失败（{'、'.join(network['hosts'][:4])}）。"
                     + network["hint"])
    lines += [
        f"- TinyFish 密钥{'已提供' if ft.get('tinyfish_key_present') else '未提供'}。默认关闭，仅检查环境变量是否存在。",
        f"- yt-dlp {ytdlp}。",
        f"- 官方通道已发现 {official['configured']}/{official['total']} 项配置。"
        "配置说明请运行 yichen-research setup 平台名 --format markdown。",
        f"- 付费通道{'已配置' if paid['configured'] else '未配置'}，服务状态{mark(paid['status_ok'])}，账户读取{mark(paid['authorized'])}。自检不提交任务。",
        "", "| 官方通道 | 配置 | 授权 | 取数 |", "|---|---|---|---|",
    ]
    for key, label in _OFFICIAL_LABELS:
        ch = official["checks"][key]
        data = "部分通过" if ch.get("partial") else mark(ch["data_ok"])
        auth = "分项见下" if ch.get("partial") else mark(ch["authorized"])
        config = "有" if ch["configured"] else "缺 " + "、".join(ch["missing"])
        lines.append(f"| {label} | {config} | {auth} | {data} |")
    ig = official["checks"]["meta_graph_and_ads"]
    if ig["instagram_profile_missing"]:
        lines += ["", "Instagram 专业账户资料另需核对 " + "、".join(ig["instagram_profile_missing"])
                  + "。广告检索和资料查询分开配置，见 yichen-research setup meta --format markdown。"]
    operations = official["checks"].get("threads_api", {}).get("operations")
    if operations:
        lines.extend(["", "Threads 只验证下列样本，搜索范围和可查账号取决于应用审核。"])
        if operations["search"].get("sample_query") == "AI":
            lines.append("- technology 查询为空，补测 AI。")
        for action, label in [("hot", "美国热榜"), ("search", "关键词搜索"), ("profile", "公开主页 @threads")]:
            row = operations[action]
            reason = row.get("reason", "未通过")
            outcome = f"通过，取得 {row['items']} 条" if row["ok"] else _THREADS_ACCESS_HINTS.get(reason, reason)
            lines.append(f"- {label}（{outcome}）")
    reason = official["checks"].get("meta_graph_and_ads", {}).get("sample", {}).get("reason")
    if reason in _META_ACCESS_HINTS:
        lines += ["", _META_ACCESS_HINTS[reason]]
    if "live_probes" in report:
        lines += ["", "| 免费平台 | 抽测项 | 有效记录 | 耗时 | 说明 |", "|---|---|---|---|---|"]
        for row in report["live_probes"]:
            result = f"{row['items']} 条" if row["ok"] else ("未抽测" if row.get("skipped") else row.get("reason", "失败"))
            if row.get("index_only"):
                result += "（仅索引或摘要）"
            elif row.get("scopes"):
                result += "（" + "、".join(row["scopes"]) + "）"
            if row.get("status") == "partial":
                result += "，部分返回"
            if row.get("warnings"):
                result += " (" + ", ".join(row["warnings"]) + ")"
            note = row.get("reason_hint", "")
            if row.get("untested_products"):
                note = (note + " " if note else "") + f"另有 {len(row['untested_products'])} 类能力未测。"
            label = row.get("label") or _ACTION_LABELS.get(row["action"], row["action"])
            lines.append(f"| {row['platform']} | {label} | {result} | {row['latency_ms']} ms | {note} |")
    return "\n".join(lines) + "\n"
