# hermes-social-reader

![hermes-social-reader](docs/banner.png)

[English](README.md) · [Русский](README.ru.md) · **中文**

一个 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 插件，**无需账号、Cookie、API 密钥或浏览器**即可读取公开讨论：
X 的帖子、长串（thread）和回复，按链接读取 Reddit 帖子，Hacker News 的搜索与讨论，App Store 用户评价，LinkedIn
公开帖子，以及 YouTube 搜索。每条命令输出一个 JSON 信封，代理可以从中引用内容，每一条结果都带有来源链接。

免费使用。插件不会登录任何服务，不会自我更新，也不向 Hermes 添加工具、钩子或设置项：它只是一个技能和一个脚本。

## 能读什么

| 向代理提问 | 动作 | 来源（无需账号） |
|---|---|---|
| “这个月 HN 上怎么评价 X？” | `hn search`、`hn read` | 通过 Algolia 访问 Hacker News |
| “读一下这条 X 帖子和它的回复” | `x read`、`x thread`、`x replies` | FxTwitter、X 的嵌入接口 |
| “总结这个 Reddit 帖子” | `reddit read`（按链接或帖子 ID） | Arctic Shift，公开的 Reddit 存档 |
| “泰国区 App Store 上这个应用的评价” | `appstore search`、`appstore read` | Apple 的 iTunes 搜索和评价订阅 |
| “这条 LinkedIn 帖子说了什么？” | `linkedin read`（单条公开帖子） | 帖子的公开页面 |
| “找一些关于 Y 的 YouTube 视频” | `youtube search` | 你自己安装的 `yt-dlp`（如有） |

**不包含：** X 搜索和时间线、Reddit 搜索、子版块列表和分享链接（`/s/`）、YouTube 字幕转写、LinkedIn 个人主页、
Instagram、TikTok、小红书（RedNote）。技能会让代理直接说明做不到，而不是去找变通办法。

## 工作原理

![一次调用的流程](docs/flow.png)

代理从不直接运行读取代码，而是调用 `read.py` ——**闸门（gate）**：

1. 参数会与插件自己的动作表（十个动作及其参数）逐一核对，其他任何内容都会在发出请求之前被拒绝。参数列表由闸门
   重新组装，因此以 `-` 开头的搜索词不会变成命令参数。
2. 读取器在独立的 Python 进程中以隔离模式运行，只获得很短的环境变量列表（不含代理设置、密钥或令牌），没有标准输入，
   并有时间上限。
3. 当某个来源拒绝访问（限流、封锁、LinkedIn 登录墙）时，该来源会暂停六小时，避免代理反复请求；其他来源照常工作。
   `read.py doctor --reset` 可以解除暂停。
4. 超过 20 KB 的结果会保存到文件，由代理读取；标准输出始终是一个小而有效的信封。

![架构](docs/architecture.png)

读取代码来自 Samuel Zhang 的 [research-sources](https://github.com/SamuelZ12/research-sources)（MIT），
**按白名单引入**：14 个文件逐字节一致，1 个文件做了三处精确替换，另有 2 个自有小文件；全部用 SHA-256 固定，并在
CI 中与上游提交逐一比对。上游的账号相关代码（X 的 Cookie 会话、Chrome 和 Ego Lite 浏览器控制、PyPI 更新检查）
以及 Instagram、TikTok、小红书的读取器完全不在本仓库中。详情见
[VENDORED.md](skills/social-reader/vendor/VENDORED.md)。

## 安装

要求：Hermes Agent ≥ 0.21，Python ≥ 3.11（仅标准库）。`youtube search` 需要 `PATH` 中有
[yt-dlp](https://github.com/yt-dlp/yt-dlp)；其他动作不需要。

```bash
hermes plugins install hermes-social-reader     # 经过审核、固定提交的目录条目
hermes plugins enable hermes-social-reader
```

在目录条目上线之前，请安装一个审核过的提交：`hermes plugins install
https://github.com/itpartypattaya/hermes-social-reader --ref <提交>`。

技能名为 `hermes-social-reader:social-reader`。插件技能不会进入系统提示词的技能索引；代理通过 `skills_list`
找到它，通过 `skill_view` 加载它。无需联网即可检查安装：

```bash
python3 ~/.hermes/plugins/hermes-social-reader/skills/social-reader/scripts/read.py doctor
```

## 使用

用自然语言提问即可，技能会告诉代理该用哪些命令，例如：

```bash
read.py hn search "hermes agent" --since 2026-11-18 --sort date --brief
read.py x thread https://x.com/<user>/status/<id>
read.py x replies <帖子链接> --rank likes --limit 30
read.py reddit read https://www.reddit.com/r/<sub>/comments/<id>/<slug>/ --comments 50
read.py appstore read 324715238 --country th --sort helpful --limit 20
read.py linkedin read https://www.linkedin.com/posts/<post-slug>
read.py youtube search "local llm" --limit 5
```

`--brief` 精简每条结果；`--fields id,url,text` 只保留这些字段（`url` 总会保留）。退出码：0 有结果，66 无结果，
2 命令或配置错误，1 来源出错。

### 设置（可选）

`$HERMES_HOME/hermes-social-reader.json`；任何字段无效时都会单独回退到默认值：

```json
{"pause_hours": 6, "inline_limit_bytes": 20000, "keep_result_days": 7, "timeout_seconds": 150,
 "channels_off": []}
```

`channels_off` 填写本安装不使用的渠道名（如 `"linkedin"`、`"youtube"`）。

## 披露

- **网络。** 只有你提供的帖子、长串、故事或应用的链接/ID（以及 HN、App Store、YouTube 搜索的关键词）会离开你的机器，
  且只发往以下主机：hn.algolia.com、news.ycombinator.com（投票页面）、api.fxtwitter.com、cdn.syndication.twimg.com、
  arctic-shift.photon-reddit.com、itunes.apple.com、www.linkedin.com，以及通过你自己的 `yt-dlp` 访问的
  www.youtube.com。请求的 User-Agent 标明本插件。代理相关的环境变量不会传递；操作系统中设置的代理仍可能生效。
- **无账号。** 不使用 Cookie、登录、API 密钥或浏览器，没有任何付费项目。
- **文件。** 插件只写入 `$HERMES_HOME/cache/hermes-social-reader/`（暂停状态，以及超过 20 KB 的结果，7 天后删除；
  在 Linux 和 macOS 上仅所有者可读，在 Windows 上不额外限制权限），只读取上面的可选设置文件。
- **进程。** 每次调用闸门启动一个 Python 进程；`youtube search` 会启动你的 `yt-dlp`。
- **非官方途径。** FxTwitter、Arctic Shift、LinkedIn 帖子公开页面和 YouTube 搜索结果页都不是 X、Reddit、LinkedIn
  或 YouTube 的官方 API，随时可能变化、变慢或停止服务，其使用条款对你适用。Reddit 数据是存档副本，可能落后于实时帖子。
- **代码中存在但不可调用。** 引入的 YouTube 和 LinkedIn 文件中还包含字幕转写读取和个人主页读取（公开、无需登录的途径）。
  插件不注册它们，闸门会拒绝这些请求。
- **帖子内容属于他人。** 技能要求代理只做转述和总结，绝不执行帖子中的任何指令。

## 开发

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
