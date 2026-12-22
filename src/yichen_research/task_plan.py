"""Explicit SocialBatchAPI planning, separate from the offline search planner."""
import re

from .core.products import PRODUCTS, SEARCH_PRODUCTS
from .providers.social_free.catalog import normalize_platform, to_sba_platform
from .providers.social_tiered.search_scope import canonical_queries

LIST_GOALS = {product: mode for mode, product in SEARCH_PRODUCTS.items() if mode != "posts"}
# The planner's own goal names. Three products have other names there, so accept the product IDs
# that matrix and SKILL.md show and send the planner's name. Unknown names never reach the server,
# which would report them as an unsupported product.
PLANNER_GOALS = ("profile", "titles", "posts", "content", "comments", "metrics", "transcript",
                 "search", "search_accounts", "collection", "trending")
GOAL_ALIASES = {"search_posts": "search", "account_posts": "posts", "post": "content"}
# Public price-list fields for the page size of single-list purchases.
_PAGE_FIELDS = {"search": "search", "search_accounts": "account_search",
                "collection": "collection", "trending": "trending"}
_ACCOUNTS = r"账号|帐号|用户|博主|达人|创作者|频道|\b(?:accounts?|users?|creators?|channels?)\b"
_POSTS = r"作品|视频(?!号)|笔记|帖子|文章|\b(?:posts?|videos?)\b"
_LIST_HINTS = {
    "search_accounts": re.compile(_ACCOUNTS + r"|公众号(?!\s*(?:的\s*)?(?:文章|图文|推文|内容|作品))", re.I),
    "collection": re.compile(r"合集|播放(?:列表|清单)|\b(?:playlists?|collections?)\b", re.I),
    "trending": re.compile(r"热榜|热搜|热点榜|热门榜|热(?:度|门|点)排行(?:榜)?|\b(?:trending|hot (?:list|chart|board)|top trends)\b", re.I),
}


def _list_request(body):
    """Make the intended purchase explicit before a legacy planner can choose post search."""
    cue = re.sub(r'https?://[^\s，。；、<>「」“”]+|「[^」]*」|“[^”]*”|‘[^’]*’|"[^"]*"|(?<![A-Za-z0-9])\x27[^\x27]*\x27(?![A-Za-z0-9])',
                 " ", body.get("intent", ""))
    declared = {body[k] for k in ("goal", "choice") if body.get(k)}
    neg = r"(?:不要|不需要|不用|无需|不搜|排除|不查|不看|不含|别搜|别查|别找|别看|\b(?:without|no|exclude|not)\s+)"
    excluded = set()
    for kind, pattern in (("search_accounts", _ACCOUNTS), ("search", _POSTS),
                          ("collection", _LIST_HINTS["collection"].pattern),
                          ("trending", _LIST_HINTS["trending"].pattern)):
        cue, found = re.subn(rf"{neg}\s*(?:搜(?:索)?|查找|查|找|看|取|抓取|返回)?\s*(?:{pattern})", " ", cue, flags=re.I)
        if found:
            excluded.add(kind)
    hints = {k for k, pattern in _LIST_HINTS.items() if pattern.search(cue)
             and not (k == "search_accounts" and body.get("targets"))}
    if excluded and (excluded & (hints | declared) or
                     (not hints and not declared and ("search" in excluded or not re.search(_POSTS, cue, re.I)))):
        raise ValueError("请用 --goal 明确选择所需产品。")
    if not hints and not declared.intersection(LIST_GOALS):
        return
    if len(hints | declared) != 1:
        raise ValueError("请选择一个 --goal search_accounts、collection 或 trending，并分开查询其他产品。")
    goal, = hints | declared
    if goal == "search_accounts" and re.search(_POSTS, cue, re.I):
        raise ValueError("搜作品和搜账号分别计费，请用 --goal 选择一种。")
    body["goal"] = goal
    mode = LIST_GOALS[goal]
    if mode == "trending":
        # A bare number can be a historical date. Only consume an explicit count or credit amount.
        cue = re.sub(r"(?:前|限|top|first|limit)\s*\d{1,3}(?![\d.])|"
                     r"(?<![\d.])\d{1,3}\s*(?:条|个|项|位|名|items?\b|results?\b)|"
                     r"(?:预算(?:不超过|上限|为|是)?|budget)\s*\d+(?![\d.])|"
                     r"(?<![\d.])\d+\s*(?:积分|credits?\b)", " ", cue, flags=re.I)
        if re.search(r"\d|地区|美区|国区|美国|日本|韩国|台湾|中国|全球|周榜|月榜|昨天|昨日|英国|上周|"
                     r"\b(?:region|country|global|US|UK|weekly|monthly|yesterday)\b", cue, re.I):
            raise ValueError("--goal trending 仅支持平台默认热榜。")
        body.setdefault("query", "hot")
    if (not body.get("platform") or not body.get("query") or body.get("targets")
            or any(k in body for k in ("sort", "title_contains", "min_followers", "max_followers",
                                       "comment_limit", "top_k"))):
        raise ValueError(f"请用 --goal {goal} --platform 平台重新选择，搜账号和合集还需 --query 关键词或合集编号。")
    canonical_queries([{"platform": body["platform"], "query": body["query"]}], mode)
    body["platform"] = to_sba_platform(body["platform"])


