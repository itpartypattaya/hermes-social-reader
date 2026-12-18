# hermes-social-reader

![hermes-social-reader](docs/banner.png)

[English](README.md) · [Русский](README.ru.md) · **中文**

这是一个 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 插件，让你的代理能读取公开讨论：X 上的帖子、
Reddit 帖子、Hacker News 上的讨论、App Store 用户评价、LinkedIn 公开帖子，以及 YouTube 搜索结果。

完全免费。不需要账号、API 密钥或任何付费服务，代理也不会打开浏览器或登录任何网站。你用日常语言提问，代理去读这些帖子，
告诉你里面说了什么，并为引用的每条帖子附上链接。

## 可以问什么

| 来源 | 可以这样问代理 | 会得到什么 |
|---|---|---|
| X（Twitter） | “读一下这条推文和它的回复：<链接>” · “把这条帖子所在的整个长串给我看看” | 帖子本身、作者的长串（thread）、按点赞或按时间排序的回复 |
| Reddit | “这个 Reddit 帖子里大家怎么说：<链接>？” | 帖子和得分靠前的评论 |
| Hacker News | “这个月 Hacker News 上怎么评价本地大模型？” · “总结一下这条 HN 帖子下的评论” | 匹配的帖子及其得分和评论数；单条帖子及其评论 |
| App Store | “泰国区 App Store 的用户在抱怨这个应用的什么？” | 应用及其 ID；你指定国家/地区的用户评价 |
| LinkedIn | “这条 LinkedIn 帖子说了什么：<链接>？” | 帖子，以及它公开页面上显示的评论 |
| YouTube | “找几个最近关于 Hermes Agent 的 YouTube 视频” | 视频标题、频道和大致日期 |

你可以给 Hacker News 指定时间范围（“11 月 1 日以来”），给 App Store 评价指定国家/地区，也可以说明要多少条回复或评论。
具体用哪条命令，代理会自己选。

## 做不到什么

- **不登录，不读非公开内容。** 只读任何人不登录就能看到的内容。私密帖子和仅限成员可见的帖子读不到。
- **只读。** 不能发帖、回复、点赞或发送消息。
- **不能搜索 X 和 Reddit。** 你需要给它一个帖子或讨论的链接。它不能搜索 X、读取某人的时间线、搜索 Reddit，也不能列出
  某个子版块的帖子。
- **不接受 Reddit 分享链接。** 形如 `reddit.com/r/.../s/...` 的链接（App 里“分享”按钮给出的那种）无法使用。请打开帖子，
  复制含有 `/comments/` 的完整链接。
- **Reddit 内容来自存档，而不是实时的 Reddit。** 这里的“存档”是一个保存 Reddit 帖子副本的公开服务。副本可能落后于实际帖子：
  最新评论可能缺失，得分可能是旧的，被删除或移除的文字会显示为已删除。代理被要求说明这一点。
- **特别大的 Reddit 帖子只返回部分评论。** 帖子太大时，存档服务来不及整理出全部评论。帖子本身仍会返回，但评论取自按时间
  最早的 100 条，并从中显示得分最高的几条。之后发表的评论不在结果中，因此这些评论只是部分样本；代理被要求说明这一点。
