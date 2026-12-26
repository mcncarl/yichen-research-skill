# Yichen Research 0.20.1

## What changed

- **Research no longer recommends the paid service on its own.** It delivers the free results, says what is missing and what can still be tried for free. SocialBatchAPI, a service by the author of this Skill, comes up only when you ask how to get the rest or ask for a paid supplement. Prices, quotes and spending limits work as before.
- **Links to SocialBatchAPI carry a source tag** that names this Skill and the page the link was on. It says nothing about you.

## 中文说明

- **不再主动推荐付费服务。** 免费结果照常交付，说清还缺什么、免费还能怎么办。你问怎么拿到剩下的数据，或直接要求付费补查时，才会提到 SocialBatchAPI，并说明它是作者自己的服务。报价和积分上限的规则没变。
- **指向 SocialBatchAPI 的链接带来源标记**，只写明来自这个 Skill 和链接所在的页面，不含你的任何信息。

## Installation

```sh
npx skills add mcncarl/yichen-research-skill
```

After installation, ask your agent to run the bundled `scripts/run.py --version` and verify 0.20.1. See the [English](README.md) and [Chinese](README.zh-CN.md) guides.

## 0.20.0

### What changed

- **Short searches work.** `search youtube "AI video"` now means the same as `search --platform youtube --query "AI video"`. If you mix the two forms or forget the quotes around a longer query, the command says so. It used to report an unknown argument.
- **A faulty reply can no longer pause a source for months.** Requests to wait are still respected for up to one day, which covers daily quotas.
- **Edited or damaged result files get a clear message.** `aggregate` and `merge-gaps` accept files saved by Windows tools, stop at 64 MB, and refuse unusable numbers, missing rows and fields of the wrong type.
- **Large pages are read faster.** A 1 MB page took 5 ms instead of 84 ms in our test, with the same results.
- **A shorter introduction with a real report.** Commands and options moved to a [manual](docs/cli.md). A [contributor guide](CONTRIBUTING.md) explains how to report problems and send changes.
- **Every change is tested automatically** on Python 3.9 and 3.13. Six contributed test files had never been run. They run now.

Thanks to YA0King for pull requests #6, #8 and #11 and for the faster page reader from #12.

### 中文说明

- **搜索可以写得更短。** `search youtube "AI video"` 和 `search --platform youtube --query "AI video"` 是一个意思。两种写法混用，或者多个词忘了加引号，会直接提示怎么改。
- **错误的等待时间有了上限。** 服务要求等到第二天额度重置，仍然照等。对方返回离谱的等待时间时，最多停用一天。
- **结果文件被改过或损坏时，会说清楚哪里不对。** `aggregate` 和 `merge-gaps` 能读 Windows 工具保存的文件，单个文件上限 64 MB，数字不能用、条数对不上、字段类型不对都会拒绝。
- **大网页读得更快。** 实测 1 MB 的网页从 84 毫秒降到 5 毫秒，结果一样。
- **首页变短，并放了一份真实报告。** 命令和参数搬到了[命令行手册](docs/cli.zh-CN.md)，另加了[参与开发](CONTRIBUTING.md)的说明。
- **每次改动都会自动测试**，覆盖 Python 3.9 和 3.13。有六个外部提交的测试文件以前一直没有被运行，现在都会运行。

感谢 YA0King 提交的 #6、#8、#11，以及 #12 里的网页读取提速。

## 0.19.1

### What changed

- **A fuller introduction.** The README now says in plain sentences what the Skill does, what you give it, what you get back and when it costs money.
- **Content topics and investment research are part of the trigger description.** For a company or an investment, the Skill compares what users say with published financial reports and announcements. It gathers public information and gives no buy or sell advice.

### 中文说明

README 开头改成完整介绍，说明它能做什么、要给它什么、最后拿到什么、什么时候要花钱。触发说明补上找选题和投资研究。研究一家公司时，把用户口碑和公开的财报、公告对照着看，只整理公开信息，不给买卖建议。

## 0.19.0

- Research keeps the 16 social platforms, post and article reading, evidence analysis and optional SocialBatchAPI access. Use `posts --input-file` to read a list of links. To save files, pass the list to the standalone Content Archive with `archive.py save --from LINKS.txt`. The built-in `save` and `find` commands have been removed.
- Research 本体保留 16 平台查询、正文读取、分析和 SocialBatchAPI。移除内置归档和 GitHub、小宇宙搜索。内容归档、收藏导出、语音转写、Grok 搜 X 均为[可选配件](skills/yichen-research/references/companions.md)，商用须另获书面授权。

## 0.18.2

### What changed

- **Trial credits are described without naming a login.** The Skill used to say that new accounts get trial credits by signing in with Google. SocialBatchAPI now offers them through more sign-in options, so the Skill only says that eligible new accounts get them. The live quote still shows the current amount.

### 中文说明

原来的提示写着「通过 Google 登录可获免费试用积分」。SocialBatchAPI 现在有更多登录和注册方式都送，所以改成只说「符合条件的新账号可获免费试用积分」，具体数额仍以询价结果为准。

## 0.18.1

### What changed

