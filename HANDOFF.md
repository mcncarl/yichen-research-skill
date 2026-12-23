# Yichen Research 0.18.1

- 入口分四块，互不绑定：`references/tasks/` 研究什么，`methods/` 怎么研究（故意留空），`providers/` 拿什么研究，`analysis/` 用什么处理。约定见 [docs/architecture.md](docs/architecture.md)。
- `save` 把公开链接存成 Markdown、图片和视频，说明在 [saving.md](skills/yichen-research/references/saving.md)。公众号和 X 用本包自己的读取器，其他平台沿用 `posts`。每次新建目录，不覆盖。图片和视频只从该平台自己的媒体域名下载。
- `find github` 匿名搜公开仓库。`find xiaoyuzhou` 须 `--allow-source anysearch`。
- 要登录、要浏览器或要大模型的功能不进本包，只在 `saving.md` 列为配件：yichen-content-archive、yichen-bookmarks-export、yichen-asr，都在 yichen-skills 仓库。
- Grok 搜 X 默认关闭，用户本次点名才用，交接格式见 `providers/sources.md`。需要 yichen-grok-consult 0.2.0 以上。
- AnySearch、Nitter、TinyFish 等外部来源仍须显式 `--allow-source` 或同意扣费，默认不启用（逸尘 2026-12-21 定）。
- 未验证：`save --transcribe` 只用真实 yichen-asr 核对过离线计划和缺依赖提示，没有完整转写过。小红书新版页面的字幕字段只有离线样本。
- 修改源码后先运行 `python3 -IB scripts/package_skill.py --sync-skill`，再运行 `--check` 和 `python3 -IB scripts/test_offline.py`。支持 Python 3.9 及以上。
- 发布前用 `python3 -IB scripts/check_public_contract.py` 联网核价，只做匿名询价。文档不写死账号搜索的档位和单价，以 `matrix --live --rates` 为准。复审状态见 [安全说明](SECURITY.md)。
- SocialBatchAPI 按关键词搜作品或搜账号，确认没有结果也收一页，X 和快手除外。判断集中在 `search_contract.confirmed_empty`：收了一页的 0 条是答案，不是失败，不能再搜一次。返回 `partial: true` 表示没法确认，不收费。
- 付费查询先核价、确认范围并设置预算。响应中断后沿用原密钥与状态目录查原单，见[订单恢复](skills/yichen-research/references/agent-data-spec.md#order-recovery)。
- 免费结果先交付，缺失项经授权后依次使用 `--review-gaps`、`--quote-gaps`、`--fill-gaps`。
- 免费层辅助服务、发送字段与授权方式用 `sources` 检查。客户交付加 `--commercial` 并单独核实使用权。
- 平台开放状态与实测交付分开核对，见[验证说明](docs/verification.md)。
