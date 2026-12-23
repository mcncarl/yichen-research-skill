# Yichen Research 0.19.1

- 0.19.0 移走内置归档和 GitHub、小宇宙搜索，0.19.1 换了 README 开头并补上选题、投资研究的触发说明。都在公开 main，没有建标签和 Release。配件在 yichen-skills 仓库，一起核验。
- 研究任务、方法、来源和分析工具分开，见 [架构说明](docs/architecture.md)。保留 16 平台 × 9 项操作和 MIT 许可。
- `posts` 读取作品正文，`posts --input-file` 可按授权读清单。归档、收藏导出、ASR、Grok 分开安装，见[配件说明](skills/yichen-research/references/companions.md)。四项商用均需书面授权。
- 归档配件处理公开链接。移除核心本地保存、仓库搜索和播客搜索，保留旧资料库的只读入口。
- Grok 搜 X 默认关闭，用户本次点名才用，交接格式见 `providers/sources.md`。需要 yichen-grok-consult 0.2.0 以上。
- AnySearch、Nitter、TinyFish 等外部来源仍须显式 `--allow-source` 或同意扣费，默认不启用（逸尘 2026-12-21 定）。
- Python 3.9 和 3.12 各通过 963 项离线测试。16 平台的操作清单与 0.18.2 一致，公众号、X、微博可批量读正文。未做真账号、在线采集、付费或发布验收。
- 修改源码后先运行 `python3 -IB scripts/package_skill.py --sync-skill`，再运行 `--check` 和 `python3 -IB scripts/test_offline.py`。支持 Python 3.9 及以上。
- 发布前用 `python3 -IB scripts/check_public_contract.py` 联网核价，只做匿名询价。文档不写死账号搜索的档位和单价，以 `matrix --live --rates` 为准。复审状态见 [安全说明](SECURITY.md)。
- SocialBatchAPI 按关键词搜作品或搜账号，确认没有结果也收一页，X 和快手除外。判断集中在 `search_contract.confirmed_empty`：收了一页的 0 条是答案，不是失败，不能再搜一次。返回 `partial: true` 表示没法确认，不收费。
- 付费查询先核价、确认范围并设置预算。响应中断后沿用原密钥与状态目录查原单，见[订单恢复](skills/yichen-research/references/agent-data-spec.md#order-recovery)。
- 免费结果先交付，缺失项经授权后依次使用 `--review-gaps`、`--quote-gaps`、`--fill-gaps`。
- 免费层辅助服务、发送字段与授权方式用 `sources` 检查。客户交付加 `--commercial` 并单独核实使用权。
- 平台开放状态与实测交付分开核对，见[验证说明](docs/verification.md)。
