# 四项可选配件

Research 可以直接读取公开作品、分析评论和复核证据。用户只想知道“文章说了什么”时，用 Research 的 `posts` 即可。要长期保留原文和媒体时，才交给内容归档。

四项配件都在 [yichen-skills 合集](https://github.com/mcncarl/yichen-skills)。宿主按需交接任务，缺少配件时先说明用途和安装入口，未经允许不安装、不改用付费服务。Research 本体采用 [MIT 许可](../LICENSE)。四项配件按[合集许可](https://github.com/mcncarl/yichen-skills/blob/main/LICENSE)授权，个人非商业使用免费。用于公司业务（包括内部员工和 Agent）或客户交付前，须事先取得覆盖相应配件的书面授权。文章和媒体的使用权另行确认。

## 内容归档

用户明确要保存公开链接时，读取 [yichen-content-archive](https://github.com/mcncarl/yichen-skills/tree/main/yichen-content-archive) 的使用说明。它支持公众号、小红书、抖音、快手、微博、B 站、X、TikTok、Instagram 和 Threads 的公开作品。只处理指定的公开链接，遇到访问限制就说明缺口。逐条核对保存状态和缺失项。

以下命令使用归档配件自己的安装目录。先确认安装的配件提供 `scripts/archive.py`，再预览清单。确认范围和接收方后执行用户要求的操作。若缺少对应脚本，请提示检查版本，不要用 Research 代替。

```sh
python3 "<归档配件目录>/scripts/archive.py" save --from links.txt --preview
python3 "<归档配件目录>/scripts/archive.py" save --from links.txt
```

## 收藏导出

用户本次明确要求导出自己的抖音收藏、小红书收藏或 X 书签时，使用 [yichen-bookmarks-export](https://github.com/mcncarl/yichen-skills/tree/main/yichen-bookmarks-export)。只交接获准的链接文件，不传账号或会话信息。

只要导出链接就到此为止。需要分析时，先确认哪些公开链接可以发给相应平台和辅助服务，再用 Research 的 `posts --input-file links.txt` 读取。需要归档时，将清单交给内容归档配件。不要在普通日志中列出私人收藏。

## ASR 转写

用户要求将音视频文件转成文字时，使用 [yichen-asr](https://github.com/mcncarl/yichen-skills/tree/main/yichen-asr)。内容归档配件也可以使用它。先说明所选引擎在本机处理还是上传音频，涉及上传或费用时分别取得同意。Research 读取平台现有字幕、按需通过 [SocialBatchAPI 补查文字稿](social-data.md)仍遵循各自的规则。

## Grok 搜 X

仅当用户本次明确要求用 Grok 搜 X 时，才按[按次使用 Grok](../providers/sources.md#按次使用-grok)交接给 [yichen-grok-consult](https://github.com/mcncarl/yichen-skills/tree/main/plugins/yichen-grok-consult)。宿主使用本次获准的公开检索词，Research 仅接收候选链接并回读核实。普通 X 搜索不启动插件。即使已获得配件商用授权，Research 的 `--commercial` 模式也不使用 Grok 搜 X。
