# 离线分析工具

按已有数据的格式选择命令。输入只是几份网页或短文本时，可直接核对原文。无需把每个研究问题转换成 JSON。

以下参数接在 `python3 -IB "<skill-directory>/scripts/run.py"` 后。路径仅指用户允许读取的本地文件。商业用途保留原有来源限制并加 `--commercial`。

| 已有输入 | 命令 | 输出及局限 |
| --- | --- | --- |
| 已保存的规范化社媒 JSON，含 `items` 数组 | `aggregate result.json` | 汇总去重后的条数、平台分布、可用指标与精选条目。精选条目受长度限制，不能当作全部样本。 |
| 评论明细 CSV、评论命令 JSON 或已保存的计划结果 | `analyze-comments comments.csv` | 去重、分组计数并保留出处。词频不能证明购买意向或总体情绪。 |
| 已整理的主张、摘录、来源和日期 | `review-evidence ledger.json` | 按[证据表格式](../references/evidence.md)检查缺项、日期、显式反证与数字差异，仍需回看上下文。 |

## 需要联网或写文件的处理

保存原文、下载图片和视频、给没有字幕的视频转文字，都用 `save`，见[保存指南](../references/saving.md)。它会写本地文件，只在用户要求时运行。

## 使用限制

`analyze-comments` 和 `review-evidence` 可用 `-` 从标准输入读取。离线工具不会自行向平台补查、扣费或写入记忆。保留原始数据和[逐项交付状态](../references/agent-data-spec.md)，不要用汇总掩盖受限、缺失或失败的输入。
