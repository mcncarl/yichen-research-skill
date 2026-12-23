# 数据来源

来源由当前证据缺口和权限决定。已有材料足够时直接分析。允许读取一种来源不表示可以把它的内容传给另一种来源。

| 需要的材料 | 可用入口 | 边界 |
| --- | --- | --- |
| 用户已有文件、评论明细或历史导出 | 本次指定的本地材料，可接[离线工具](../analysis/tools.md) | 只读获准范围。用户限定离线时不联网、不询价。 |
| 公开网页、官网、论文、版本记录 | 宿主 Agent 自带搜索与原文读取 | 根据具体问题设计查询。宿主无法联网时说明缺口。本包没有通用网页搜索接口，今日头条等网页内容也由宿主搜索。 |
| 社媒作品、账号、评论、文字稿、热榜或授权广告 | [社媒数据操作手册](../references/social-data.md) | 优先已有或获准的免费来源。需要批量补取时，逐项确认能否交付及能否分享目标，再考虑 SocialBatchAPI。 |
| 开源项目 | `find github "关键词"` | 匿名查询 GitHub 公开仓库，每分钟次数有限。星数和更新时间只说明热度，不证明质量或可商用。 |
| 播客节目与单集 | `find xiaoyuzhou "关键词" --allow-source anysearch` | 关键词会发给 AnySearch。结果来自公开网页索引，只有标题和摘要，不等于小宇宙站内完整搜索。 |
| 用户自己的收藏 | 收藏导出的链接文件，接 `posts --input-file` 或 `save --input-file` | 需要本人登录导出，由[可选配件](../references/saving.md#可选配件)完成。读取前确认可以把这些链接发给相应平台。 |
| 已往决定、旧报告和原始材料 | 用户指定的历史文件，或已获准使用的 Mote、已有归档 | 可选输入。没有这些工具时不影响其他任务，不自动检索私人记录或写回。 |

平台细则以[来源和配置指南](../references/access-guide.md)为准。取得样本后保留原始链接、时点、覆盖和限制。未经允许，不得将敏感信息拼入检索词、外部索引或报价请求。

## 按次使用 Grok

默认关闭。用户明确要求「这次用 Grok 搜 X」且允许把公开检索词发给 xAI、使用本人 Grok 额度时才走以下步骤。仅限免费、离线、平台直连、禁止外部检索、商用等限制与这条路线冲突时，跳过它。普通 X 查询不给 Grok 发请求。搜索不自动授权登录态回退、批量采集、付费补查或归档。

1. 宿主确认 [Grok Consult](https://github.com/mcncarl/yichen-skills/tree/main/plugins/yichen-grok-consult) 已提供支持 `user_requested_grok` 和 `research_only` 的 `search_x_with_grok`。缺少工具或版本不兼容时说明缺口，不主动安装。单一公开关键词替换下方示例，两次命令保持查询一致。
2. 第一个命令只生成离线计划。由宿主按 `mcp_request` 调用指定工具一次。默认覆盖近 24 小时。按用户要求可设置 `hours`（1 至 168）或 `date`（YYYY-MM-DD）和 `timezone`。不传私人上下文。Research CLI 自身不启动 Grok。此处 `free` 仅表示不消耗 SocialBatchAPI 积分。
3. 插件失败、额度耗尽、缺少原生搜索凭证或返回空列表时如实报告，不调用其他服务补搜。成功时将 `structuredContent` 原样传给第二个命令的标准输入。原帖读取受 `--read-limit` 控制。仅接收候选链接，正文、作者、时间和互动量按回读证据分别核实。未核验的候选不计入样本，数量不代表全站规模。

```sh
yichen-research --tier free search --query 'x:OpenAI' --allow-source grok --plan
yichen-research --tier free search --query 'x:OpenAI' --allow-source grok --candidates - --read-limit 2
```