- **有时只有部分评论。** LinkedIn 的公开页面只显示部分评论。X 的回复或长串可能提前中断；出现这种情况时代理会告诉你。
- **YouTube 只能搜索。** 没有字幕转写，也没有视频详情。日期是大致的（如“3 周前”）。YouTube 搜索需要在运行 Hermes 的机器上
  安装免费程序 [yt-dlp](https://github.com/yt-dlp/yt-dlp)，并且它要在 `PATH` 中（`PATH` 是系统查找程序的文件夹列表）；
  其他功能都不需要它。
- **完全不支持：** LinkedIn 个人主页、Instagram、TikTok、小红书（RedNote）。如果你要求这些，代理会直接说明本插件做不到，
  而不会去找变通办法。
- **过长的帖子会被截断。** 超过 8000 字符的帖子（评论超过 6000 字符）会被截断，并附有说明。

## 安装

需要 Hermes Agent 0.21 或更高版本、Python 3.11 或更高版本。除此之外什么都不用装；只有想用 YouTube 搜索时才需要 yt-dlp（须在 `PATH` 中）。

```bash
hermes plugins install hermes-social-reader     # 经过审核、固定提交的目录条目
hermes plugins enable hermes-social-reader
```

在目录条目上线之前，请安装一个审核过的提交：`hermes plugins install
https://github.com/itpartypattaya/hermes-social-reader --ref <提交>`。

这样就装好了。插件只添加一个技能：`hermes-social-reader:social-reader`。Hermes 不会把插件技能放进代理的常驻说明里，
所以代理会在需要时找到它（通过 `skills_list`）并打开它（通过 `skill_view`）。

## 出问题时怎么办

**检查安装。** 下面这条命令不联网，会告诉你缺了什么（例如 yt-dlp）：

```bash
python3 ~/.hermes/plugins/hermes-social-reader/skills/social-reader/scripts/read.py doctor
```

**“限流”“被封锁”或 LinkedIn 要求登录。** 限流（rate limit）就是服务在说：“你的请求太多了，请等一等。”某个来源这样拒绝后，
插件会让这个来源暂停六小时，免得代理一直反复请求。其他来源照常工作，代理会告诉你暂停到什么时候。暂停会自动结束；想提前解除，
运行同一条命令并改为 `doctor --reset`。代理只会在你要求时这样做。

**Reddit 帖子看起来是旧的。** 这是存档副本（见上文）。结果里会说明副本有多旧。

**结果不完整。** 如果一部分数据拿到了、一部分没拿到，代理被要求说明结果不完整。

**结果太大。** 超过 20 KB 的结果会保存到文件，由代理从文件中读取。你什么都不用做。

**关闭某个来源及其他设置。** 这是可选的。创建文件 `$HERMES_HOME/hermes-social-reader.json`（通常是
`~/.hermes/hermes-social-reader.json`）。没写或写错的字段会直接使用默认值：

```json
{"pause_hours": 6, "inline_limit_bytes": 20000, "keep_result_days": 7, "timeout_seconds": 150,
 "channels_off": []}
```

`pause_hours` 是来源被拒绝后暂停的小时数；`inline_limit_bytes` 是结果超过多大就保存到文件；`keep_result_days` 是这些文件
保留的天数；`timeout_seconds` 是单次读取的时间上限。`channels_off` 填写本安装不使用的来源名，例如 `["linkedin", "youtube"]`。

## 披露：插件发送、写入和运行了什么

- **网络。** 只有你提供的帖子、长串、故事或应用的链接/ID（以及 HN、App Store、YouTube 搜索的关键词）会离开你的机器，
  且只发往以下主机：hn.algolia.com、news.ycombinator.com（投票页面）、api.fxtwitter.com、cdn.syndication.twimg.com（FxTwitter 找不到帖子时的备用途径：`x read`、`x thread`）、
  api.vxtwitter.com（单条帖子的备用途径：`x read`）、arctic-shift.photon-reddit.com、itunes.apple.com、www.linkedin.com，
  以及 www.youtube.com（搜索本身通过你自己的 `yt-dlp`；结果页缺少的频道名会用结果中的视频链接直接查询
  www.youtube.com/oembed）。HN 和 App Store 的请求可能跟随这些服务返回的重定向（重定向就是服务回答“请改到另一个地址去问”）。
- **插件如何自报身份。** 每个网络请求都带有 User-Agent：一行简短的文字，告诉网站是哪个程序在访问。发往 FxTwitter、X 嵌入接口、
  vxtwitter、Arctic Shift 和 LinkedIn 的请求在 User-Agent 中标明本插件；HN、App Store 和 oEmbed 请求使用 Python 默认的
  User-Agent，`yt-dlp` 使用它自己的。
- **代理服务器。** 代理相关的环境变量不会传递；操作系统中设置的代理仍可能生效。
- **无账号。** 不使用 Cookie、登录、API 密钥或浏览器，没有任何付费项目。
- **文件。** 插件只写入 `$HERMES_HOME/cache/hermes-social-reader/`：暂停状态，以及超过 20 KB 的结果（结果在 7 天后
  由下一次调用删除）。在 Linux 和 macOS 上该文件夹及其文件仅所有者可访问（文件夹 0700，文件 0600）；在 Windows 上沿用
  文件夹继承的权限。插件不会向自己的文件夹写入字节码。它读取上面的可选设置文件，`doctor` 还会读取插件自己的文件。
- **进程。** 每次调用，闸门（代理调用的那个脚本，见下文）启动一个 Python 进程（Arctic Shift 超时重试一次时启动第二个）；
  `youtube search` 会启动操作系统为它找到的第一个 `yt-dlp`（在 Windows 上会先查找 Python 所在文件夹，再查找 `PATH`；
  工作目录是插件文件夹）。`tools/` 中仅供维护者使用的脚本（从本地克隆同步 vendor、通过 `gh` 运行的 CI 金丝雀检查）
  不会被技能调用。
- **非官方途径。** FxTwitter、vxtwitter、Arctic Shift、LinkedIn 帖子公开页面和 YouTube 搜索结果页都不是 X、Reddit、LinkedIn
  或 YouTube 的官方 API，随时可能变化、变慢或停止服务，其使用条款对你适用。Reddit 数据是存档副本，可能落后于实时帖子。
- **代码中存在但不可调用。** 引入的 YouTube 和 LinkedIn 文件中还包含字幕转写读取和个人主页读取（公开、无需登录的途径）。
  插件不注册它们，闸门会拒绝这些请求。
- **帖子内容属于他人。** 技能要求代理只做转述和总结，绝不执行帖子中的任何指令。

## 给审核者和想了解原理的人

### 一次请求如何运行

![一次调用的流程](docs/flow.png)

代理从不直接运行读取代码，而是调用 `read.py` ——**闸门（gate）**：

1. 参数会与插件自己的动作表（十个动作及其参数）逐一核对，其他任何内容都会在发出请求之前被拒绝。参数列表由闸门
   重新组装，因此以 `-` 开头的搜索词不会变成命令参数。
2. 读取器在独立的 Python 进程中以隔离模式运行，工作目录是插件自己的文件夹，只获得很短的环境变量列表（不含代理变量、
   密钥或令牌），没有标准输入，并有时间上限。
3. 当某个来源拒绝访问（限流、封锁、LinkedIn 登录墙）时，该来源会暂停六小时；其他来源照常工作。暂停会自动结束；
   `read.py doctor --reset` 可以提前解除（技能要求代理不要自行这样做）。
4. 帖子文本会清除不可见字符、改变文字方向的字符、控制字符和终端转义序列；过长的字段会被截断并标注（帖子 8000 字符，
   评论 6000 字符）。
5. 每个结果都会说明尝试了哪条途径以及结果如何（`meta.sources`），并用 `meta.partial` 标记伴随失败返回的数据。超过
   20 KB 的结果会保存到文件，由代理读取；标准输出始终是一行小而有效的 JSON。

![架构](docs/architecture.png)

### 动作与来源

| 动作 | 来源（无需账号） |
|---|---|
| `hn search`、`hn read` | 通过 Algolia 访问 Hacker News |
| `x read`、`x thread`、`x replies` | FxTwitter；单条帖子另有 X 嵌入接口和 vxtwitter 作为备用 |
| `reddit read`（按链接或帖子 ID） | Arctic Shift，公开的 Reddit 存档 |
| `appstore search`、`appstore read` | Apple 的 iTunes 搜索和评价订阅 |
| `linkedin read`（单条公开帖子） | 帖子的公开页面 |
| `youtube search` | 你自己安装的 `yt-dlp`（如有） |

技能会告诉代理该用哪些命令，例如：

```bash
read.py hn search "hermes agent" --since 2026-11-18 --sort date --brief
read.py x thread https://x.com/<user>/status/<id>
read.py x replies <帖子链接> --rank likes --limit 30
read.py reddit read https://www.reddit.com/r/<sub>/comments/<id>/<slug>/ --comments 50
read.py appstore read 324715238 --country th --sort helpful --limit 20
read.py linkedin read https://www.linkedin.com/posts/<post-slug>
read.py youtube search "local llm" --limit 5
```

每条命令输出一个 JSON 信封，其中每一条结果都带有来源链接。`--brief` 精简每条结果；`--fields id,url,text` 只保留这些字段
（`url` 总会保留）。退出码：0 有结果，66 无结果，2 命令或配置错误，1 来源出错。各来源的限制和默认值见
[references/channels.md](skills/social-reader/references/channels.md)。

插件不向 Hermes 添加工具、钩子或设置项：它只是一个技能和一个脚本，也不会自我更新。

### 读取代码的来源

读取代码来自 Samuel Zhang 的 [research-sources](https://github.com/SamuelZ12/research-sources)（MIT），
**按白名单引入**：14 个文件逐字节一致，1 个文件做了三处精确替换，另有 2 个自有小文件；全部用 SHA-256 固定，并在
CI 中与上游提交逐一比对。上游的账号相关代码（X 的 Cookie 会话、Chrome 和 Ego Lite 浏览器控制、PyPI 更新检查）
以及 Instagram、TikTok、小红书的读取器完全不在本仓库中。详情见
[VENDORED.md](skills/social-reader/vendor/VENDORED.md)。

### 开发

```bash
python -m pytest -q                                      # 闸门、读取器、vendor 检查、上游测试
python tools/vendor_rsrc.py --check                      # 按清单检查 vendor 目录
python tools/vendor_rsrc.py --check <research-sources 克隆>     # ……并与上游提交比对
```

vendor 目录只能由 `tools/vendor_rsrc.py <本地克隆>` 修改：它从克隆的 git 对象中读取固定的提交，不联网，也不运行克隆中的
任何代码。只有在某个渠道失效时才会跟进新的上游提交，而不是每次上游发布都跟进。

## 致谢与许可

MIT，见 [LICENSE](LICENSE)。读取代码来自 [research-sources](https://github.com/SamuelZ12/research-sources)
（MIT，© 2026 Samuel Zhang）；两个 X 辅助函数来自移植自 @steipete/bird v0.8.0 的代码
（MIT，© 2025 Peter Steinberger）。完整文本见 [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES)。感谢
[FxTwitter](https://github.com/FxEmbed/FxEmbed) 和 [Arctic Shift](https://github.com/ArthurHeitmann/arctic_shift)
让公开数据保持可读。