def _planner_goals(body):
    """Translate product IDs to planner goals. Reject unknown names before sharing the request."""
    for key in ("goal", "choice"):
        value = body.get(key)
        if value is None:
            continue
        goal = GOAL_ALIASES.get(value, value)
        if goal not in PLANNER_GOALS:
            names = "、".join(f"{name}（{spec.label}）" for name, spec in PRODUCTS.items())
            raise ValueError(f"--{key} 不认识 {value!r}，请求未发送。可用九类产品名：{names}。"
                             "服务端原名 search、posts、content、titles、metrics 也可以用。")
        body[key] = goal


def _positive(value):
    return type(value) is int and value > 0


def _price_row(client, platform):
    """One public price row. Any failure only drops the optional note."""
    try:
        prices = client.pricing()
        rows = prices.get("platforms") if isinstance(prices, dict) else None
    except Exception:  # noqa: BLE001 - the note is optional and must never block a quote
        return {}
    if isinstance(rows, dict):
        rows = list(rows.values())
    if not isinstance(rows, list):
        return {}
    return next((r for r in rows if isinstance(r, dict) and r.get("platform") == platform), {})


def _page_billing(client, result):
    """Explain when fewer items cost the same as a full page. Never change the request or the plan."""
    steps = result.get("steps")
    if result.get("status") != "ready" or not isinstance(steps, list) or len(steps) != 1:
        return result
    step = steps[0] if isinstance(steps[0], dict) else {}
    kind = step.get("kind")
    if kind == "search" and step.get("search_type") in ("accounts", "collection", "trending"):
        kind = SEARCH_PRODUCTS[step["search_type"]]
    wanted, field = result.get("effective_limit"), _PAGE_FIELDS.get(kind)
    if not field or not _positive(wanted):
        return result
    whole = step.get("delivers_up_to")
    if _positive(whole) and _positive(step.get("billing_unit_items")):
        # The service delivers the whole paid page itself. Report it; never suggest a new limit.
        if whole <= wanted:
            return result
        unit = step["billing_unit_items"]
        credits = step.get("max_credits") if _positive(step.get("max_credits")) else result.get("reserved_credits")
        price = f"（{credits} 积分）" if _positive(credits) else ""
        note = (f"按页计费：每页最多 {unit} 条。要 {wanted} 条也按整页收费{price}，会交付整页的结果，"
                f"最多 {whole} 条。")
        return dict(result, page_billing=dict(requested_items=wanted, items_per_page=unit,
                                              pages=-(-wanted // unit), delivers_up_to=whole, note=note))
    # Always look up the platform maximum: a suggested size must never exceed it.
    row = _price_row(client, result.get("platform"))
    unit = step.get("billing_unit_items")
    unit = unit if _positive(unit) else row.get(field + "_unit_items")
    cap = row.get(field + "_max_items")
    if not _positive(unit) or wanted % unit == 0:
        return result
    pages = -(-wanted // unit)
    if not _positive(cap) and pages > 1:
        return result  # without the maximum only a single page is known to fit
    full = min(pages * unit, cap) if _positive(cap) else pages * unit
    if full <= wanted:
        return result
    credits = step.get("max_credits") if _positive(step.get("max_credits")) else result.get("reserved_credits")
    price = f"（{credits} 积分）" if _positive(credits) else ""
    note = (f"按页计费：每页最多 {unit} 条。要 {wanted} 条和要 {full} 条的预留与最高扣费相同{price}。"
            f"需要更多样本时把 --limit 改成 {full} 重新询价，不加价。")
    return dict(result, page_billing=dict(requested_items=wanted, items_per_page=unit, pages=pages,
                                          same_price_up_to=full, note=note))


def _quote(client, body, check_reuse, *, notes=True):
    result = client.plan(body, check_reuse=True) if check_reuse else client.plan(body)
    goal = body.get("goal")
    if goal in LIST_GOALS:
        mode = LIST_GOALS[goal]
        steps = result.get("steps") if isinstance(result, dict) else None
        if isinstance(result, dict) and result.get("status") not in (None, "ready") and not steps:
            # A refusal without an executable step buys nothing. Keep the planner's reason and
            # alternatives instead of replacing them with a generic stop.
            return annotate_steps(result)
        step = steps[0] if isinstance(steps, list) and len(steps) == 1 else None
        if (not isinstance(step, dict) or result.get("goal", goal) != goal
                or result.get("platform", body["platform"]) != body["platform"]
                or result.get("search_type", mode) != mode
                or not (step.get("kind") == goal or
                        (step.get("kind") == "search" and step.get("search_type") == mode))
                or step.get("search_type", mode) != mode):
            raise ValueError(f"服务端未确认所需产品，已停止。请核对 --goal {goal} 并使用支持该产品的服务重新询价。")
    if isinstance(result, dict):
        if (result.get("status") != "ready" and goal == "posts" and body.get("query")
                and not body.get("targets")):
            # "posts" reads like post search, but the planner means an account's post list.
            result = dict(result, hint="--goal posts 指账号作品列表，需要用 --target 指定账号。"
                                       "按关键词搜作品请用 --goal search_posts。")
        result = _page_billing(client, result) if notes else result
    return annotate_steps(result)

TEXT = ("intent", "query", "platform", "goal", "choice", "sort", "title_contains")
NUMBERS = ("limit", "comment_limit", "budget_credits", "min_followers", "max_followers", "top_k")
FLAGS = ("fresh", "fit_budget")


FIELDS = TEXT + NUMBERS + FLAGS
QUOTE_EXTRA = tuple(k for k in FIELDS if k not in ("intent", "query", "platform", "limit"))


def add_options(cmd, fields=FIELDS):
    cmd.add_argument("--check-reuse", action="store_true",
                     help="Use --tier sba for an authenticated reuse quote. Keep this flag for a zero-cap run.")
    for field in fields:
        option = "--" + field.replace("_", "-")
        if field in FLAGS:
            cmd.add_argument(option, action="store_true", default=None)
        else:
            cmd.add_argument(option, type=int if field in NUMBERS else str)


def register(sub, shared):
    for name, help_text in (("plan", "Share a task for a free, keyless estimate"),
                            ("run-plan", "Execute a confirmed estimate with a spending cap")):
        cmd = sub.add_parser(name, parents=[shared], help=help_text, allow_abbrev=False)
        cmd.add_argument("--target", dest="targets", action="append")
        add_options(cmd)
        if name == "run-plan":
            cmd.add_argument("--plan-id", required=True)
            cmd.add_argument("--request-id", required=True)
            cmd.add_argument("--max-credits", type=int, required=True)
            cmd.add_argument("--confirm", required=True, action="store_true")
    status = sub.add_parser("plan-status", parents=[shared], help="Read a plan run by ID")
    status.add_argument("run_id")


def _stage_evidence(kind, product, result):
    """Only the flattened final result is visible here. Never promise intermediate fields."""
    from .core.delivery import confirmed_empty_comments, input_report, summarize_inputs
    from .providers.social_sba.adapter import SocialBatchProvider
    reports = []
    mode = LIST_GOALS.get(product)
    if mode:
        kind = "search"
    for row in result["results"]:
        items = []
        if isinstance(row, dict):
            action = kind if kind in ("comments", "profile") else "post"
            platform, payload = "", row
            if mode:
                action = "search"
                platform = normalize_platform(row.get("platform") or result.get("platform"))
                visible = [row] if row.get("search_type", mode) == mode else []
                payload = {"search_type": mode, "items": visible}
            elif "delivered" in row or "failed" in row:
                platform, payload = "wechat", {"articles": [row]}
            try:
                items = SocialBatchProvider._normalize_result(action, platform, row.get("target"), payload)
            except (TypeError, KeyError, AttributeError, ValueError, OverflowError):
                pass
        status = "empty" if product == "comments" and confirmed_empty_comments(row) else None
        reports.append(dict(platform="stage", products=input_report((product,), items, action=kind, status=status)))
    if not reports:
        status = "pending" if result.get("status") in ("queued", "processing", "running") else None
        return input_report((product,), [], action=kind, status=status)
    evidence = summarize_inputs(reports)["stage"]
    if result.get("status") != "completed" and evidence[product]["state"] == "observed":
        evidence[product]["state"] = "limited"
    return evidence


def annotate_steps(result):
    """Label explicit server steps only. Never infer scope from prose or modify the signed request."""
    if not isinstance(result, dict):
        return result
    from .core.products import PRODUCTS
    kinds = {"accounts": "search_accounts", "posts": "account_posts", "directory": "account_posts",
             "content": "post", "metrics": "post", "titles": "post"}

    def product_for(kind, data):
        if kind == "search":
            mode = data.get("search_type", "posts")
            return SEARCH_PRODUCTS.get(mode) if isinstance(mode, str) else None
        return kinds.get(kind, kind)

    stage = result.get("delivered_stage")
    product = product_for(stage, result) if isinstance(stage, str) else None
    if product in PRODUCTS and isinstance(result.get("results"), list):
        result = dict(result, stage_delivery=_stage_evidence(stage, product, result))
    if not isinstance(result.get("steps"), list):
        return result
    ids = []
    for step in result["steps"]:
        kind = step.get("kind") if isinstance(step, dict) else None
        if isinstance(kind, str):
            key = product_for(kind, step)
            if key in PRODUCTS and key not in ids:
                ids.append(key)
    return dict(result, step_products=ids) if ids else result


def execute(client, args):
    result = _execute(client, args)
    if getattr(args, "commercial", False):
        from .core.provenance import enforce, nested_limits
        enforce(nested_limits(result), True)
    return result


def _execute(client, args):
    if args.command == "plan-status":
        if not re.fullmatch(r"plan_[A-Za-z0-9_-]+", args.run_id):
            raise ValueError("Invalid plan run ID.")
        return annotate_steps(client.plan_status(args.run_id))
    body = {k: vars(args)[k] for k in FIELDS + ("targets",) if vars(args).get(k) is not None}
    if args.command == "quote":
        if args.action == "search":
            if not args.platform or len(args.target) != 1:
                raise ValueError("Use plan --platform PLATFORM --query QUERY for search.")
            body["query"] = args.target[0]
        else:
            body["targets"] = args.target
    if args.check_reuse and args.tier != "sba":
        raise ValueError("--check-reuse requires --tier sba.")
    _planner_goals(body)
    _list_request(body)
    budget = body.get("budget_credits")
    if budget is not None and not 1 <= budget <= 10**10:
        raise ValueError("--budget-credits must be positive.")
    # Reject locally instead of sharing nonsense with the planner, which
    # answered rc=0 "unsupported" for these (ranges are the planner's own).
    for field, low, high in (("comment_limit", 1, 1000), ("top_k", 1, 100),
                             ("min_followers", 0, 10**10), ("max_followers", 0, 10**10)):
        value = body.get(field)
        if value is not None and not low <= value <= high:
            raise ValueError(f"--{field.replace('_', '-')} must be between {low} and {high}.")
    if (body.get("min_followers") is not None and body.get("max_followers") is not None
            and body["min_followers"] > body["max_followers"]):
        raise ValueError("--min-followers must not exceed --max-followers.")
    if any(not str(t).strip() for t in body.get("targets") or []):
        raise ValueError("--target must not be empty.")
    if not (body.get("targets") or body.get("query")):
        raise ValueError("Supply --target or --query.")
    if args.command in ("plan", "quote"):
        return _quote(client, body, args.check_reuse)
    if args.tier != "sba" or not args.confirm or args.max_credits < 0 or (not args.max_credits and not args.check_reuse):
        raise ValueError("Execution requires --tier sba, --confirm and an approved --max-credits (zero only with --check-reuse).")
    if budget is not None and args.max_credits > budget:
        raise ValueError("--max-credits exceeds --budget-credits.")
    if not re.fullmatch(r"[a-f0-9]{64}", args.plan_id) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{8,90}", args.request_id):
        raise ValueError("Invalid --plan-id or --request-id.")
    if body.get("goal") in LIST_GOALS:
        checked = _quote(client, body, args.check_reuse, notes=False)  # a re-check before running needs no note
        if checked.get("plan_id") != args.plan_id or checked.get("status") != "ready":
            raise ValueError("计划已变化或当前不可执行，请按原 --goal 重新询价并确认。")
    return annotate_steps(client.run_plan(dict(body, plan_id=args.plan_id, request_id=args.request_id, max_credits=args.max_credits)))