- **A paid search with no results now costs one page.** SocialBatchAPI charges the price of one page when a keyword search for posts or accounts finds nothing. X and Kuaishou stay free, and so do failed searches and searches it cannot confirm. Quotes carry the rule in `empty_search_note`, so you see it before you approve.
- A charged search with no results is reported as confirmed empty instead of failed. Agents no longer have a reason to run it, and pay for it, a second time.

### 中文说明

SocialBatchAPI 改了规则：按关键词搜作品或搜账号，没有结果也按一页收费，X 和快手除外。搜索失败、没法确认有没有结果，都不收费。询价结果里会写明这条规则。扣了一页的空结果现在显示「已确认空结果」，不再显示成失败，AI 助手不会因此再搜一次、再付一次。

## 0.18.0

### What changed

- **One entry, four parts.** Choose a research task, a source and a tool independently. Six task briefs cover competitors, products, industries, user needs, content and brand mentions. Research methods stay empty until there is one worth reusing.
- **Save originals.** `save` turns public links into Markdown with images, and video on request. WeChat articles keep headings, tables and code. X Articles keep links and embedded posts. Results you already fetched can be written with `--from-results`. Nothing is overwritten, and every link reports saved, partial, failed or unsupported.
- **Find projects and podcasts.** `find github` searches public repositories. `find xiaoyuzhou` finds podcast pages after you agree to share the keywords.
- **Optional companions.** Bookmark exports work as input for `save` and `posts`. A separately installed yichen-asr can transcribe videos without captions. Both stay outside this package.
- **Grok on request.** X discovery through Grok Consult is off by default and runs only when you ask for it in that search. Research imports candidate links and reads the originals.
- `review-evidence` checks a structured evidence table offline for gaps, dates and conflicts.
- **Fuller public reads.** Zhihu articles and TikTok photo posts return their pictures. Newer Xiaohongshu pages return their caption track. A Weibo or Douyin link that opens a post over an account page is read as that post.
- Account search prices are read from the live rate card. The guides no longer repeat block sizes that the service may change.
- Existing collection, quote, budget and recovery commands keep their behavior.

### 中文说明

研究入口分成四块：研究什么、怎么研究、拿什么研究、用什么处理。六类研究任务可以单选或组合，研究方法暂时留空。新增 `save`，把公众号、X 长文和其他公开链接存成 Markdown、图片和视频，已经取到的结果也能直接落盘。新增 `find`，搜 GitHub 仓库和小宇宙。收藏导出和本机转写做成可选配件，不装也能用。Grok 搜 X 默认关闭，本次点名才用。原有取数、询价、预算和订单恢复命令不变。

## 0.17.0

### What changed

- **Paid planning speaks the product names.** `plan --goal search_posts` (and `account_posts`, `post`) now plans the matching product instead of reporting it unsupported. Unknown goals fail locally before anything is shared. When the service declines a product, such as LinkedIn account search, you see its reason and the platforms that do support it.
- **Page billing is visible.** A request shorter than a page still costs a whole page. Plans and quotes now say so. Where the service delivers the whole paid page, results report `delivers_up_to`; otherwise they show `same_price_up_to`, the size you can request at no extra cost.
- **Proxy environments work.** The free tier honors `HTTPS_PROXY`, `HTTP_PROXY` and `NO_PROXY` with `http://` proxy URLs. Host allowlists and per-hop checks still run first; with a proxy, the proxy resolves names (see [SECURITY.md](SECURITY.md)). Set `YICHEN_RESEARCH_PROXY=off` to connect directly. Network failures now name the host and the proxy state instead of looking like an index outage.
- `analyze-comments` reads the CLI's own `comments` JSON from the free and paid tiers.
- yt-dlp is found in the active Python or virtual environment, or through `YICHEN_RESEARCH_YTDLP`. A missing yt-dlp and a YouTube bot check are reported separately.
- `doctor` lists the capabilities it probed and skipped, and why a cell is red. `--probe search` checks keyword search on all 16 platforms.
- LinkedIn's default results are labeled as job postings. Account and post links used with the wrong command are rejected before any request. Over-limit trending requests retry at 20 and report `limit_capped`. Login-wall errors say what is missing and where to get it.
- Comments sorted `popular` follow each platform's own order, not like counts. Includes the Bilibili comment ID and paid image gallery fixes merged after 0.16.0.

### 中文说明

付费规划直接认九类能力名，`--goal search_posts` 不再被当成不支持；写错的目标在本地报错、不发请求；服务端拒绝时给出原因和可用平台。不足一页也按整页收费，询价会写明；服务端交付整页时显示 `delivers_up_to`。免费层遵守代理环境变量（只接受 `http://` 代理地址，安全取舍见 SECURITY.md），`YICHEN_RESEARCH_PROXY=off` 让 CLI 自身请求直连。`analyze-comments` 能直接分析自家 `comments` 输出。yt-dlp 识别虚拟环境。doctor 写明抽测范围。LinkedIn 默认结果标为职位，链接类型用错会提前提示，热榜超量自动按 20 条重取，登录墙报错写明缺什么。AnySearch 等外部来源仍须手动开启。官网价格保持不变。
