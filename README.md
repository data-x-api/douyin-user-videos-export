# 抖音博主作品怎么导出？给主页链接，他发过的视频一条命令存成 CSV

抖音博主作品导出：把博主主页链接（App 里复制的分享文字原样粘贴也行）或 sec_uid 交给 `dy_user_videos.py`，这个账号发过的视频从新到旧一页页导出成 Excel 能直接打开的 CSV：文案、话题、点赞、评论、转发、收藏、时长、发布时间、视频链接，要的话再存一份 JSON。**不用登录抖音，不用 Cookie，不用开浏览器**，一个 Python 文件、只用标准库。按页付费：一页最多 20 条，每页 $0.002（2026-12-16 的价目，脚本每次运行前会读现价），**导出 1,000 条作品大约 $0.10**；出错和超时不收费。数据来自 [DataXAPI](https://dataxapi.com/zh/?ref=gh-douyin-user-videos-export) 的接口。

[不装也能用：网页版免费试导](https://dataxapi.com/zh/tools/douyin-creator-videos-export/?ref=gh-douyin-user-videos-export) · [注册领 Key（可免费试用）](https://dataxapi.com/zh/signin/?ref=gh-douyin-user-videos-export&button=gh-douyin-user-videos-export) · [接口说明](https://dataxapi.com/zh/apis/douyin/users/videos/list/?ref=gh-douyin-user-videos-export) · [English](#english)

## 安装

```bash
npx skills add data-x-api/douyin-user-videos-export      # 装成 AI 助手的技能（Claude Code、Codex、Cursor 等）
# 或者直接用脚本（Python 3.9 以上，不用装任何依赖）：
git clone https://github.com/data-x-api/douyin-user-videos-export && cd douyin-user-videos-export
```

## 用法

```bash
python3 dy_user_videos.py https://www.douyin.com/user/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M   # 默认 5 页，约 100 条
python3 dy_user_videos.py "长按复制此条消息，打开抖音搜索，查看TA的更多作品。 https://v.douyin.com/xxxx/"     # 分享文字原样粘贴
python3 dy_user_videos.py <主页链接> --since 2026-11-01 --pages 50       # 只要 11 月 1 日以后发的，拉到更早的就停
python3 dy_user_videos.py --file creators.txt --all --max-spend 1 --json  # 一行一个博主，每个拉到最后一页
```

还没有 Key 也可以先跑：脚本只打印这次要拉几页、最多花多少、真实输出长什么样、去哪领 Key，不调用收费接口。拿到 Key 后 `cp .env.example .env` 填进去（或 `export DATAXAPI_API_KEY=...`），再跑同一条命令。

给博主的一条视频链接也行：接口先查出发布者，这一步另收一次。

## 真实运行

2026 年 12 月 16 日，用 DataXAPI 的 Key 导出央视新闻最近的作品：

```text
$ python3 dy_user_videos.py https://www.douyin.com/user/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M --pages 3 --json
[1/1] MS4wLjABAAAAgq8cb7cn9Byh...
  第 1 页：20 条，扣费 $0.002
  第 2 页：20 条，扣费 $0.002
  第 3 页：20 条，扣费 $0.002
  央视新闻：60 条作品，存到 out/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M.csv, out/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M.json
调用 3 次，共扣费 $0.006。出错和超时不收费。
```

其中几行（[examples/cctvnews.csv](examples/cctvnews.csv) 是这次导出的一部分，封面和视频地址会过期，已去掉）：

| published_at_beijing | text | likes | comments | shares | saves | duration_s |
|---|---|---:|---:|---:|---:|---:|
| 2026-12-16 17:45:09 | 大模型为何越来越“全能”？GPT6.3更新，这一次我们更需要关注什么？… | 3406 | 113 | 509 | 254 | 199.53 |
| 2026-12-16 12:42:57 | 《欢迎来龙餐馆》入围奥斯卡国际影片短名单，是15部入选影片中唯一的华语片。… | 121526 | 116 | 8844 | 1875 | 15.464 |
| 2026-12-15 19:12:43 | 胸外按压节奏如何把握？来，跟着《最炫民族风》学会心肺复苏。… | 165722 | 100 | 82594 | 9746 | 23.683 |

## 输出哪些列

每个博主一个 `out/<sec_uid>.csv`（带 BOM，Excel 打开中文不乱码），加 `--json` 另存 `out/<sec_uid>.json`（接口原样返回的作品）。

| 列 | 意思 |
|---|---|
| `author_name` / `author_id` | 博主昵称和 sec_uid |
| `video_id` / `url` | 视频编号和链接 |
| `published_at_beijing` / `published_at_utc` | 发布时间，北京时间和 UTC 各一列 |
| `is_pinned` | 置顶的作品写 `yes` |
| `text` / `hashtags` | 文案和话题 |
| `likes` / `comments` / `shares` / `saves` | 点赞、评论、转发、收藏数 |
| `duration_s` | 时长（秒） |
| `categories` | 平台给的内容分类 |
| `cover_url` / `video_url` | 封面和视频地址（带签名，过一段时间会失效，要用请尽快下载） |

这个接口不给播放量，所以没有这一列。

## 花多少

| 做什么 | 接口 | 怎么算 |
|---|---|---|
| 博主作品 | `douyin.users.videos.list` | 每页一次，一页最多 20 条 |

2026-12-16 每页 $0.002（[现价](https://dataxapi.com/prices.json?ref=gh-douyin-user-videos-export)，脚本运行前也会读一次）：**1,000 条作品约 50 页，大约 $0.10**；一个发了 300 条的博主全部导出约 15 页，大约 $0.03。

花费上限：每次调用带 `X-Max-Price`，比现价贵就不调；整次运行不超过 `--max-spend`（默认 $0.50），到了就停，已拿到的照样存下。出错和超时不收费；同一页重试带同一个 `Idempotency-Key`，不会扣两次。

## 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| 博主 | | 主页链接、分享文字或 sec_uid，可以给多个 |
| `--file` | | 一行一个博主的文本文件 |
| `--pages N` | 5 | 每个博主最多拉几页 |
| `--all` | 关 | 拉到最后一页（受 `--max-spend` 限制） |
| `--since` | | 只要这天及以后发的（如 `2026-11-01`，按 UTC 日期），拉到更早的就停 |
| `--max-spend` | 0.50 | 整次运行最多花多少美元 |
| `--json` | 关 | 另存一份 JSON |
| `--out` | `out` | 输出目录 |
| `--dry-run` | 关 | 有 Key 也只看计划和花费 |

## 在 AI 助手里用

装成技能（`npx skills add data-x-api/douyin-user-videos-export`）后直接说：“把这个抖音博主最近一个月的作品导出成表格，按点赞排，先告诉我要花多少。”技能写法见 [SKILL.md](SKILL.md)。

也可以一行接上 DataXAPI 的远程 MCP，让 AI 直接调同样的接口：

```bash
claude mcp add --transport http dataxapi "https://api.dataxapi.com/mcp?ch=gh-douyin-user-videos-export" --header "Authorization: Bearer $DATAXAPI_API_KEY"
```

其他客户端看 [MCP 接入说明](https://dataxapi.com/zh/mcp/?ref=gh-douyin-user-videos-export)。

## 常见问题

**导出抖音博主的作品要登录吗？** 不用。脚本用你的 DataXAPI Key 调接口，不需要抖音账号、Cookie 或浏览器。

**sec_uid 在哪？** 电脑上打开博主主页，地址栏 `douyin.com/user/` 后面 MS4w 开头的那一串就是；手里只有 App 分享文字的话直接粘贴，不用自己找。

**能导出全部作品吗？** 加 `--all` 一页页拉到最后，花费受 `--max-spend` 限制。

**能批量导出多个博主吗？** 能，命令后面给多个链接，或者用 `--file` 给一个列表，每个博主各存一个 CSV。

**作品下的评论怎么导出？** 用姊妹仓库 [douyin-comments-export](https://github.com/data-x-api/douyin-comments-export)，把这里导出的视频链接交给它。

## English

**How do I export a Douyin creator's videos?** Give `dy_user_videos.py` the creator's profile link, the share text copied from the app, or their sec_uid. It saves every video they posted, newest first, to a CSV that opens in Excel: caption, hashtags, likes, comments, shares, saves, length, time posted and link; JSON too with `--json`. No Douyin login, no cookies, no browser: one Python file, standard library only. You pay per page: up to 20 videos a page at $0.002 a page (prices of 16 December 2026; the script reads the live price before it runs), so **1,000 videos cost about $0.10**. Errors and timeouts are not charged.

```bash
git clone https://github.com/data-x-api/douyin-user-videos-export && cd douyin-user-videos-export
python3 dy_user_videos.py "https://www.douyin.com/user/<sec_uid>" --since 2026-11-01 --pages 50
```

Without a key it prints how many pages it would fetch, the most it could cost and where to get a key, and calls nothing. [Try it in the browser, no install](https://dataxapi.com/tools/douyin-creator-videos-export/?ref=gh-douyin-user-videos-export) · [Get a key (free trial)](https://dataxapi.com/signin/?ref=gh-douyin-user-videos-export&button=gh-douyin-user-videos-export) · [Endpoint docs](https://dataxapi.com/apis/douyin/users/videos/list/?ref=gh-douyin-user-videos-export)

## 说明

- [DataXAPI](https://dataxapi.com/zh/?ref=gh-douyin-user-videos-export) 的示例项目，和抖音没有关系。只导出公开作品。
- 问题请开 issue 或写信到 support@dataxapi.com。MIT 许可。

## 中断后从哪一页接着导

```sh
python3 dy_user_videos.py "$PROFILE_URL" --pages 2 --max-spend 0.004 --out out/batch1 --resume
```

从第一次就加 `--resume`，中途停了用同一把 Key、同样的输入和目录再跑。已成功的页从本地读，按编号去重后重建 CSV。想继续取，调大页数或 `--max-spend`，它是整个目录累计的美元上限，包含未确认请求的预留。请求中断后 23 小时内沿用原请求标识。游标失效时保留旧目录，另开目录从头取，两批之间排序可能变化。目录里有原始页和游标，请保密，同一时间只跑一个进程。

把 `$PROFILE_URL` 换成博主主页完整链接。用作品链接起步还要预留查作者的费用。
