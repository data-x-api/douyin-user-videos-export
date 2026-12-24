# 怎么把对标账号所有抖音视频的文案批量提取出来？

把博主主页链接交给 `dy_user_videos.py`，加 `--transcribe` 就会导出所有能取到的作品。**作者写的简介进 CSV，视频里说的话单独存逐字稿**，每条一份 Markdown，另有一份 `all.md` 方便整批交给 AI。无需登录抖音，使用 DataXAPI Key，费用包括作品列表和转写，可以设整个目录的美元上限。

只有一批视频链接，或者小红书、B 站、快手、视频号、TikTok、YouTube 的也要一起转，用 [bulk-video-transcripts](https://github.com/data-x-api/bulk-video-transcripts)。For links from other platforms, use that one.

[不装也能用：网页版免费试导](https://dataxapi.com/zh/tools/douyin-creator-videos-export/?ref=gh-douyin-user-videos-export) · [注册领 Key（可免费试用）](https://dataxapi.com/zh/signin/?ref=gh-douyin-user-videos-export&button=gh-douyin-user-videos-export) · [接口说明](https://dataxapi.com/zh/apis/douyin/users/videos/list/?ref=gh-douyin-user-videos-export) · [English](#english)

## 安装

```bash
npx skills add data-x-api/douyin-user-videos-export      # 装成 AI 助手的技能
# 或者直接用脚本（Python 3.9 以上，不用装任何依赖）：
git clone https://github.com/data-x-api/douyin-user-videos-export && cd douyin-user-videos-export
```

不想下载代码，装了 [uv](https://docs.astral.sh/uv/) 的直接 `uvx douyin-user-videos-export 主页链接 --transcribe --dry-run`，也可以 `pipx install douyin-user-videos-export`，参数都一样，`.env` 放在当前文件夹。

## 一条命令批量转写

用 Python 3.9 或更新版本，不用另装依赖。复制 `.env.example` 为 `.env` 填入 Key，或设置环境变量 `DATAXAPI_API_KEY`。没有 Key 或加上 `--dry-run` 只看计划和单价。

```bash
PROFILE_URL="https://www.douyin.com/user/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M"
python3 dy_user_videos.py "$PROFILE_URL" --transcribe --max-spend 1 --out out/archive
```

默认从最新一页翻到末页或累计预算上限。只要最近 10 条，或某天起发布的作品，可以这样选。日期按 UTC 算，包含当天。置顶作品也按发布时间选。

```bash
python3 dy_user_videos.py "$PROFILE_URL" --transcribe --limit 10 --max-spend 1 --out out/latest
python3 dy_user_videos.py "$PROFILE_URL" --transcribe --since 2026-12-01 --max-spend 1 --out out/dec
```

| 文件 | 内容 |
|---|---|
| `<账号编号>.csv` | 作品表。`text` 只放作者简介，`transcript_status` 写转写状态，`transcript_file` 指向对应文件 |
| `<账号编号>/video-<作品编号>.md` | 发布时间、作品链接和口播逐字稿。未识别到人声、图文作品、无法获取分别标明 |
| `<账号编号>/all.md` | 汇总这一批的逐字稿和状态，不混入作品简介 |

**暂停后怎么继续？** 转写自动保存进度，Ctrl+C 或预算不足时保留已取内容。用同一把 Key、同样的输入和目录再跑，已取的作品页和逐字稿直接从本地读取。预算按目录累计，需要时调高 `--max-spend`。一批完成后想查新作品，加 `--refresh` 重新读取列表，已转写的作品按编号复用。若更新中断，带 `.partial` 的作品表和合并稿记录本次进度，上批完整文件保留。更换账号或筛选条件时用新目录。输出含临时链接和凭证，请保留隐藏文件 `.pages.sqlite3`，不要公开或并发写入。

**有一条取不到怎么办？** 临时取不到的作品，表格和 Markdown 会写“这次没取到”。脚本继续处理后面的作品，结束时报出待补数量。用原命令重跑会先补这些作品，合并稿仍按作品顺序排列。连续 3 条没取到才暂停。Key、余额或预算问题会立即停止。明确没有人声、非视频或不可见的作品单独标记，重跑保留原状态。

**长视频怎么取？** 收到排队凭证后会按接口提示等待，自动取回结果。若暂停，请在凭证有效期内续跑（提交后 24 小时）。2026-12-23 目录支持最多 2 小时的视频。脚本会在每次请求前检查最高可能费用，长视频按凭证中的分钟数预留。预算不足会先停下，未确认的请求保留额度并在 23 小时内复用原标识。

### 真实转写 · 2026-12-23 北京时间

用公开媒体账号试了最近 10 条作品，其中 9 条有文字，1 条未识别到人声。第 4 条时长 316 秒，先收到排队凭证，再取回结果。终端输出如下。

```text
$ python3 dy_user_videos.py https://www.douyin.com/user/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M --transcribe --limit 10 --max-spend 0.35 --out out/news10
作品每页 $0.002，转写每条 $0.002 + 每分钟 $0.0038，首次请求预留 $0.021，长视频按任务分钟数预留。累计上限 $0.35
[1/1] MS4wLjABAAAAgq8cb7cn9Byh...
  第 1 页：20 条，扣费 $0.002
  [1/10] 7722459691741105408 已转写
  [2/10] 7722418180991323402 已转写
  [3/10] 7722408353493683466 已转写
  正在转写，5 秒后取回…
  [4/10] 7722319162680282402 已转写
  [5/10] 7722111383797501193 已转写
  [6/10] 7722296509961620770 已转写
  [7/10] 7722278156454972698 已转写
  [8/10] 7722127752400227584 未识别到人声
  [9/10] 7722115721546845503 已转写
  [10/10] 7722108643197488425 已转写
  合并文件 out/news10/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M/all.md，已列出 10 条，待转写 0 条
  央视新闻：10 条作品，存到 out/news10/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M.csv
调用 12 次，共扣费 $0.0826。
目录累计（含预留）$0.0826
```

表格和合并稿里有 10 条记录。第 8 条的文件里写明“未识别到人声”，没有用作品简介填充。原命令再跑一次，终端显示 `调用 0 次，共扣费 $0.00。`，合并稿内容不变。两次共花 **$0.0826**。

## 只导出作品表

```bash
python3 dy_user_videos.py https://www.douyin.com/user/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M   # 默认 5 页，约 100 条
python3 dy_user_videos.py "长按复制此条消息，打开抖音搜索，查看TA的更多作品。 https://v.douyin.com/xxxx/"     # 分享文字原样粘贴
python3 dy_user_videos.py "$PROFILE_URL" --since 2026-11-01 --pages 50       # 只要 11 月 1 日以后发的，拉到更早的就停
python3 dy_user_videos.py --file creators.txt --all --max-spend 1 --json  # 一行一个博主，每个拉到最后一页
```

还没有 Key 也可以先跑：脚本只打印这次要拉几页、最多花多少、真实输出长什么样、去哪领 Key，不调用收费接口。拿到 Key 后 `cp .env.example .env` 填进去（或 `export DATAXAPI_API_KEY=...`），再跑同一条命令。

给博主的一条视频链接也行：接口先查出发布者，这一步另收一次。

## 仅作品表的真实运行

2026 年 12 月 16 日，用 DataXAPI 的 Key 导出央视新闻最近的作品：

```text
$ python3 dy_user_videos.py https://www.douyin.com/user/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M --pages 3 --json
[1/1] MS4wLjABAAAAgq8cb7cn9Byh...
  第 1 页：20 条，扣费 $0.002
  第 2 页：20 条，扣费 $0.002
  第 3 页：20 条，扣费 $0.002
  央视新闻：60 条作品，存到 out/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M.csv, out/MS4wLjABAAAAgq8cb7cn9ByhZbmx-XQDdRTvFzmJeBBXOUO4QflP96M.json
调用 3 次，共扣费 $0.006。
```

其中几行（[examples/cctvnews.csv](examples/cctvnews.csv) 是这次导出的一部分，封面和视频地址会过期，已去掉）：

| published_at_beijing | text | likes | comments | shares | saves | duration_s |
|---|---|---:|---:|---:|---:|---:|
| 2026-12-16 17:45:09 | 大模型为何越来越“全能”？GPT6.3更新，这一次我们更需要关注什么？… | 3406 | 113 | 509 | 254 | 199.53 |
| 2026-12-16 12:42:57 | 《欢迎来龙餐馆》入围奥斯卡国际影片短名单，是15部入选影片中唯一的华语片。… | 121526 | 116 | 8844 | 1875 | 15.464 |
| 2026-12-15 19:12:43 | 胸外按压节奏如何把握？来，跟着《最炫民族风》学会心肺复苏。… | 165722 | 100 | 82594 | 9746 | 23.683 |

## 输出哪些列

每个博主一个 `out/<sec_uid>.csv`（带 BOM），加 `--json` 另存 `out/<sec_uid>.json`（接口原样返回的作品）。

| 列 | 意思 |
|---|---|
| `author_name` / `author_id` | 博主昵称和 sec_uid |
| `video_id` / `url` | 视频编号和链接 |
| `published_at_beijing` / `published_at_utc` | 发布时间，北京时间和 UTC 各一列 |
| `is_pinned` | 置顶的作品写 `yes` |
| `text` / `hashtags` | 作品简介和话题 |
| `likes` / `comments` / `shares` / `saves` | 点赞、评论、转发、收藏数 |
| `duration_s` | 时长（秒） |
| `categories` | 平台给的内容分类 |
| `cover_url` / `video_url` | 封面和视频地址（带签名，过一段时间会失效，要用请尽快下载） |

这个接口不给播放量，所以没有这一列。

## 花多少

| 做什么 | 接口 | 怎么算 |
|---|---|---|
| 博主作品 | `douyin.users.videos.list` | 每页一次，一页最多 20 条 |
| 口播逐字稿 | `douyin.videos.transcript.get` | 基础费用加识别分钟数，长视频持凭证取回 |

2026-12-23 目录显示转写每条 $0.002 加每分钟 $0.0038，首次请求预留 $0.021。运行时读取[转写接口现价](https://dataxapi.com/zh/apis/douyin/videos/transcript/get/?ref=gh-douyin-user-videos-export)。以下例子仅算作品列表。

2026-12-16 每页 $0.002（[现价](https://dataxapi.com/prices.json?ref=gh-douyin-user-videos-export)，脚本运行前也会读一次）：**1,000 条作品约 50 页，大约 $0.10**；一个发了 300 条的博主全部导出约 15 页，大约 $0.03。

花费上限：每次调用带 `X-Max-Price`，比现价贵就不调；整次运行不超过 `--max-spend`（默认 $0.50），到了就停，已拿到的照样存下。同一页重试带同一个 `Idempotency-Key`，不会扣两次。

## 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| 博主 | | 主页链接、分享文字或 sec_uid，可以给多个 |
| `--file` | | 一行一个博主的文本文件 |
| `--pages N` | 仅列表默认 5 页 | 每个博主最多拉几页 |
| `--transcribe` | 关 | 逐条转写，默认翻到最后一页，自动续跑 |
| `--limit N` | 无 | 每个账号最近 N 条，默认翻到够数为止 |
| `--refresh` | 关 | 完成后重读列表，复用已有逐字稿 |
| `--all` | 关 | 拉到最后一页（受 `--max-spend` 限制） |
| `--since` | | 只要这天及以后发的（如 `2026-11-01`，按 UTC 日期），拉到更早的就停 |
| `--max-spend` | 0.50 | 整次运行最多花多少美元 |
| `--json` | 关 | 另存一份 JSON |
| `--out` | `out` | 输出目录 |
| `--dry-run` | 关 | 有 Key 也只看计划和花费 |

## 在 AI 助手里用

装成技能（`npx skills add data-x-api/douyin-user-videos-export`）后直接说：“把这个抖音博主最近一个月的作品导出成表格，按点赞排，先告诉我要花多少。”技能写法见 [SKILL.md](SKILL.md)。

也可以直接查看 [MCP 接入说明](https://dataxapi.com/zh/mcp/?ref=gh-douyin-user-videos-export)。

## 常见问题

**导出抖音博主的作品要登录吗？** 不用。脚本用你的 DataXAPI Key 调接口，不需要抖音账号、Cookie 或浏览器。

**sec_uid 在哪？** 电脑上打开博主主页，地址栏 `douyin.com/user/` 后面 MS4w 开头的那一串就是；手里只有 App 分享文字的话直接粘贴，不用自己找。

**能导出全部作品吗？** 加 `--all` 一页页拉到最后，花费受 `--max-spend` 限制。

**能批量导出多个博主吗？** 能，命令后面给多个链接，或者用 `--file` 给一个列表，每个博主各存一个 CSV。

**作品下的评论怎么导出？** 用姊妹仓库 [douyin-comments-export](https://github.com/data-x-api/douyin-comments-export)，把这里导出的视频链接交给它。

## English

**How do I transcribe a Douyin creator's videos?** Provide a profile URL and add `--transcribe --limit 10 --max-spend 1`. Omit the limit to fetch all available posts within budget. Captions stay in the CSV. Spoken words go into individual Markdown files and a combined `all.md`. Rerun with the same folder to resume. Add `--refresh` to check for new posts after completion. The script reads live prices for lists and transcription.

```bash
git clone https://github.com/data-x-api/douyin-user-videos-export && cd douyin-user-videos-export
python3 dy_user_videos.py "https://www.douyin.com/user/<sec_uid>" --since 2026-11-01 --pages 50
```

Without a key it prints how many pages it would fetch, the most it could cost and where to get a key, without calling paid endpoints. [Try it in the browser, no install](https://dataxapi.com/tools/douyin-creator-videos-export/?ref=gh-douyin-user-videos-export) · [Get a key (free trial)](https://dataxapi.com/signin/?ref=gh-douyin-user-videos-export&button=gh-douyin-user-videos-export) · [Endpoint docs](https://dataxapi.com/apis/douyin/users/videos/list/?ref=gh-douyin-user-videos-export)

## 说明

- [DataXAPI](https://dataxapi.com/zh/?ref=gh-douyin-user-videos-export) 的示例项目，和抖音没有关系。只导出公开作品。
- 问题请开 issue 或写信到 support@dataxapi.com。MIT 许可。

## 中断后从哪一页接着导

```sh
python3 dy_user_videos.py "$PROFILE_URL" --pages 2 --max-spend 0.004 --out out/batch1 --resume
```

从第一次就加 `--resume`，中途停了用同一把 Key、同样的输入和目录再跑。已成功的页从本地读，按编号去重后重建 CSV。想继续取，调大页数或 `--max-spend`，它是整个目录累计的美元上限，包含未确认请求的预留。请求中断后 23 小时内沿用原请求标识。只导出列表时，游标失效请保留旧目录，另开目录从头取。转写模式下按提示在原目录重跑，重新读列表，旧逐字稿继续复用。目录里有原始页和游标，请保密，同一时间只跑一个进程。

把 `$PROFILE_URL` 换成博主主页完整链接。用作品链接起步还要预留查作者的费用。
