# hermes-social-reader

![hermes-social-reader](docs/banner.png)

[English](README.md) · [Русский](README.ru.md) · **中文**

这是一个 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 插件，让你的 Agent（智能体）能读取公开讨论：X 上的帖子、
Reddit 帖子和子版块、Hacker News 上的讨论、Habr（俄语技术社区）文章及其评论、Bluesky 帖子、Telegram 公开频道、其帖子下的评论和 Telegram 公开群组、App Store 用户评价、LinkedIn 公开帖子，以及
YouTube 搜索结果，以及 YouTube 视频下的评论。如果你有自己的免费密钥，它还能读取 TikTok、搜索 Reddit，并取得 YouTube 和 TikTok 视频里说的话。

读取前一组来源不需要另行注册账号、申请 API 密钥或购买数据服务，Agent 也不会打开浏览器或登录任何网站；后一组需要一个[免费的 Monid 密钥](#可选的-monid-密钥)。你用日常语言提问，
Agent 去读这些帖子，加以概括或引用，并为引用的每条帖子附上链接。

## 可以问什么

> **没有 Monid 密钥时，Reddit 目前无法读取（2027 年 1 月 1 日）。** 插件读取 Reddit 所用的公开存档 Arctic Shift 已停止响应，
> [其作者](https://github.com/ArthurHeitmann/arctic_shift/issues/99)尚未说明何时恢复。
> 有了[免费的 Monid 密钥](#可选的-monid-密钥)，Reddit 会通过 Monid 读取。其他来源不受影响。

| 来源 | 可以这样问 Agent | 会得到什么 |
|---|---|---|
| X（Twitter） | “读一下这条推文和它的回复：[链接]” · “把作者本人发的这串推文按顺序读一下：[链接]” | 单条或多条帖子（含 X 长文和投票）、作者本人的推文串（thread）、按点赞或按时间排序的回复 |
| Reddit | “这个 Reddit 帖子里大家怎么说：[链接]？” · “读一下这条评论和它下面的回复：[链接]” | 帖子和得分最高的评论；如果给的是评论链接，则返回这条评论及其回复 |
| Reddit 子版块 | “r/Pattaya 最近在聊什么？” | 子版块的最新帖子 |
| Bluesky | “读一下这条 Bluesky 帖子和回复：[链接]” · “[用户名] 最近在 Bluesky 发了什么？” | 帖子及其回复；作者的最新帖子，转发会标注 |
| Telegram | “[频道] 这周发了什么？” · “在 [频道] 里找关于签证的帖子” · “读一下这条帖子：[t.me 链接]” · “大家在评论里说了什么？” · “[群组] 里大家最近在聊什么？” | 公开频道的最新帖子、含有你给的词的帖子、单条帖子，或帖子及其评论；公开群组的最新消息 |
| Habr | “总结这篇 Habr 文章以及评论里在争论什么：[链接]” · “Habr 上 Python 专栏最近有什么新文章？” | 文章正文及最受关注的评论串；整个 Habr、某个专栏（hub）、公司博客或作者的最新文章 |
| Hacker News | “这个月 Hacker News 上大家怎么评价在自己电脑上运行 AI 模型？” · “总结一下这条 Hacker News 帖子下的讨论：[链接]” | 匹配的帖子及其得分和评论数；单条帖子及其评论 |
| App Store | “看看泰国区 App Store 里用户给【应用名称或链接】的最新评价，大家最常抱怨什么？” | 你指定国家/地区的用户评价（最新或最有帮助）；按名称查找应用 |
| LinkedIn | “这条 LinkedIn 帖子说了什么：[链接]？” | 帖子，以及它公开页面上显示的评论 |
| YouTube | “找几个最近关于 Hermes Agent 的 YouTube 视频” · “这个视频的评论区都在说什么：[链接]？” | 视频列表，含标题、频道和大致日期；单个视频的评论及其回复 |
| Reddit 搜索（Monid 密钥） | “这个月 Reddit 上大家怎么说 visa run？” | 整个 Reddit 中含有你给的词的帖子，时间范围可为一天、一周、一个月、一年或全部 |
| TikTok（Monid 密钥） | “找点赞最多的关于芭提雅的 TikTok” · “@[用户名] 最近在 TikTok 发了什么？” · “这条 TikTok 下面大家怎么说：[链接]？” | 视频及其文案和数据；账号的最新视频；单个视频及最多 20 条评论 |
| 字幕文本（Monid 密钥） | “这个 YouTube 视频讲了什么：[链接]？” · “这条 TikTok 里说了什么：[链接]？” | 视频里说的话的文本 |

你还可以说明要多少条结果、评价、回复或评论（LinkedIn 只返回公开页面上能看到的评论），给 Hacker News 指定时间范围
（“11 月 1 日以来”），给 App Store 指定国家/地区。不指定国家/地区时，使用 App Store 链接中的地区，没有链接则用美国区。
具体用哪条命令，Agent 会自己选。

## 做不到什么

- **不登录，不读非公开内容。** 只读任何人不登录就能看到的内容。私密帖子和仅限成员可见的帖子读不到。
- **只读。** 不能发帖、回复、点赞或发送消息。
- **不能搜索 X 和 Bluesky；搜索 Reddit 需要 Monid 密钥。** 在 X 上你需要给它帖子或推文串的链接；它不能搜索 X，也不能读取某人主页上的全部帖子。
  在 Reddit 上它可以按链接读取帖子，或读取某个子版块（Reddit 社区）的最新帖子。在 Bluesky 上它可以读取帖子或
  作者的最新帖子，但不能搜索。
- **不接受 Reddit 分享链接。** 形如 `reddit.com/r/.../s/...` 的链接（Reddit App 里“分享”按钮给出的那种）无法使用。
  请在浏览器中打开该链接，从地址栏复制含有 `/comments/` 的完整地址。
- **没有 Monid 密钥时，Reddit 内容来自存档，而不是实时的 Reddit。** 这里的“存档”是一个保存 Reddit 帖子副本的公开服务。副本可能落后于实际帖子：
  最新评论可能缺失，得分可能是旧的，被删除或移除的评论会标为已删除。结果会注明这份副本距今有多久。子版块的帖子列表大约落后
  Reddit 一天，存档标为已删除的帖子不会列出，因此在热门子版块里返回的帖子可能少于你要求的数量；结果会说明跳过了多少。
- **Bluesky 和 Telegram 以未登录访客的身份读取。** 一些 Bluesky 用户要求不向未登录的人展示自己的内容；插件会遵守，因此部分回复
  （在热门讨论里可能很多）不会出现，结果会说明有多少。Telegram：支持所有者开启了网页预览的公开频道，以及公开群组（见下文）；
  私密频道、私密群组和邀请链接都无法使用。每次请求最多读取频道最近约 100 条帖子。
- **Telegram 借助第三方服务，默认开启。** 公开群组，以及 Telegram 网页预览不显示的帖子正文，来自 tg.i-c-a.su：一个由个人维护的免费服务
  （[TelegramRSS](https://github.com/xtrime-ru/TelegramRSS)，MIT），它用自己的账号读取公开的 Telegram。插件只在 t.me 之后才向它请求，
  每个问题一次请求，不在后台轮询，也不取媒体。它的副本可能落后于 Telegram 或与之不同，结果会说明哪些正文来自它。服务拒绝时，插件会暂时
  不再访问它（至少 10 分钟；被封禁后超过一天），只用 t.me 继续工作。关于每条消息的作者，插件只附加名字和用户名（消息本身可能提到其他人）；发送者禁止转存的消息，
  以及禁止转存的群组，不会被读取。不支持在群组内搜索。以 “bot” 结尾的名字不会发给该服务（它会把这类名字当作机器人并封禁请求方），因此这类群组无法读取。两部分都可以在下面的设置中关闭（`telegram_service`、`telegram_groups`）。
- **Telegram 评论最多读取最新 100 条。** 每次读取频道的一条帖子，前提是其评论在网页上公开。结果会说明评论总数。更早的评论可以通过它自己的
  链接打开，并附带前后的评论。关于评论者，Agent 只得到 Telegram 显示的名字和用户名。
- **Habr：文章、评论和订阅源，没有搜索。** Agent 从文章的公开页面读取单篇文章及你要的评论串（默认 20 个，按评分或最新排序，
  每个下面最多三条回复），并从 Habr 的 RSS 订阅源读取整个 Habr、某个专栏、公司博客或作者的最新文章。关于人只读取昵称。
  不读取 Habr 的搜索、问答（Q&A）和招聘（Career）。Habr 要求机器人在两次请求之间等待 10 秒：文章迁到公司博客地址时，插件
  会等这么久再发第二个请求（各次单独读取之间不会自动等待：请一次只读一篇文章）。超过 60 000 字符的文章会被截断。Habr 的文本仅供个人非商业阅读，需保留作者名和链接。
- **部分 Telegram 帖子来自服务，或只能读到开头。** Telegram 只在应用内打开的帖子（“rich messages”）不会出现在网页预览中。它们的正文来自
  tg.i-c-a.su（见上文）并会注明；一次请求最多覆盖 100 个帖子编号，服务有时只有帖子的一部分，这时会标为不完整。服务关闭、暂停或没有该帖子时，
  按链接读取一条帖子会得到链接预览中的正文开头（约 1000 个字符），不含链接地址和格式；在频道最新帖子和搜索中，结果会列出未能读取的帖子。
  只要有正文缺失或不完整，结果就会标为不完整。
- **特别大的 Reddit 帖子只返回部分评论。** 如果存档服务未能及时载入整个讨论，帖子本身仍会返回，但评论只从最早发布的
  100 条中选取，并按得分从高到低返回（默认最多 50 条）。之后发表的评论不在结果中，因此结果会标为不完整，Agent 也会说明
  这些评论只是部分样本。
- **有时只有部分评论。** LinkedIn 的公开页面只显示部分评论。X 的回复或推文串可能提前中断；出现这种情况时 Agent 会告诉你。
- **YouTube：搜索和评论；字幕文本需要 Monid 密钥。** 搜索得到视频列表；对单个视频，Agent 最多读取 100 条评论（含回复），以及视频简介的开头。关于每位评论者只取 YouTube 显示的 @用户名，不取频道 ID、链接或头像。
  日期是大致的（如“3 周前”），点赞数由 YouTube 取整（如“1.2K”），YouTube 也不提供评论总数。从服务器或数据中心访问时，YouTube
  可能要求先登录才显示评论：Agent 会如实告知，并在一段时间内不再尝试，搜索则照常可用。从家庭网络访问没有问题。两者都需要在运行
  Hermes 的机器上安装免费程序 [yt-dlp](https://github.com/yt-dlp/yt-dlp)（读取评论需 2025.11.12 或更高版本），并且它要在
  `PATH` 中（`PATH` 是系统查找程序的文件夹列表）；其他功能都不需要它。
- **完全不支持：** LinkedIn 个人主页、Instagram、小红书（RedNote）、Telegram 群组内搜索、Habr 搜索。如果你要求这些，Agent 会直接说明本插件做不到，
  而不会去找变通办法。
- **过长的文本会被截断。** 超过 8000 字符的帖子或 X 长文（Habr 文章超过 60 000 字符，字幕文本超过 100 000 字符，评论超过 6000 字符）会被截断，并附有说明；特别长的文章无法完整读取。

## 安装

需要 Hermes Agent 1.0.0 或更高版本、Python 3.11 或更高版本。除此之外什么都不用装；只有想用 YouTube 搜索和评论时才需要 yt-dlp（须在 `PATH` 中，2025.11.12 或更高版本）。

当 Hermes 插件目录收录本插件后，请在运行 Hermes 的机器上执行以下两条命令：

```bash
hermes plugins install hermes-social-reader     # 插件目录中经过审核、固定提交的条目
hermes plugins enable hermes-social-reader
```

在插件目录收录之前，请安装一个审核过的提交：`hermes plugins install
https://github.com/itpartypattaya/hermes-social-reader --ref <提交>`。`<提交>` 处填写你信任的提交 ID（哈希）或发布标签，
可在仓库页面上找到。

这样就装好了，不需要任何额外配置。可以试着问 Agent：“帮我在 Hacker News 上找三篇讨论社群活动的帖子，并附上链接。”

## 可选的 Monid 密钥

[Monid](https://monid.ai) 是一个第三方服务（美国），为程序读取社交网站，并提供一部分免费工具。没有它，插件照常工作。有了你自己的免费密钥，
就可以使用 TikTok、Reddit 搜索和字幕文本；当 Reddit 存档出错或没有内容时，`reddit read` 和 `reddit list` 会改用 Monid。

1. 在 monid.ai 注册账号。不要绑定银行卡，也不要充值：插件永远不需要花钱。
2. 创建一个只有 `runs:create` 权限的 API 密钥。
3. 把它写入 Hermes 的 `.env` 文件（`~/.hermes/.env`，Windows 上为 `%LOCALAPPDATA%\hermes\.env`），格式为 `MONID_API_KEY=...`，
   然后重启 Hermes。不要在聊天中把密钥发给 Agent。

使用之前请了解：

- **设置密钥后，你的 Reddit 链接和名称可能会发送给 Monid**，你向 TikTok、Reddit 搜索和字幕文本提出的请求也一样。只要你的账号还在，Monid
  就会保留这些请求。要停止发送，请删除密钥或设置 `"monid": false`。
- **费用。** 插件只请求十个免费工具，并在每个请求中把价格上限设为 0。万一某个请求仍然产生费用，插件会丢弃其结果、停止请求 Monid 并告诉你。最可靠的
  保护是从不充值的余额。
- **Agent 在终端中运行的命令都能看到这个密钥。** Hermes 就是这样把密钥交给技能的。只有一项权限的密钥加上没有余额的账号，几乎没有什么可损失的。
- **限额由 Monid 规定：** 社交网站每小时 50 次、每天 200 次请求，由你账号上的所有程序共用。一个 Reddit 帖子最多用 5 次请求，因此每小时至少能读
  10 个帖子。限额用完时，Agent 会说明何时可以再试。
- **通过 Monid 读到的 Reddit 与原文不完全相同。** 帖子正文可能是机器翻译成的英文，有时被截断却没有标记；长文本在 1000 个字符处截断；返回的评论常常少于
  实际数量。结果会说明这些情况。
- **它可能随时停止。** Monid 可以随时更改免费工具，并且通过非官方途径读取网站。其条款禁止把你的密钥交给他人。

## 出问题时怎么办

**“需要用户自己的免费 Monid 密钥”。** 你要求的内容只能通过 Monid 读取。如果密钥已在 `.env` 中，请重启 Hermes 并开始新的对话。插件是否看到密钥，可用
下面的 `doctor` 查看。

**检查安装。** 可以让 Agent 检查 social-reader 是否安装正常，也可以自己在终端运行下面的检查（如果你的系统里命令叫
`python` 而不是 `python3`，就用 `python`）。它不联网，会告诉你缺了什么（例如 yt-dlp）以及哪些来源正在暂停：

```bash
python3 ~/.hermes/plugins/hermes-social-reader/skills/social-reader/scripts/read.py doctor
```

**“限流”“被封锁”或 LinkedIn 要求登录。** 限流（rate limit）就是服务在说：“你的请求太多了，请等一等。”某个来源这样拒绝请求后，
插件会让这个来源暂停（默认六小时），免得 Agent 一直反复请求。其他来源照常工作，Agent 会告诉你暂停到什么时候。在 X 上，
FxTwitter 限流会暂停所有 X 功能，即使这一次帖子已通过备用途径读到；FxTwitter 的其他错误不会触发暂停。如果 YouTube 要求服务器
先登录才显示评论，只暂停 `youtube comments`，YouTube 搜索照常可用。暂停会自动结束；
想提前解除，可以让 Agent 重置暂停（它不会自行这样做），或把上面的命令改为 `doctor --reset`。重置只清除插件自己的暂停状态，
服务方仍可能继续拒绝。

**Reddit 帖子看起来是旧的。** 这是存档副本（见上文）。结果会注明这份副本距今有多久。

**结果不完整。** 如果一部分帖子或评论拿到了、一部分没拿到，结果会标为不完整，Agent 也会说明。来源提前截断的信息流、推文串或列表，以及不完整的正文，也同样处理。可以稍后重试，或单独请求
缺失的那条链接。

**关闭某个来源及其他设置。** 这是可选的。创建文件 `~/.hermes/hermes-social-reader.json`（Windows 上为
`%LOCALAPPDATA%\hermes\hermes-social-reader.json`；如果 Hermes 的文件放在别的文件夹，
则为 `$HERMES_HOME/hermes-social-reader.json`）。没写的字段使用默认值，写错的数字也使用默认值（结果中会说明）。
如果文件无法读取，或四个用于关闭来源的设置之一写错，插件不会访问任何来源，并说明需要改正什么：

```json
{"pause_hours": 6, "inline_limit_bytes": 20000, "keep_result_days": 7, "timeout_seconds": 150,
 "channels_off": [], "telegram_service": true, "telegram_groups": true, "monid": true}
```

- `pause_hours`：来源拒绝请求后暂停访问的小时数。超过 720（30 天）的值会被忽略。
- `inline_limit_bytes`：读取结果超过这个字节数时保存到文件，由 Agent 从文件中读取（文本格式；旁边还会保存同一结果的 JSON）。
- `keep_result_days`：这些文件保留的天数。
- `timeout_seconds`：单次读取的时间上限，包括对 Reddit 存档的重试。应小于 Hermes 给终端命令的时间（默认 180 秒），否则
  Hermes 会先停止插件，结果就会丢失。
- `channels_off`：要停用的来源。可选值：`"hn"`、`"x"`、`"reddit"`、`"appstore"`、`"linkedin"`、`"youtube"`、
  `"bluesky"`、`"telegram"`、`"habr"`、`"tiktok"`；例如 `["linkedin", "youtube"]`。
- `telegram_service`：设为 `false` 时，不再向 tg.i-c-a.su 请求 Telegram 网页预览不显示的帖子正文。
- `telegram_groups`：设为 `false` 时，不再读取 Telegram 公开群组的最新消息（只能通过 tg.i-c-a.su 读取）。按链接读取群组的
  单条消息仍然可用，来自 t.me 上的公开页面。
- `monid`：设为 `false` 时，即使有密钥也不再请求 Monid。以上三项只接受不带引号的 `true` 和 `false`；其他任何值都会报错。

## 披露：插件发送、写入和运行了什么

- **网络。** 离开你机器的内容包括：你提供的公开链接或 ID（帖子、推文串、HN 帖子或应用的）、子版块名称、Bluesky 用户名或
  DID、Telegram 频道或群组名、帖子、消息和评论编号，搜索词（用于 HN、App Store、YouTube 和 Telegram 搜索），你要读取评论的 YouTube 视频 ID，Habr 文章编号和语言，或 Habr 专栏、公司博客、作者的别名和订阅源语言，以及请求的选项，例如 App Store
  国家/地区、日期范围或帖子数量；为补全 YouTube 频道名称，还会发送搜索结果中的视频链接。设置 Monid 密钥后，还有你的 Reddit 和 TikTok 搜索词、
  TikTok 账号名或视频链接、你要字幕文本的 YouTube 视频 ID 和语言，以及密钥本身——只发给 Monid。
  这些内容只发往以下主机：hn.algolia.com、news.ycombinator.com（投票页面）、api.fxtwitter.com、cdn.syndication.twimg.com
  （X 的公开嵌入接口；FxTwitter 找不到帖子时的备用途径：`x read`、`x thread`、`x replies`）、api.vxtwitter.com
  （单条帖子的备用途径：`x read`）、arctic-shift.photon-reddit.com、public.api.bsky.app（Bluesky 公开 API，无需登录）、
  t.me（Telegram 频道的公开网页预览、帖子的公开页面及其评论小组件，以及没有预览的名字的公开页面，用来区分群组与其他名字）、tg.i-c-a.su（TelegramRSS，第三方服务：频道或群组名和帖子编号，只用于网页预览不显示的帖子和公开群组；可用 `telegram_service` 和 `telegram_groups` 关闭）、habr.com（文章公开页面和 RSS 订阅源）、api.monid.ai（仅在有你的密钥时：Reddit、TikTok 和字幕文本）、itunes.apple.com、www.linkedin.com，以及 www.youtube.com
  （搜索和评论通过你自己的 `yt-dlp`：读取评论时它打开视频页面，并向 www.youtube.com 上 YouTube 自己的网页 API 请求视频信息和评论页，
  不下载视频流；结果页缺少的频道名会用结果中的视频链接直接查询 www.youtube.com/oembed）。HN、App Store 和
  YouTube oEmbed 的请求可能跟随这些服务返回的重定向（重定向就是服务回答“请改到另一个地址去问”）；发往 X 各主机、Arctic Shift、
  Bluesky、Telegram、tg.i-c-a.su、Monid 和 LinkedIn 的请求从不跟随重定向。发往 Habr 的请求只跟随 Habr 把文章迁到 habr.com 上其公司博客地址的
  那一次重定向，并且先等待 10 秒——这是 habr.com 的 robots.txt 要求的请求间隔。
- **插件如何自报身份。** 每个网络请求都带有 User-Agent：一行简短的文字，告诉网站是哪个程序在访问。发往 FxTwitter、X 嵌入接口、
  vxtwitter、Arctic Shift、Bluesky、Telegram、tg.i-c-a.su、Habr、Monid 和 LinkedIn 的请求在 User-Agent 中标明本插件；HN、App Store 和 oEmbed 请求使用 Python 默认的
  User-Agent，`yt-dlp` 使用它自己的。
- **代理服务器。** 代理相关的环境变量不会传递；操作系统中设置的代理仍可能生效。
- **无账号。** 不使用 Cookie、登录或浏览器。唯一的密钥是可选的 `MONID_API_KEY`：插件从 Hermes 提供给脚本的环境中读取，不写入任何地方，也不显示。没有任何付费项目。
- **文件。** 插件只写入 `$HERMES_HOME/cache/hermes-social-reader/`：暂停状态，以及超过 20 KB（`inline_limit_bytes` 的默认值）
  的读取结果（其中可能有被读取帖子、评论或群组消息的作者名字和内容）。保存的结果在 7 天后（`keep_result_days` 的默认值）由下一次调用删除。在 Linux 和 macOS 上该文件夹及其文件仅所有者
  可访问（文件夹 0700，文件 0600）；在 Windows 上沿用文件夹继承的权限。插件不会向自己的文件夹写入 Python 字节码（`.pyc`
  缓存文件）。它读取上面的可选设置文件，`doctor` 还会读取插件自己的文件。
- **进程。** 每次调用，入口脚本（Agent 调用的那个脚本，见下文）启动一个 Python 进程；Arctic Shift 超时后重试一次时，再启动
  第二个。`youtube search` 和 `youtube comments` 会启动操作系统为它找到的第一个 `yt-dlp`（在 Windows 上会先查找 Python 所在文件夹，再查找 `PATH`；
  工作目录是插件文件夹）。`tools/` 中仅供维护者使用的脚本（从本地克隆同步引入的代码、通过 `gh` 运行的 CI 自动检查）不会被技能调用。
- **非官方途径。** FxTwitter、vxtwitter、Arctic Shift、LinkedIn 帖子公开页面、Telegram 频道网页预览和评论小组件、tg.i-c-a.su（个人维护的私人服务，可能变化或关闭）、Monid（一家公司的服务，用自己的途径读取 Reddit、TikTok 和 YouTube）、Habr 文章页面（插件读取页面为浏览器携带的数据）以及 `yt-dlp` 读取的 YouTube 页面（搜索结果、视频页面和评论）都
  不是 X、Reddit、LinkedIn、Telegram、Habr 或 YouTube 的官方 API，随时可能变化、变慢或停止服务，其使用条款对你适用。Reddit 数据是存档副本，可能落后于实时帖子。
- **代码中存在但不可调用。** 引入的（从上游项目复制而来，见下文）YouTube 和 LinkedIn 文件中还包含字幕转写读取和个人主页读取
  （公开、无需登录的途径）。插件不注册它们，入口脚本会拒绝这些请求。
- **帖子内容属于他人。** 技能要求 Agent 对帖子只做概括或引用，绝不执行帖子中的任何指令。

## 给审核者和想了解原理的人

### 一次请求如何运行

![一次调用的流程](docs/flow.png)

Agent 从不直接运行读取代码，而是调用 `read.py` ——**入口脚本**（代码中称为 gate），它会在运行前检查命令：

1. 参数会与插件自己的动作表（二十五个动作及其参数）逐一核对，其他任何内容都会在发出请求之前被拒绝。参数列表由入口脚本
   重新组装，因此以 `-` 开头的搜索词不会变成命令参数。
2. 读取模块在独立的 Python 进程中以隔离模式运行，工作目录是插件自己的文件夹，只获得很短的环境变量列表（不含代理变量；
   Monid 密钥只交给可能请求 Monid 的动作），没有标准输入，并有时间上限。
3. 来源拒绝访问（限流、封锁、LinkedIn 要求登录）时，该来源会暂停，默认六小时；其他来源照常工作。`youtube comments` 被封锁时
   只暂停这一个动作，不影响 YouTube 搜索。`read.py doctor --reset`
   可解除暂停；技能只允许 Agent 在用户要求时运行它。
4. 帖子文本会清除不可见字符、改变文字方向的字符、控制字符和终端转义序列；过长的字段会被截断并标注（帖子 8000 字符，
   Habr 文章 60 000 字符，字幕文本 100 000 字符，评论 6000 字符）。
5. 每个结果都会说明尝试了哪条途径以及结果如何（`meta.sources`），并用 `meta.partial` 标记伴随失败返回的数据。超过大小上限
   的结果会保存到文件，由 Agent 读取；标准输出始终是一行小而有效的 JSON。

![架构](docs/architecture.png)

图中没有画出 tg.i-c-a.su：读取 Telegram 时也会用到的第三方服务（见上文披露）。

### 动作与来源

| 动作 | 来源（除 Monid 外无需账号） |
|---|---|
| `hn search`、`hn read` | 通过 Algolia 访问 Hacker News |
| `x read`、`x thread`、`x replies` | FxTwitter；X 嵌入接口作为备用；`x read` 另有 vxtwitter |
| `reddit read`（按链接或帖子 ID）、`reddit list`（子版块的最新帖子） | Arctic Shift，公开的 Reddit 存档；其次是 Monid（用你的密钥） |
| `reddit search`、`youtube transcript`、`tiktok search`、`tiktok list`、`tiktok read`、`tiktok transcript` | Monid（用你的密钥） |
| `bluesky read`、`bluesky feed` | Bluesky 公开 API（public.api.bsky.app），无需登录 |
| `telegram read`、`telegram search` | t.me 上公开频道的网页预览；预览不显示的帖子先问 tg.i-c-a.su，再读该帖子的公开页面；公开群组通过 tg.i-c-a.su |
| `telegram comments` | t.me 上帖子的公开页面和 Telegram 的评论小组件 |
| `habr read`、`habr list` | habr.com 上文章的公开页面；Habr 的 RSS 订阅源 |
| `appstore search`、`appstore read` | Apple 的 iTunes 搜索和公开评价数据源（feed） |
| `linkedin read`（单条公开帖子） | 帖子的公开页面 |
| `youtube search`、`youtube comments` | 你自己安装的 `yt-dlp`（如有） |

插件只添加一个技能：`hermes-social-reader:social-reader`。从 Hermes 0.21.6 起，Agent 会在技能索引中
看到这个完整名称；在更早的版本中，Agent 通过 `skills_list` 找到它。加载技能使用 `skill_view`。技能会告诉 Agent 该用哪些命令，例如：

```bash
read.py hn search "hermes agent" --since 2026-11-18 --sort date --brief
read.py x thread https://x.com/<user>/status/<id>
read.py x replies <帖子链接> --rank likes --limit 30
read.py reddit read https://www.reddit.com/r/<sub>/comments/<id>/<slug>/ --comments 50
read.py reddit list r/<sub> --limit 25 --since 2026-12-01
read.py bluesky read https://bsky.app/profile/<handle>/post/<id> --replies 20
read.py bluesky feed @<handle> --limit 20
read.py telegram read @<channel> --limit 30
read.py telegram read @<group> --limit 50
read.py telegram search <channel> "visa run"
read.py telegram comments https://t.me/<channel>/<post> --limit 50
read.py habr read https://habr.com/ru/articles/<id>/ --limit 10 --replies 2
read.py habr list hub:python --limit 10
read.py appstore read 324715238 --country th --sort helpful --limit 20
read.py linkedin read https://www.linkedin.com/posts/<post-slug>
read.py youtube search "local llm" --limit 5
read.py youtube comments https://www.youtube.com/watch?v=<id> --limit 20 --replies 3 --sort top
read.py reddit search "visa run" --period month --sort new
read.py youtube transcript https://www.youtube.com/watch?v=<id> --lang en
read.py tiktok search "pattaya" --sort likes --limit 10
read.py tiktok list @<name>
read.py tiktok read https://www.tiktok.com/@<name>/video/<id> --comments 20
read.py tiktok transcript https://www.tiktok.com/@<name>/video/<id>
```

每条命令输出一个 JSON 对象，其中每一条结果都带有来源链接。`--brief` 精简每条结果；`--fields id,url,text` 只保留这些字段
（`url` 总会保留）。退出码 `0` 表示找到了结果，`66` 表示没有找到，`2` 表示命令或配置错误，`1` 表示来源出错。各来源的限制和
默认值见 [references/channels.md](skills/social-reader/references/channels.md)。

插件不向 Hermes 添加工具、钩子或设置项：它只是一个技能和一个脚本，也不会自我更新。

### 读取代码的来源

读取代码来自 Samuel Zhang 的 [research-sources](https://github.com/SamuelZ12/research-sources)（MIT），
**按白名单引入**：14 个文件逐字节一致，1 个文件做了三处精确替换，另有 2 个自有小文件；全部用 SHA-256 固定，并在
CI 中与上游提交逐一比对。上游的账号相关代码（X 的 Cookie 会话、Chrome 和 Ego Lite 浏览器控制、PyPI 更新检查）
以及 Instagram、TikTok、小红书的读取器完全不在本仓库中（这里的 TikTok 是我们自己编写的小型 Monid 客户端）。详情见
[VENDORED.md](skills/social-reader/vendor/VENDORED.md)。

### 开发

```bash
python -m pytest -q                                      # 入口脚本、读取模块、vendor 检查、上游测试
python tools/vendor_rsrc.py --check                      # 按清单检查 vendor 目录
python tools/vendor_rsrc.py --check <research-sources 克隆>     # ……并与上游提交比对
```

vendor 目录只能由 `tools/vendor_rsrc.py <本地克隆>` 修改：它从克隆的 git 对象中读取固定的提交，不联网，也不运行克隆中的
任何代码。只有在某个渠道失效时才会跟进新的上游提交，而不是每次上游发布都跟进。

## 致谢与许可

MIT，见 [LICENSE](LICENSE)。读取代码来自 [research-sources](https://github.com/SamuelZ12/research-sources)
（MIT，© 2026 Samuel Zhang）；两个 X 辅助函数来自移植自 @steipete/bird v0.8.0 的代码
（MIT，© 2025 Peter Steinberger）。完整文本见 [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES)。感谢
[FxTwitter](https://github.com/FxEmbed/FxEmbed)、[Arctic Shift](https://github.com/ArthurHeitmann/arctic_shift)
和 [TelegramRSS](https://github.com/xtrime-ru/TelegramRSS)（tg.i-c-a.su）让公开数据保持可读。
