# Yichen Research · 一个入口，四个维度

[SKILL.md](../skills/yichen-research/SKILL.md) 根据用户要求决定需要哪些部分。四个维度可以独立使用。指定读取一批评论可以直接取数，已有本地数据可以直接分析。

| 维度 | 负责什么 | 在 Skill 中的位置 |
| --- | --- | --- |
| 研究任务 | 约定要回答的问题、范围与交付。现有六种任务可以组合。 | `tasks/`，例如[竞品分析](../skills/yichen-research/tasks/competitor-analysis.md) |
| 研究方法 | 预留给未来可复用的研究做法。当前为空，不提供默认方法，也不自动加载。 | `methods/` |
| 数据来源 | 公开网页、获准的本地或历史资料、社媒平台与可选的 SocialBatchAPI。 | [providers/sources.md](../skills/yichen-research/providers/sources.md) |
| 分析与处理工具 | 根据输入按需汇总、清点评论、复核证据表，或把原文存到本地。 | [analysis/tools.md](../skills/yichen-research/analysis/tools.md) · [保存指南](../skills/yichen-research/references/saving.md) |

任务仅描述问题和交付。报告样式放在 `templates/`，证据规范和社媒命令手册放在 `references/`。两者均不决定研究方法。Git 不保存空目录，构建包及运行 `--sync-skill` 时创建空的 `methods/`。直接从 Git 安装时缺少此目录也能使用全部现有能力。

以上目录供 Agent 按需阅读。运行时代码继续由仓库的 `src/yichen_research/` 维护，取数适配器在 `providers/`，分析实现沿用 `core/state.py`、`comment_evidence.py` 和 `evidence.py`。命令行 `plan` 用于社媒任务询价。离线分析不需要联网或访问订单。

## 装进本体，还是做成配件

不用登录、不装浏览器、只靠标准库就能完成的能力放进本包。需要登录、浏览器、大模型或用户付费密钥的能力做成单独安装的配件，本包只约定怎么交接，缺少配件时其他功能照常运行。这样一条命令就能装好，安装前要审查的代码也更少。

| 能力 | 位置 | 约定 |
| --- | --- | --- |
| 保存原文 | `archive/` | 公众号和 X 长文有专用解析，其余平台复用 `posts` 的读取。只写新目录，媒体只从平台自己的域名下载。 |
| GitHub、小宇宙检索 | `find.py` | 不进入 16 × 9 矩阵，不产生询价，也不能触发付费。 |
| 语音转写 | 配件 yichen-asr | 用户点名引擎时才启动。本机引擎拿不到密钥，付费引擎只拿到自己的密钥。 |
| 收藏导出 | 配件 yichen-bookmarks-export | 只接收链接文件，不接触登录态。 |
| Grok 搜 X | 配件 yichen-grok-consult | 用户本次点名才用，只接收候选链接。 |

## 社媒层架构约定

这份约定适用于 0.18.0。社媒是当前已接入的业务域。新增渠道可以独立迭代。改变产品含义、下单前提、回执兼容性或交付状态之前，需要重新审查并验证已有调用方。

| 边界 | 固定约定 | 可独立演进 |
| --- | --- | --- |
| 需求 | `core/products.py` 定义九类产品。`social_free/catalog.py` 按平台与产品展示 16 × 9 矩阵。动作与产品分开建模。 | 来源、可用状态、平台和采集实现 |
| 取数 | `core/registry.py` 注册来源。`social_tiered/router.py` 只把符合条件的输入交给相应渠道。限定免费时不得付费。 | 适配器、授权接入、同等质量下的选路 |
| 费用 | 普通付费查询先明确范围、预算和报价，落盘后提交，费用以实际结算为准。计划执行另用已报价的计划号、请求号和上限。 | 服务定价、接口版本以及支持的产品 |
| 恢复 | 同一账户、同一持久目录、等价请求优先查原批。受理不明时保留待核状态。不得换键绕开。 | 查单接口、后台状态和等待策略 |
| 交付 | CLI 和 Python 分层入口共用逐项判定。原始输入编号与批次内编号分开。只有可归属的可见证据才算交付，失败和待核项保留。 | 解析器、展示布局、补查渠道 |
| 验收 | `core/verification.py` 区分静态路径、历史样本与当版证据。矩阵有 144 格，不保证每格有可用数据。 | 样本、渠道实测与时效 |

## TinySearch 与 TinyFetch

TinyFish 可能单独收费。仅当用户主动选择 TinySearch 并明确接受潜在费用（`--accept-tinyfish-charges`）时，16 平台共用作品搜索入口。先核对目标域名、作品标识、关键词及用途权限。按版块限定的 Reddit 查询也核对版块路径。另行同意读取后才发送本次候选链接，单次最多一批十个链接。第三方金额未知时单独标注，不能将 SocialBatchAPI 零积分解释为全程零费用。

检查服务返回的最终网址，不跟随跳转。仅允许已核对的 www 变体或领英地区域名，须保持作品路径和查询参数。拦截登录页、错误响应和无关文本，保留匹配的搜索线索及其使用限制。页面摘录最多 8,000 字符，仍需核对原文。

## 嵌入其他业务

优先用 `default_registry().get("social")` 的 `fetch` 或 `search`，读取 `ResearchEnvelope` 的逐项交付、汇总、错误与账单。直接使用 `SocialBatchProvider` 时仍须先取得授权并传入正整数 `max_credits`。自定义传输遵守同一约束。原先直接调用底层写入方法的代码须迁移到 Provider。

多个进程共享同一账户时，给 CLI 和 Python 设置同一个受保护的绝对路径 `YICHEN_RESEARCH_STATE_DIR`，也可为 Python 显式指定同一个 `receipt_dir`。默认目录是工作目录下的 `.research-state`。本地按 API 密钥摘要识别账户。换密钥、切换目录或移除回执会失去原有恢复依据，须先核对未结订单。旧版服务缺乏完整结算限额时，只允许可证明上限的固定价请求。

产品选择和投影字段按集合处理。省略排序与显式传入默认排序等价。旧回执只有摘要，若无法确认范围，应按原参数找回或核账。恢复请求仍须严格匹配初次提交的正文摘要和幂等键。

新付费渠道须保留实际派发的输入及批次逐项证据。分流器通过请求内的 `trace.paid` 记录派发范围，适配器通过内部 `_jobs` 和 `_target` 关联作业、目标与可见条目。缺少归属证据时保留待核结果，内部匹配键不进入公开报告。

## 复验

用 `python3 -IB scripts/test_offline.py` 验证接口行为，用 `python3 -IB scripts/package_skill.py --check` 核对随包源码。回归入口为 `tests/test_python_paid_guard.py`、`tests/test_freeze_contract.py`、`tests/test_option_identity.py` 和 `tests/test_mixed_attribution.py`。平台实测见[验收方法](verification.md)，订单与交付字段见[数据协议](../skills/yichen-research/references/agent-data-spec.md)。
