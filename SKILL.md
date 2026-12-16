---
name: boss-zhipin-deliver-local
slug: boss-zhipin-assistant-local
displayName: BOSS直聘自动化投递（本地版）
version: 26.12.02-local
description: BOSS直聘自动化投递技能。在已登录的 Chrome / Edge 上接管职位搜索与详情页，按你填写的求职方向、城市优先级与岗位画像逐条读取 JD 做判断，符合的自动投递并跟踪结果，结束时生成 HTML 投递汇总。支持两种跑法：交给 Agent 逐条语义决策（准），或用批量投递器并发跑量（快）。浏览器操作依赖 Kimi WebBridge（端口 10086），全程固定在本会话独立标签页并校验落点，任务结束自动清理标签页与中间文件。
summary: BOSS直聘自动化投递：按你的画像筛选岗位、读 JD、自动投递并留痕。支持 Agent 逐条决策与并发批量投递两种模式，本地运行不上传数据，结束自动清理。
metadata:
  version: "26.12.02-local"
---

# BOSS直聘自动化投递 Skill

把「刷职位 → 读 JD → 判断合不合适 → 投递 → 留痕」这一整套重复劳动交给脚本和 Agent，
你只填一份求职画像。

---

## 能做什么 / 不做什么

**能**
- 按关键词 × 城市采集职位卡片，存成候选池（`card_collector.py`）
- 卡片层先分层排序（一类优先 / 二类次之 / 教学岗兜底），把额度用在最想去的岗位上
- 逐条打开岗位详情页读 JD，按你的方向词、排除名单、经验门槛、招聘者活跃度判断
- 自动投递并确认结果（按钮变「继续沟通」或会话窗出现「已发送」才算成功）
- 多标签页并发投递（约 15-20 单/分），命中每日上限/风控/登录失效立即停机
- jobId 级去重 + 断点续传：中断重跑不会重复投同一家
- 结束时生成 `投递汇总.html`，含明细与统计
- 巡检未读消息：翻最近 N 天的未读，判出「HR 找过你但你没回」的重要消息
  （约面试/机试/谈薪/要简历），出一份带行动建议的报告（`chat_unread.py`）
- 给最近两天回复过的 Boss 补发最新附件简历（`chat_resume.py`）
- 收尾清理：关闭自己开的标签页、删中间文件，不让浏览器越用越卡

**不**
- 不绕过验证码/风控，遇到就停，需要你人工处理
- 不自动填简历、不改账号资料、**不代表你回复 HR**（未读巡检只出报告，一个字都不发）
- 不上传任何数据，不联网下载适配数据，全程在你本机跑

---

## 每日标准流程（四件事，顺序别反）

每天固定跑这四件，顺序是有讲究的：

```bash
# ⓪ 先巡检未读，别让上周约面试的 HR 在未读里躺着（只出报告，不回复）
python scripts/chat_unread.py --days 7

# ① 搜罗好岗位：先看池子见底没，不够就补采
python scripts/batch_deliver.py --dry-run --limit 600     # 看「一类·最匹配」有多少
#    一类够覆盖今天目标 → 直接进 ②；不够 → 补采（见下方「补采三批」）

# ② 把当天 150 份招呼打完
python scripts/batch_deliver.py --limit 150 --workers 3

# ③ 给最近两天回复过的 Boss 补发最新简历
python scripts/chat_resume.py --dry-run    # 先看名单
python scripts/chat_resume.py              # 实发（默认 2 天窗口）
```

**为什么是这个顺序**

0. 巡检放最前：它要读「未读」栏的原始状态，一旦后面几个脚本把会话点开过，
   红标就没了。先巡检、后投递，两者互不干扰（巡检只读不写消息）。
1. 补采放最前，池子才是当天的、没被别人挑剩的岗；昨天剩下的存量一类往往只剩个位数。
2. 招呼打完再补发简历。先投后发，当天的回复才能在 ③ 里一次性覆盖到，
   不会出现「刚发完简历、下午又有人回话」的漏网。
3. ③ 默认只看两天，跑一次就把昨天+今天的新回复全清掉，明天再跑自动接上。

**补采三批（一类不够时才做，做就按这个顺序）**

```bash
python scripts/api_collector.py --group core --max-pages 5                 # 通勤圈 5 城
python scripts/api_collector.py --cities "武汉,鄂州,黄冈,黄石" \
       --keywords "C++开发,C++工程师,校招C++" --max-pages 5                  # 已采过的城跳过
python scripts/api_collector.py --cities "成都,重庆,深圳,广州,杭州" \
       --keywords "C++开发,C++工程师,校招C++" --max-pages 4                  # 发达城市带
```

**见底判据**：新增上千条、但「一类·最匹配」只涨个位数 → 别再加采了，
直接进 ② 用二类补齐。硬投二类也比空转强。

**两个坑**：`--group secondary` 是 30 个城，跑 20 分钟还翻倍风控，拆成 `--cities`
精选 8-11 个城；`--max-pages` 超过 6 基本是重复劳动，风控暂停也会变多。

---

## 环境要求

| 项 | 要求 |
|---|---|
| 浏览器 | Chrome 或 Edge，已登录你自己的 BOSS直聘账号 |
| Kimi WebBridge | 本地端口 10086 的守护进程（浏览器扩展的本地 Agent 模式） |
| Python | 3.9+（脚本以标准库为主，仅 `certifi` 一个外部依赖） |
| 网络 | 运行脚本本身不联网；浏览器访问 BOSS 需要 |

---

## 安装（3 步）

```bash
git clone https://github.com/haojiubudaqiu/boss-zhipin-auto-deliver.git
cd boss-zhipin-auto-deliver
pip install -r requirements.txt
```

1. 把整个目录放进 Agent 的技能目录（WorkBuddy 为 `~/.workbuddy/skills/`），
   或任意位置直接用 `python scripts/...` 跑。
2. 生成配置：`cp user_profile.example.json user_profile.json`，按自己情况改。
3. 启动 Kimi WebBridge、浏览器登录 BOSS，跑自检：

```bash
python scripts/env_check.py
```

---

## 配置：user_profile.json

它是**唯一**的用户数据源，串行流程和批量投递器都读它。只填必改项也能跑。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `target_city` / `city_code` | string | ✅ | 目标城市及城市码（全国 = `100010000`） |
| `search_keywords` | string[] | ✅ | 搜索关键词，**顺序即权重** |
| `daily_target` | number | ✅ | 每日投递目标，批量投递器默认取它当 `--budget` |
| `cities` | object[] | 推荐 | 多城市：`{"name","code","priority"}`，priority=1 最优先 |
| `min_salary_k` | number | | 月薪下限（K），0 = 不限 |
| `prefer` / `avoid` | string[] | | 偏好 / 排除方向词，给 Agent 语义判断参考 |
| `domain_description` | string | 推荐 | 目标领域描述，比关键词更准 |
| `prefer_no_big_company` | boolean | | 排除大厂（启用内置名单） |
| `prefer_no_headhunter` | boolean | | 排除外包/人力派遣/猎头（启用内置名单） |
| `anon_company_forbidden` | boolean | | 排除「某大型公司」这类匿名岗 |
| `boss_activity` | object | | 活跃度过滤，见下 |
| `selection` | object | 推荐 | **分层规则**：方向词、排除名单、资深门槛、城市优先级。见「选岗分层」 |
| `delivery` | object | | 批量投递默认参数：`workers` / `click_gap_seconds` / `max_activity_days` |

**最小可用配置**：`target_city`、`city_code`、`search_keywords`、`daily_target`、
`selection.primary_keywords`（你的技术栈/方向词）。其余留默认。

**活跃度过滤**：

```json
"boss_activity": {"enabled": true, "max_inactive_days": 7, "hard_filter": true}
```

`max_inactive_days` 天内没上线的招聘者不投；`hard_filter=false` 只标注不拦截；
解析不到活跃度时一律放行，不会误杀。

**城市码**：打开 zhipin.com 切到目标城市，地址栏 `?city=101040100` 里的数字。
内置表见 `scripts/city_codes.json`，缺的补进 `<state-dir>/city_codes.json`。

---

## 两种跑法

### A. 交给 Agent：逐条语义判断（准，慢）

适合岗位少、需要读懂 JD 细节（比如"这个岗位是不是真研发"）的场景。
对 Agent 说一句「按我的画像开始投递」，它按下面的顺序跑：

```bash
python scripts/serial_loop.py --step init              # 自检 + 打开职位页
python scripts/serial_loop.py --step next-batch        # 加载一批岗位
python scripts/serial_loop.py --step build-queue       # 生成与页面同序的队列（规则层初筛）
python scripts/serial_loop.py --step read --index N    # 读第 N 条 JD
python scripts/serial_loop.py --step decide --index N  # 投或不投（AI 决策）
python scripts/serial_loop.py --step evolve            # 换关键词继续
python scripts/serial_loop.py --step finish            # 生成投递汇总.html
```

查看进度：`python scripts/serial_loop.py --step status`
（`status` 与汇总页同一统计口径，见 `scripts/stats_core.py`。）

> 运行期**严禁**切换/刷新/导航/切标签页，否则列表重排会导致读错岗位。

### B. 脚本批量：并发跑量（快，规则判断）

适合"今天要把 100-150 个沟通额度用满"。三步：

```bash
# 1) 采集候选。优先用接口通道：30 条/页、能翻页，比抓 DOM 快十倍
python scripts/api_collector.py --group core,secondary,tertiary --keywords "C++" --max-pages 3

# 2) 先看会投哪些，不打开浏览器、不投递（第一次务必先跑这个）
python scripts/batch_deliver.py --dry-run

# 3) 正式投：目标 150 单，3 个并发
python scripts/batch_deliver.py --budget 150 --workers 3
```

#### 每日必做：先补采，再投递

投递不是从昨天剩下的池子里继续挑。**每天开工的第一件事一定是补采**，否则一类岗
会在两三天内被投空，结果是"想投本地却全是外地岗"——这不是排序策略的问题，是池子里
本地岗真的没了。

固定动作，按顺序跑三批（一批比一批往外扩）：

```bash
# 1) 通勤圈（画像里 priority=1 的城市）：本地机会的主来源
python scripts/api_collector.py --group core --max-pages 4 --per-city-stop 90

# 2) 次优先区：**别用 --group secondary**。画像里 secondary 有 30 个城市（含乐山/巴中/广元
#    这类小城），全跑一遍 20 分钟起步、风控概率翻倍，而这些城出 C++ 岗本来就没几条。
#    改成 --cities 精选 6-8 个大城，同样的新增、四分之一的耗时。
python scripts/api_collector.py --cities "成都,重庆,绵阳,宜昌,襄阳,荆州" --max-pages 3 --per-city-stop 70

# 3) 发达城市带，挑昨天没采完/没采过的城市补
python scripts/api_collector.py --cities "广州,苏州,南京,西安,成都,重庆,长沙,合肥" --max-pages 2 --per-city-stop 60
```

补完看分层，再决定投不投：

```bash
python scripts/batch_deliver.py --dry-run --limit 600    # 打印分层、城市分布、前 40 条
```

判据：**一类（最匹配）够不够覆盖今天的目标**。一类不足目标数时，说明 C++ 对口岗
已经投得差不多了，此时应该继续补采而不是硬投二类——二类多是"方向对但要求 1-3 年"，
回复率明显低。

**C++ 词投空了就换方向词**。连续投几天后，`C++开发/C++/C++工程师` 这几个词会把
池子挖干（同一批岗反复出现、新增趋近 0），但岗位并没有真的投完——只是搜索词覆盖不到。
这时换 C++ 的典型方向词，往往还能挖出一批全新的一类岗：

```bash
# 本地 + 川渝，用方向词重挖一遍
python scripts/api_collector.py --cities "武汉,重庆,成都,绵阳" --keywords "C语言,嵌入式,Qt,上位机" --max-pages 2 --per-city-stop 40

# 重点城市同样处理
python scripts/api_collector.py --cities "武汉,重庆,成都,西安,长沙,合肥,南京,广州" --keywords "嵌入式,Qt,上位机" --max-pages 2 --per-city-stop 50
```

实测效果：某天 `--group core` 用默认词只新增 128 条（本地见底），换成方向词后
武汉/成都/重庆/绵阳 4 城又挖出 195 条，随后 8 城再挖 558 条，一类岗从 13 条回到 51 条。

**方向词的收益会递减，按这个顺序换**（每轮换一批，前面挖干了再往后走）：

| 顺序 | 词 | 说明 |
|---|---|---|
| 1 | `C++开发`、`C++`、`C++工程师`、`C++后端` | 最主流，最先挖干 |
| 2 | `C语言`、`嵌入式`、`Qt`、`上位机` | 泛 C++ 方向，量大 |
| 3 | `音视频`、`驱动开发`、`协议开发`、`Linux C++`、`MFC`、`C++客户端` | 细分方向，挖出的一类岗薪资普遍更高 |
| 4 | `内核`、`RTOS`、`BSP`、`固件`、`CAD`、`图形`、`引擎`、`编解码`、`量化`、`游戏开发` | 最后一层，量少但几乎全是高薪 C/C++ 岗 |
| 5 | `校招C++`、`实习C++`、`应届C++`、`C++实习` | **不是技术方向词，是人群词**：直击应届/实习岗，前面几批挖干后唯一还能补出一类的路 |

**第 5 批（人群词）为什么有效**：前 4 批都是"技术方向"，命中的多是社招岗（经验 1-3 年），
过完应届/经验过滤大部分被判 `None`、进不了一类。而 `校招C++`/`实习C++` 这类词标题里自带
人群限定，采回来的几乎全是应届岗。实测核心圈 + 川渝 9 城 +566（黄冈 84 / 成都 81 / 孝感 81 /
绵阳 75 / 黄石 71 / 武汉 68 / 鄂州 51 / 重庆 47），一类从 108 → 116。涨幅不大但**纯增量**，
因为前面所有方向词都碰不到这批岗。

人群词也要换着组合用，第二组实测同样能挖：
`27届C++`/`26届C++`/`校招C++`/`C++校招`/`应届C++`（核心圈 5 城 +486，黄石 128 / 黄冈 112 /
鄂州 106 / 武汉 76 / 孝感 64）；`校园招聘C++`/`C++实习生`/`校招生`/`C++开发实习`（11 城 +578）。

**但人群词到第二天也会见底**：某天累计 +1700 条新岗，一类只从 116 → 122（**+6**）。
这时不要继续补采了——一类岗是真的投完了，继续跑只是把池子撑大、风控概率上升。
判据很硬：**新增 1000 条以上、一类涨幅个位数，就该直接开投**，缺口用二类补。

**更硬的见底信号（连续两天两个号都投满之后）**：池子里的「应届 + C++ + 未投过」
岗位会被挖穿，此时任何词表都救不回来。实测 12-11：连跑三轮（本地核心圈、
人群词 25/28届+秋招春招、细分方向词仿真/STM32/流媒体）+1320 条新岗，
一类只从 4 → 13（**+9**），单轮最低 +1。这时唯一正确的动作是**开投**，
用二类（方向对、带 1-3 年门槛）补满额度——再多轮采只在同一个池子里打转。

**开投前顺手排掉另一个号的昨日台账**。两个号共用候选池时，A 号昨天打过的 HR
今天 B 号很可能再打一遍（实测 172 条昨日单 100% 还在 B 池里、且 B 从未投过）。
用 `--exclude-ledger <另一号>/a1_yesterday.jsonl`，比排除「全部历史」温和得多
（全排除会让一类直接见底）。

**池子挖穿之后别指望「回收老岗位」**。用户口径之一是「投过但 HR 还活跃、还在招的
岗位，可以再打一次招呼」，所以实现了 `--recycle-days N`：把本账号 N 天以前
**投成功**的岗位重新纳入候选（skip 不回收）。**但实测基本无效，别默认开。**

12-11 账号1 实测：`--recycle-days 7` 回收 435 个老岗位，一类 117 → 204（+87），
看着很漂亮。实际投出去才知道——**这批老岗位 12 个全部记 skip，原因清一色
「已沟通过（继续沟通）」，新采集的岗 12 个里 0 个 skip**。

原因是平台的硬机制：**一个 jobId 一旦发过招呼，详情页按钮就永久变成
「继续沟通」，再也发不出第二次招呼**。BOSS 上"岗位重发"会生成新 jobId，
那种情况新 jobId 本来就在采集池里，根本不需要回收。所以
「很早以前投过的再打招呼」这件事在平台层面做不到（只能进聊天窗发消息，
那是聊天不是投递，`chat_resume.py` 的范畴）。

结论：`--recycle-days` 只作为诊断工具保留，默认 0。池子挖穿就老实承认，
用二类补额度，或者按 SKILL 里另外两条路走（放宽薪资下限、换搜索维度）。

**反向教训：纯工程方向词（`CUDA`/`DSP`/`汽车电子`/`工业控制`/`电机`/`芯片`/`传感器`）
在本地+川渝 +551 条，一类只 +3**。这批词命中率高的是制造业社招岗（汽车电子、工业控制多为
3-5 年），应届过滤后全部进 `None`。要补应届一类岗，方向词不如人群词——**"是什么人"比
"干什么活"更决定它是不是一类**。

实测第 4 批的效果：本地 5 城 +382、川渝+中部 6 城 +517、发达城市带 8 城 +651，
`RTOS`/`BSP`/`内核` 每城能出 70-88 条新增。这批词挖出来的是深信服/字节/荣耀/MiniMax
的内核、驱动、BSP 岗，薪资 30-65K，是前几批词覆盖不到的。

> 注意 `--per-city-stop` 是"本城新增达标就换下一城"，所以每城通常只跑得完前两三个词。
> 想跑全词就把 `--per-city-stop` 调大，但请求数会成倍增加，风控概率也随之上升。

> 经验值：风控大约每 2-3 页触发一次（`code=37`），脚本会自动重建会话并停 25 秒，
> 属正常现象；连续失败的个别城市（常见于小城市）放弃即可，不必重试。
> 若连续多城全失败，说明风控在累积，`navigate` 重开一次搜索页并停 40-60 秒再继续。
```

**两个采集器怎么选**

| | `api_collector.py` | `card_collector.py` |
|---|---|---|
| 通道 | 搜索接口 `joblist.json` | 抓页面 DOM |
| 速度 | 30 条/页，一城几百条 | 一屏 15 条，翻页/滚动都无效 |
| 额外字段 | `skills`（技术栈）、`proxyJob`、招聘者活跃度 | 无 |
| 风控 | 请求密集会返回 `code=37`，脚本会自动重建会话并退避 | 基本不触发 |
| 建议 | **默认用它** | 接口被限流时的备选 |

接口通道会自带 `skills` 字段，选岗时能直接看技术栈——标题写「后端开发」看不出语言，
`skills` 里列着 `c++` 就说明是对口岗，这比只看标题准得多。

`--group` 按画像里 `cities` 的 `priority` 取城市：`core`（通勤圈）、`secondary`（川渝+省内）、
`tertiary`（北上广深杭苏等发达城市带），可逗号多选或写 `all`。

常用参数：

| 参数 | 默认 | 说明 |
|---|---|---|
| `--budget` | `daily_target` | 本轮目标成功数，达到即停 |
| `--workers` | 3 | 并发标签页数；2-3 稳，4 以上风控概率明显上升 |
| `--tier3-max` | 0 | 兜底档（教学/培训）最多投几单，0 = 不限 |
| `--max-activity-days` | 画像 | 招聘者超过多少天不活跃就跳过，0 = 不限 |
| `--min-salary-k` | 画像 | 薪资上限低于该值（K）直接跳过，面议保留。画像 `min_salary_k` 优先 |
| `--no-balance` | 关 | 关闭同档内的城市轮转（默认开：本地与外地交替出场，外地岗位不会被本地挤掉） |
| `--minutes` | 0 | 时间上限，到点收尾 |
| `--state-dir` | `~/.boss_zhipin_deliver` | 候选池、台账、进度都放这里 |
| `--exclude-ledger` | 空 | 额外排除的台账（逗号分隔）。多账号共用候选池时指向另一账号的 `deliver_ledger.jsonl`，避免两个号投同一个 HR |
| `--recycle-days` | 0 | 把本账号 N 天以前投**成功**的岗位重新纳入候选。**实测无效**（老 jobId 按钮恒为「继续沟通」，12/12 记 skip），仅作诊断用 |
| `--dry-run` | 关 | 只做卡片层筛选排序并打印清单 |
| `--keep-tabs` | 关 | 默认结束后关闭本轮标签页 |
| `--skip-unknown-activity` | 关 | 严格模式：详情页读不出活跃度的岗也跳过（只投确认活跃的），候选量会明显变少 |

#### 投递质量三原则（跑量之外必须守的底线）

只要目标是"投得准"而不只是"投满"，这三条必须同时打开，否则一天的名额会被垃圾岗吃掉：

| 项 | 设置 | 不设会怎样 |
|---|---|---|
| 薪资下限 | 画像 `min_salary_k` ≥ 8 | 会投到 1-6K 实习、4-8K「音视频调试安装」这类岗，占名额还没意义 |
| 排除词 | `算法部署`/`雷达`/`毫米波`/`imu`/`调试安装`/`嵌入式测试` | 「毫米波雷达算法工程师」「AI算法部署」会被判进二类并被投——高薪但方向完全不对口 |
| 活跃度 | `--max-activity-days 3` | 默认 7 天会放进「半年前活跃」的僵尸岗，打开详情页就失败 |

实测对比（同一天、同一个池子）：
- 宽松（min 6K、活跃度 7 天、无算法排除）：56 单里混进 8 条 <10K 和 8 条算法岗，薪资中位 22K
- 收紧（min 8K、活跃度 3 天、加排除词）：**薪资上限中位 30K、本地占比 34%**，无低薪岗

代价要说清楚：`min_salary_k` 从 6 提到 8，一类岗会从 95 条掉到 30 条——掉的主要是 6-8K 的
应届岗。**这是有意的取舍**：宁可一类少一点、用二类里的中高薪岗补，也不拿名额去投压价岗。
`--skip-unknown-activity` 更要谨慎，它会把大量校招岗一起砍掉（校招岗常无活跃度标记），
一般只在"名额够、只想投活人"时才开。

状态目录里的文件：

```
cand_pool.json          候选池（采集器写，投递器读）
deliver_ledger.jsonl    每单一行：jobId / 分层 / 判定 / 状态 / 原因 / 时间
stream_progress.json    成功台账（与串行流程共用，finish 用它出汇总页）
city_codes.json         自补的城市码（可选）
```

**多账号**：一个账号一个 `--state-dir`（如 `~/.boss_zhipin_deliver/acc2`），台账、候选池、
进度各自独立；候选池可以复制过去共用，台账绝不能共用，否则会互相把岗位当"已投"跳过。

**怎么确认当前登的是哪个号**（两个号实名相同，`ka-uid` 切换后也不变）：

❌ **不要用详情页按钮判断**。`继续沟通` 是 **HR 级**状态，不是岗位级——投过同公司的另一个岗、
同一位 HR 的另一个职位，都会显示「继续沟通」。再加上 BOSS 常重建岗位导致旧 `jobId` 打不开
（按钮 `NONE`），实测会出现"仅A1投过的显示立即沟通、仅A2投过的也显示立即沟通"这种自相矛盾。

✅ **看聊天列表的时间线**：打开 `https://www.zhipin.com/web/geek/chat`。

- 如果这个号今天投过 100+ 单，列表顶部一定有**今天几小时前的成批新招呼**
- 如果顶部是「昨天」、今天只有零星的回复消息，说明这个号今天还没投

判据是"今天有没有新招呼"，而不是"某条岗位的按钮文案"——前者是账号级事实，后者会被 HR 级
状态和岗位重建污染。配合 `acc2/deliver_ledger.jsonl` 的最新时间戳一起看，基本不会错。

**当天开工的最省力顺序**（两个号同一天都要投时）：

1. 先看另一个号今天补采过没有。补过就把它池子里今天新增的部分（`collected_at` 落在今天的）
   去重追加进自己的池，**省掉一整轮采集**。实测合并 2713 条增量后 acc2 池 7405 → 10118。
   12-16 账号1 隔了 4 天再开工：账号2 这 4 天采的都没给账号1 用过，直接并账号1 缺的全部
   11,938 条（12-12 397 / 12-14 4021 / 12-15 3496 / 12-16 4024），池 18,746 → 30,684，
   **一条没重采**，dry-run 一类从 4（全排历史）回到 249（只排账号2 今日台账），实发 148 单里一类 93 占 63%。
2. 用另一号的**今日台账**做 `--exclude-ledger`（用全部历史会让一类岗直接见底）。
3. 再补自己的一批新词（挑对方今天没用过的词），dry-run 看分层，然后开投。
4. 两个号都投完、都触发 `comm_limit` 才是正常收尾——单号 150 是平台硬上限。

两个账号共用同一个候选池时，**必须让它们互相避让**，否则都从池子头部开始投，
前 150 单会有六成以上重合——同一个 HR 被两个账号各打一次招呼，既浪费名额又容易被投诉。
用 `--exclude-ledger` 指向另一账号的台账即可：

```bash
# 账号1 投递时，跳过账号2 今天已经投过的岗位
python scripts/batch_deliver.py --budget 150 --workers 3 \
  --exclude-ledger ~/.boss_zhipin_deliver/acc2/today_ledger.jsonl
```

只排除"今天"而不是全部历史更实用：历史重合既成事实，全排除会让一类岗直接见底
（实测某天一类 248 条里 237 条是另一账号历史投过的）。生成当日子集：

```bash
python - <<'PY'
import json, datetime
t0 = datetime.datetime.now().replace(hour=0, minute=0, second=0).timestamp()
src, out = 'acc2/deliver_ledger.jsonl', 'acc2/today_ledger.jsonl'
n = 0
with open(out, 'w', encoding='utf-8') as f:
    for line in open(src, encoding='utf-8'):
        try: d = json.loads(line)
        except Exception: continue
        if (d.get('ts') or 0) >= t0 and d.get('status') in ('success', 'skip'):
            f.write(json.dumps(d, ensure_ascii=False) + '\n'); n += 1
print('写出', n, '条')
PY
```

切换账号后**必须先确认身份再投**，否则会把额度浪费在已经投过的岗位上：

- 页面右上角的名字往往两个号一样（同一个人两个账号），不能靠名字判断。
- `localStorage` 的 `ka-uid` **不能**用来判定账号——实测同一浏览器切换账号后它并不变化，
  只是个浏览器级标识。可以作为"同一环境"的参考，不能当账号指纹。
- 可靠做法：找一个「账号 A 投成功、账号 B 从未成功」的岗位开详情页。
  显示「继续沟通」= 当前是 A，显示「立即沟通」= 当前是 B。
  **注意**：两本台账岗位高度重合时（都从同一个池子头部开始投），这个判据会互相矛盾，
  必须多测 3-5 条取多数，别只看一条就下结论。

退出码：`0` 正常｜`2` 没候选或配置缺失｜`3` 浏览器扩展连不上。

---

## 补采怎么选维度（12-14 实测，直接照这个来）

池子见底时，三种打法的**一类转化率差 4 倍**（同一天同一账号实测）：

| 打法 | 采回条数 | 换出一类 | 转化率 | 结论 |
|---|---|---|---|---|
| 老城市换关键词（Qt/Linux后台/服务端/C++后端） | 537 | +12 | 1.2% | 边际极低，别当主力 |
| 川渝+省内换词 | 2549 | +12 | 0.5% | 最差，纯堆量 |
| **没覆盖过的新城市（每城 2 页）** | 948 | +47 | **5.0%** | 唯一真正涨一类的打法 |

所以顺序是：**先扩城市，再考虑换词**。城市名单这样挑——看池子的城市分布，
挑「C++ 岗多但池里条数少」的强二线（12-14 实测好用的：无锡、宁波、福州、南昌、
大连、嘉兴、沈阳、济南、温州、常州、中山、天津，每批 6 城 × 2 页 ≈ 6 分钟）。

**两天连续实测（12-15 / 12-16）**：新城市打法在「一类见底」时一直有效，但转化率随
批次递减——12-15 采 24 城 +3496 条 → 一类 5→101（2.7%）；12-16 采 30 城 +4024 条 →
一类 5→104（2.5%）。当天逐批转化差得也多（12-16：江浙 4.8% → 粤闽赣 1.4% → 鲁冀豫
3.6% → 湘赣陕 1.1% → 冀晋黑蒙 1.1%），**先采富裕省份的强二线，靠后的三线城只是凑数**。
按 2.5% 估算：一类要凑到 ~100 需补采 ~4000 条（约 5 批 × 6 城 × 2 页，总耗时 ~30 分钟）。

**「一类」是标题层，别当实投数**：`--dry-run` 的一类只按岗位名/画像匹配，真正投递时
还会开详情页复筛——JD 里没写 C++ 的（「AI 驱动全栈」「单片机软件」）会被 `JD 未提目标方向`
拒掉，超 7 天不活跃的也拒。12-15 实测：补采后一类 101 条，实投只吃到 36 条一类（其余
63 条是 JD 复筛拒、5 条已沟通过）；12-16 一类 104 → 实投 30。**复筛会砍掉约 7 成，
一类 ≥ 100 基本能保证当天 150 单里 ~30 单是一类，再多补也只是二类变多**。

**采集中途卡死是常态**：一批跑超过 10 分钟、或者池子文件 8 分钟没更新、
`list_tabs` 返回 0 个标签页，就说明会话被风控打断后没重建起来——直接停掉这一批，
重跑同样命令（已采的都已落池，不会重复）。所以**每批别超过 6 城 × 2 页**，
一批 35 分钟那种跑到一半必崩。

## 选岗分层（优中选优，不做一刀切）

限制不是"卡死"也不是"全放"，而是排优先级。`scripts/job_tier.py` 把候选分三档，
投递按档位顺序消耗：

| 档位 | 含义 | 处理 |
|---|---|---|
| 一类 | 标题写了目标方向（C++/C语言）；或标题属**强 C++ 方向**（嵌入式/内核/驱动/RTOS/BSP/Qt/CAD…）；或标题属一般软件方向且 `skills` 含 c++。以上均要求经验不限/应届 | 最先投 |
| 二类 | 目标方向但带 1-3 / 3-5 年门槛，或技术栈对口的泛开发岗 | 一类投完再投 |
| 三类 | 教学/培训类（默认要求「编程/计算机」相关） | **只在还差量时用**，可用 `--tier3-max` 设配额 |
| 排除 | 销售客服行政、匿名/外包/大厂、硕博门槛、超年限资深岗、跑题学科教学、时薪兼职 | 永不投递 |

**一类为什么不能只看 `skills`**

`skills` 是岗位技术栈，很多非 C++ 岗也会把它列上（NLP 算法、视觉算法、安卓 App、
AI 应用工程师几乎都写 c++）。早期版本只要 `skills` 命中就算一类，结果这些岗排在队首，
把真正的 C++ 岗挤到后面。

**只看 `skills` 又会漏掉校招岗**：BOSS 只在社招岗上填技术栈，校招岗的 `skills`
大量为空。实测「2027校招-嵌入式工程师」「游戏服务端开发工程师【2027届校招】」
`skills` 都是 `[]`，结果被判成二类，排到了队尾——而它们恰恰是最该投的应届岗。

现在的判定是三档，按凭据强度排：

1. **标题直接写 C++/C语言** → 一类（最硬凭据）
2. **标题命中强方向词** → 一类，不看 `skills`。这些方向 BOSS 上几乎只招 C/C++：
   `嵌入式 单片机 固件 内核 驱动 RTOS BSP 上位机 Qt MFC 音视频 编解码 流媒体 CAD GIS 图形 渲染 几何 编译器 虚拟机`
3. **标题命中一般软件方向词 + `skills` 含 c++** → 一类。一般方向词指
   `软件 后端 服务端 客户端 底层 SDK 协议 Linux Windows 程序开发`——这几个方向
   可能是 Java/Go，必须有 `skills` 佐证
4. 其余只靠 `skills` 命中的 → 二类

刻意把「算法」从方向词里剔除了：算法岗几乎都带 c++，但它们不是 C++ 开发岗。

实测效果：补上强方向词后，同一份候选池里一类从 45 条涨到 194 条，
前 150 单从「全是外地泛 C++」变成「深信服/字节/荣耀/MiniMax 的内核、驱动、BSP 校招岗」，
薪资上限中位数从 15K 涨到 28K。

**档位内怎么排**

```
档位 > 是否校招/实习 > 城市等级 > 薪资倒序
```

- **档位最硬**：岗位方向匹配永远比城市重要，外地对口岗排在本地泛开发岗前面。
- **校招/实习加分**：标题含「校招/秋招/2027届/应届/实习」的优先——对在校生和应届生，
  这类岗位的回复率远高于「经验不限」的社招岗。
- **城市只是排序微调**：四级 `core`（通勤圈）> `secondary`（川渝+省内）> `tertiary`
  （北上广深杭苏等发达城市带）> 其他。**同一档位内按城市组轮转取样**，不是本地投完
  才轮到外地——否则本地候选动辄上千条，150 单会被本地全部吃掉，发达地区的 C++ 岗
  一条都轮不到。

规则只有一份来源：`scripts/selection.py`（默认值）+ `user_profile.json` 的
`selection` 段（你的个性化）。换行业只改配置，不动代码。

```json
"selection": {
  "primary_keywords": ["c++", "c语言", "c/c++"],
  "software_title_keywords": ["软件", "嵌入式", "上位机", "qt", "驱动", "linux"],
  "other_lang_keywords": ["java", "python", "前端", "vue"],
  "skip_direction_keywords": ["硬件", "机械设计", "unity", "catia", "房地产"],
  "exclude_experience_over": 5,
  "teach_subject_keywords": ["编程", "计算机", "python"],
  "teach_city_allow": ["黄冈", "鄂州", "武汉"],
  "city_priority": {
    "core": ["黄冈", "鄂州", "武汉", "黄石", "孝感"],
    "secondary": ["重庆", "成都", "绵阳", "宜昌", "襄阳"],
    "tertiary": ["深圳", "上海", "北京", "广州", "杭州", "苏州", "南京", "东莞", "惠州"]
  }
}
```

`city_priority` 只影响**同档位内的排序**，不会把外地岗位排除掉。`tertiary` 是
「发达城市带」：C++ 岗位密度最高、校招名额最多，漏掉这一档是最常见的失误。

四个容易踩的点：

- `software_title_keywords`：**必须再命中一个软件方向词才算对口**。光有「工程师/开发/研发」
  不够——硬件工程师、工艺工程师、地产开发经理都带这些字，旧版会把它们当一类投出去。
- `other_lang_keywords`：标题写死 Java/前端、又没有目标方向词的，直接排除，省一次点击。
- `teach_city_allow`：兜底教学岗的城市白名单（留空=不限）。想让教学岗只投家门口，
  填几个城市就行，不会为了凑量把外地培训机构都投一遍。
- `software_title_keywords` 里**不要放「开发工程师/研发工程师」这种泛词**：机械研发、
  工艺研发都带它，等于把方向检查绕过去了。只放真正的技术栈词（qt/mfc/嵌入式/上位机/驱动）。

为什么这样分：1-3 年经验、编程老师这类岗位不是不能投，而是"排后面"。硬卡会把
候选池砍到个位数，完全不卡又会把教学岗投在开发岗前面。

自查一份候选池的分层效果：

```bash
python scripts/job_tier.py cand_pool.json          # 人读
python scripts/job_tier.py cand_pool.json --json   # 机器读
python scripts/selection.py                        # 看当前生效的规则摘要
```

---

## 投递通道（2026-12 改版后）

新版搜索结果页（`/web/geek/jobs`）卡片内嵌详情的「立即沟通」是**装饰性按钮**
（常驻 `is-disabled`），在列表页点击不会发请求。所以投递一律走**详情页通道**
`scripts/detail_deliver.py`：单开标签页打开 `/job_detail/<jobId>.html` → 点
`.btn-startchat` → 轮询确认「继续沟通」/「已发送」。

- 账号开了自动打招呼时，点击即发送；没开时脚本会点弹窗里的「发送」，**不写死招呼语**。
- 按钮为「继续沟通」= 之前投过，直接跳过，不重复打扰。
- 单跑一单排查问题：

```bash
python scripts/detail_deliver.py --job-id <jobId> --dry-run   # 只读检查按钮状态
python scripts/detail_deliver.py --job-id <jobId>             # 真投一次
```

---

## 给「回复过我们」的 Boss 补发附件简历（`chat_resume.py`）

打招呼发出去之后，很多 Boss 会回话（感兴趣、已读、拒绝、不合适都算）。这一步
把**最近 N 天**回复过的会话全翻一遍，给每一家补发一份**最新**的附件简历。

口径（用户定的，别改）：

- **默认只看最近 2 天**（昨天 + 今天）。`--days N` 可调，更早的不打扰
- 对方回过话就发；但**对方已明确拒绝的默认跳过**（`--include-rejected` 可回退老口径）。
  早期口径是「已拒绝也发」，12-14 实测：26 条待发里 19 条是「不太合适」「不符合我们
  当前项目的需求」这类婉拒，给拒绝你的人补简历既没用又难看，而且婉拒话术里几乎一定
  带「简历/经验/岗位」，放在技术词判断之后必漏——所以 `REJECT_MSG` 这一层要放在最前面
- 已经发过简历的会话跳过，不重复骚扰
- 我方最后一条还挂着 `[送达]/[已读]`、对方根本没回的，跳过
- **跟 C++ 开发完全不相干的岗位不发**：教培（教育/培训/学院/学校/学堂）、
  人力中介（人力/劳务/人才服务）、直播传媒（传媒/互娱/文化传播）、
  房产中介（置业/地产/经纪）、零售物流（快递/生鲜/超市/门店）；
  以及消息里明确推的是普工、销售、主播、客服、运营、带货、店员这类岗

### 过滤层顺序（`industry_skip` 从上到下，顺序错了必漏）

1. `EXCLUDE_ROLE` 教培身份
2. `REJECT_MSG` 明确拒绝/婉拒（`skip_rejected` 开时）——婉拒话术必带「简历/经验/岗位」，
   必须排在技术词之前。12-16 补的变体：`匹配度不是很高`、`匹配度较低`、`同行业经验`、
   `需要同行业`、`还没有实习生`、`没有实习生`、`不招实习生`、`后续有开放再联系`
3. `PROCESS_MSG` 流程回执——12-16 补：`收到您的简历了`、`收到您的附件简历`、
   `收到您的简历`、`收到简历了`、`简历已投递`
4. `ASK_HOLD_MSG` **对方在提问/确认流程**（上机考试 / 在线笔试 / 是否接受 / 能否接受 /
   是否考虑 / 到岗时间 / 毕业时间 / 是否方便）→ 跳过并标「对方在提问，需你手动回复」。
   这不是「要简历」，自动发简历答非所问（12-16 实测：科锐国际「这个职位需要上机考试，可以吗」）
5. `HARD_SKIP_MSG` 硬排除（教培/招工/司机/催收…）
6. `EXCLUDE_CO` / `EXCLUDE_MSG`——**匹配前先 `.lower()`**（12-16 踩过：`"android" in msg`
   拦不住首字母大写的 `Android`，元时空「Android 应用工程师」溜进待发）；12-16 补 android/ios
7. `JOB_TALK` 兜底

12-16 账号1 实测：dry-run 头一轮 10 条里 6 条不该发（3 婉拒 + 1 回执 + 1 提问 + 1 Android 岗），
补齐上面几层后剩 4 条全对。**每轮先 dry-run 逐条看一遍名单再实发**，这一步不能省。

```bash
python scripts/chat_resume.py --dry-run          # 只列名单（采集约 20s）
python scripts/chat_resume.py --limit 5          # 小批量，确认没问题再放量
python scripts/chat_resume.py                    # 全量（默认 2 天窗口）
python scripts/chat_resume.py --days 3           # 放宽到 3 天
python scripts/chat_resume.py --state-dir ~/.boss_zhipin_deliver/acc2   # 二号账号
```

台账写 `resume_ledger.jsonl`，**只记 success / skip**，failed 下一轮自动重试。
台账键 = `姓名|公司名前8字`（列表里的公司名常被截成「成都振芯科技股份...」，
不归一化会把同一家当新目标重发一遍）。跑完自动生成
`补发简历汇总-<月日-时分>.html`，按「已发出 / 跳过 / 失败」分三张表。

### 实测节奏

单个会话 **1.3-2.7 秒**（搜索定位 0.9s + 读记录 0.2s + 开弹窗 0.5s + 发送确认 1.5s），
整列会话（1130 条）扫一遍 19-34 秒。14 个待发跑完不到 40 秒。

### 五个必须知道的坑（都踩过，改代码前先读）

1. **后台标签页会把聊天记录渲染成空**。`document.hidden = true` 时 `.chat-record`
   长度是 0、「发简历」按钮还会莫名带上 `unable` 类——所有状态判断全错。
   修法：开工前调 `Page.bringToFront`（走的是 focus emulation，页面照常渲染、
   照常收真实输入，但**不会把用户的窗口切走**）。见 `focus_tab()`。

2. **定位会话不要滚列表，用搜索框**。消息列表是虚拟滚动（44 个复用节点、
   行高 78px 但有的行两行文本，按 `下标×行高` 算位置必然漂），滚着找一行要
   2-10 秒。改成在搜索框里填公司名 → 结果里按「姓名 + 公司」精确匹配 →
   点那一行，一次 1 秒。搜索框只覆盖 30 天内的联系人，够用。

3. **搜索结果滞后一版**。填完新词，DOM 里还挂着上一次的结果（搜「韩宇音」
   返回「蒋女士」）。所以必须轮询到「结果里真的出现这个名字」才算数；
   而且**同名不同公司极多**（陈女士 25 个），必须姓名和公司同时命中才点，
   否则就是给不相干的人发简历。

4. **页面里常挂着两份 `.choose-resume-dialog`**（上一次的壳）。取错那份，
   打标记打在隐藏弹窗上，点「发送」毫无反应还不报错。永远取
   `offsetParent !== null` 的那个。

5. **发送成功的判据是「会话出现简历卡片」或「发简历按钮变灰」**，不是弹窗关没关。
   卡片渲染经常滞后十几秒，按钮状态几乎立刻变；只认卡片会把发成功的记成失败，
   下一轮再发一遍。两个信号都认之后，20 个里 11 个成功、9 个跳过、0 失败。

6. **千万别用「按钮 class 带 unable」预判不可发**。切会话时工具栏是复用的 DOM，
   新会话的 `unable` 会先带着上一个会话的状态、接口回来后才刷掉，加载态本身也带
   unable。实测这一条预判把 9 个明明可发的会话全判成「已发过」，直接漏发。
   正确做法：**直接点，以「弹窗是否弹出来」为唯一判据**，不可点的按钮点了也
   不会有反应（`open_resume_dialog` 里最多重试 3 次）。

7. **「跳过」不是永久标签**。台账里 skip 的原因要分开看：`会话内已有简历` 算已办，
   但 `对方未回复` / `发简历按钮置灰` 都不算——昨天的静默联系人今天回话了，
   必须还能发出去。`load_ledger()` 只收 success 和「会话内已有简历」两种。
   另外 detail 文案别用「已发过」这种词，会被自己的匹配逻辑误当成已办。

8. **教培/营销岗会被 `TECH_HINTS` 护住，必须单开一层硬排除**。原来的顺序是
   「命中技术词 → 放行，否则再查行业排除表」，结果「大型乐高机器人编程中心，
   开设少儿编程课程」因为含「编程」被判成技术岗，「执行甲方营销方案做互联网
   产品推广」因为含「软件」混过去。修法：`HARD_SKIP_MSG` 无条件先判
   （营销方案/推广/乐高/少儿编程/编程中心/培训中心/课程/招生/试听/包吃/宿舍/
   大模型评测），命中直接跳。实测 12-11 的 26 条名单里挡掉 5 条。
   反向注意：`EXCLUDE_ROLE` 只能放**不会出现在技术岗 HR 头衔里**的词——
   「人事经理」「HRBP」「招聘专员」是正常 HR，加进去会把 400+ 条会话全误杀。

另外两条老坑还在：`el.click()` 不触发发送逻辑（要用扩展的 `click` 接口做可信点击）；
给元素打标记前必须清掉旧的 `data-wbt`，否则会点到上一轮的元素。

### 收尾

跑完 `resume_ledger.jsonl` 里就是名单和结论。要重新发（比如换了新简历），
先删掉对应行或用 `--resend`，但 `--resend` 会**忽略台账全部重发**，慎用。

---

## 巡检未读消息（`chat_unread.py`）

回答一个具体问题：**这一周有没有 HR 找过我、而我根本没看见？**
只出报告，**不回复任何人**。用户明确要求「不用你回复，给我报告我来看看」。

```bash
python scripts/chat_unread.py --days 7            # 默认 7 天
python scripts/chat_unread.py --dry-run           # 只统计，不打开任何会话
python scripts/chat_unread.py --limit 20          # 只精读 20 条（调试）
python scripts/chat_unread.py --state-dir ~/.boss_zhipin_deliver/acc2 --account 账号2
python scripts/chat_unread.py --clear-seen        # 历史遗留处理完了，清空累积存档
```

产物：`未读重要消息-<账号>-<月日-时分>.html`，三档分组，每条都带一句「该干什么」。

### 怎么判的（两层，成本差 100 倍）

**列表层**（只看最后一条消息，几乎零成本）：先剔掉

| 剔除原因 | 判据 |
|---|---|
| 超 7 天 | `.time` 解析出的天数 |
| 我方已回 | `.message-status` **非空** = 我方最后说的，挂着 [已读]/[送达] |
| 系统通知 | 「对方已同意，您的附件简历已发送给对方」「您正在与Boss沟通」 |
| 行业不相关 | 复用 `chat_resume.industry_skip()`（物流/骑手/主播/房产/教培/群发） |
| 明确拒绝 | 「不太合适」「已招满」「祝您找到」「保持联系」… |

**会话层**（只对通过列表层的打开读完整对话）：

- `HOT` 需要你处理：面试/机试/笔试/谈薪/要简历/要联系方式/给了时间地点
- `MED` 值得跟进：技术岗 HR 主动搭话、问意向、问「投递过我们吗」
- `COLD` 可以不理：明确拒绝、无技术线索

实测账号1：**166 条未读 → 列表层剔到 12 条 → 会话层判出 5 条该处理**。
剩下的 154 条里 26 条是系统通知、30 条是骑手/主播群发、22 条超期。

### 五个必须记住的坑

1. **`chat_record_text()` 不能用来做判断**。它把历史消息、系统通知、页面按钮文字
   （「电话联系TA」「点击预览附件简历」「对方已查看了您的附件简历」）全揉在一起。
   拿它跑关键词，12 条里 11 条被误判成「需要处理」。
   正确姿势是读 `.im-list > .message-item` 的 class：
   `item-friend` 对方 / `item-myself` 我方 / `item-system` 系统。**只判 item-friend**。

2. **要看最近 3 条，不看全文**。对方可能先说「有兴趣吗」后说「已招满」，
   拿全文判断会把拒信当机会。

3. **「漏看」的正确定义是 `.message-status` 为空**（最后一条是对方说的），
   不是「有未读红标」。红标只能说明有没读的消息，我方回完后红标也会消失。

4. **打开会话 = 标记已读，红标永久消失**。这是巡检的自伤：跑第二遍时，
   上一次判为 HOT 的会话已经不在未读栏里了。所以每轮结果必须写进
   `unread_seen.json` 累积，报告里单列「之前判为重要、这次红标已消失」。
   验证过：11 条点开的会话在「全部」栏里 `status` 仍然为空，能重新判、判得对。

5. **`item-friend` 里也混着运营卡片文字**（「你与该职位竞争者PK情况」）。
   用 `NOISE` 词表过滤掉，否则会被当成对方发言。

### 一个反复出现的误判

公司名干净、但消息明显是技术岗在搭话的（「云和恩墨：看过你的简历，觉得蛮合适的，
期待和你聊一下」「泰冉：华为OD 开放招聘27届，考虑的话可以联系推荐」），
如果 `MED` 判定强制要求命中技术词，这两类会**整片漏掉**（实测判成 COLD）。
修法：`MED` 不要求技术词——行业黑名单在前面已经把主播/物流/房产筛干净了。
但 `HOT` 仍然严格，只认动作信号。

### 开工前必须先把消息页开在正确的路径上

`chat_unread.py` / `chat_resume.py` 靠「标签页 URL 里含 `/web/geek/chat`」定位会话。
求职者端（geek）的消息页是 **`https://www.zhipin.com/web/geek/chat`**；
写成 `/web/chat/index`（那是招聘者端路径）会被踢回职位列表页，
报「找不到聊天标签页：请先把 BOSS 消息页打开」，白等一轮。

实测（12-12）：collector 跑完会把自己开的标签页全关掉，直接接着跑巡检必定失败。
固定动作：先 `navigate` 到 `/web/geek/chat`，确认 `.label-list` 里出现「未读(N)」再往下跑。

另外两个看似"被风控"、实则虚惊的现象：
- URL 上挂着 `?_security_check=1_<时间戳>` 但页面内容正常 → 只是参数残留，照常跑
- 消息页跳回 `/web/geek/jobs` → 九成是路径写错，不是登录失效（截图确认一下最快）

---

## 出当日日报（`daily_report_full.py`）

投递+简历的明细页由 `report_builder` 出（`今日汇总-<账号>-<月日>.html`），
但"今天到底干了什么、哪些消息需要我回"要另出一页，用这个：

```bash
python scripts/daily_report_full.py --label 账号2 \
  --state-dir ~/.boss_zhipin_deliver/acc2 --notes notes.json
```

`--notes` 是一个手写的小 JSON（人工结论放这里，脚本只负责数据部分）：

```json
{"flow":"未读巡检 → 补采 → 投递 → 补发简历",
 "quota_note":"平台额度 150，实际 148",
 "steps":["<b>① 未读巡检</b>：…"],
 "unread":{"summary":"72 条未读 → 3 条精读","items":[{"grade":"MED","nm":"…","co":"…","msg":"…","todo":"…"}]},
 "border":[{"nm":"…","co":"…","t":"12月04日","msg":"…","judge":"为什么仍值得看一眼"}],
 "verify":"<p>核验结论…</p>",
 "next":["下一步建议…"]}
```

为什么值得单独出一页：巡检脚本只按规则判，**规则一定会有误杀**（12-12 一天里就有
「叉车工」被当技术岗、「北航课题组要简历」被当教培、华为 OD 因超 7 天被剔）。
人工复核的结论写进 `border`，用户才知道哪些坑是规则造成的、要不要亲眼看。

## 收尾清理（每次任务结束必做）

批量投递会打开大量详情页、生成中间文件。**不清理会把浏览器拖垮**
（实测未清理时单个会话能攒 60+ 页、总量 190 页、内存 2.9GB）。

```bash
python scripts/cleanup.py              # 关标签页 + 清中间文件
python scripts/cleanup.py --tabs-only  # 只关标签页
python scripts/cleanup.py --files-only # 只清文件
python scripts/cleanup.py --dry-run    # 先看要删什么
python scripts/cleanup.py --stop-daemon # 顺带停 WebBridge 守护进程
```

| 类别 | 内容 |
|---|---|
| 标签页 | 本 skill 各会话（`<session>-detail`、`<session>-w1..9`、`-collect`）打开的页面，用 `close_session` 一次性关闭；再扫一遍脱离会话管辖的 `zhipin.com` 页，**不动你其他的页面** |
| 中间文件 | `jd_dump*/`、`run_v*.log`、`probe_*.json`、`sub_*.json`、`*.lock`、`__pycache__` 等；`.log` 只留最近 2 个 |
| 保留 | `deliver_ledger.jsonl`、`stream_progress.json`、`cand_pool.json`、`user_profile.json`——台账和画像要长期留存 |

`batch_deliver.py` / `card_collector.py` 结束时会自动关闭自己的会话；
整轮任务收尾仍建议跑一次 `cleanup.py`，把历史残留一起扫掉。

会话名登记在 `~/.boss_zhipin_deliver/sessions.json`，其他脚本可用
`cleanup.register_session(name)` 写入，保证收尾时能被找到。

> 标签页复用要点：`webbridge_client.navigate()` 与 `detail_deliver._open()` 会
> **优先复用本会话已有标签页**（传 `tabId`），只有会话还没有页面时才 `newTab`。
> 扩展在 `tab_lifecycle` 能力下「省略目标 = 新建页面」，这是历史上标签页爆炸的
> 根因，改动时不要退回旧写法。

---

## 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| 采集开局就报「页面没出岗位，可能未登录」 | ① 关键词里的 `+` 没转义，`C++` 被 URL 解码成两个空格（搜成「实习」当然没岗）；② 列表页骨架屏先出、卡片 4-8 秒后才渲染，旧版固定等 2.5 秒就判死 | 已修（`api_collector.py`）：首次 navigate 也走 `quote()`；改为轮询出卡片（最多 18 秒）并在 `document.hidden` 时做 `Page.bringToFront` |
| 连不上 10086 | WebBridge 没启动 | 启动扩展的本地 Agent 模式，重跑 `env_check.py` |
| 一直 `selector_broken` | 页面改版，选择器失效 | 更新 `dist/plan.json`，跑 `python scripts/plan_guard.py` 校验 |
| 全部「未确认」 | 页面按钮是禁用态 / 简历未完善 | 手动开一个岗位看「立即沟通」能不能点 |
| `login_expired` | 登录态失效 | 浏览器重新登录后重跑 |
| `risk_control` | 出现验证码或操作过于频繁 | 立即人工确认账号状态，**不要自动重试**；调小 `--workers`、调大点击间隔 |
| `fatal_limit` / `comm_limit` | 今日沟通额度用完 | 先别收工，跑下面的「收尾核验」，unknown 里常藏着已发出的单 |
| 投递数为 0 | 走的还是列表页通道 | 确认用的是 `batch_deliver.py` 或 `--step decide` 的详情页回退 |
| 成功率骤降（投 1 单失败 14 次） | 候选头部全是失效岗，而失效岗没落台账，每轮重新撞一遍 | 已修：打开失败现在会写 `status=failed` 并永久排除。存量池要回填，见下 |
| `cleanup.py` 卡住不动 | 强制 kill 过投递进程，残留会话让 `close_session` 一直等 | **投递前别跑 cleanup**，`batch_deliver` 自己会管自己的标签页；清理放到全部结束之后做 |
| 标签页越来越多 | 旧版 navigate 不复用 tabId | 升级到本版本；跑 `cleanup.py --tabs-only` |

**失效岗回填**（升级前就存在的僵尸岗，需要手工补一次，否则仍会重撞）：

```bash
# 从历史运行日志里捞出「打开失败」的行，用 head 反查 jobId 写回台账
python - <<'PY'
import json, os, re, time
base = os.path.expanduser('~/.boss_zhipin_deliver')
pool = json.load(open(os.path.join(base, 'cand_pool.json'), encoding='utf-8'))
by_head = {"%s|%s|%s|%s" % (c.get('city'), c.get('title'), c.get('company'), c.get('salary')): c['jobId']
           for c in pool}
pat = re.compile(r'\[×\]\d+ (.+?) 打开失败')
for fn in os.listdir(base):
    if not fn.startswith('run-'): continue
    for line in open(os.path.join(base, fn), encoding='utf-8', errors='ignore'):
        m = pat.search(line)
        if m and by_head.get(m.group(1).strip()):
            with open(os.path.join(base, 'deliver_ledger.jsonl'), 'a', encoding='utf-8') as f:
                f.write(json.dumps({"jobId": by_head[m.group(1).strip()], "status": "failed",
                                    "detail": "打开失败：详情页按钮未出现（历史回填）",
                                    "ts": int(time.time())}, ensure_ascii=False) + '\n')
PY
```

### 收尾核验（触发 comm_limit 时必做）

`comm_limit` 报的是"今天已与 150 位 BOSS 沟通"，而脚本的成功计数常停在 135-145 之间——
差额就在 `unknown` / `risk_control` 里：它们**大多已经发出去了**，只是脚本没抓到按钮变化。
直接收工会白漏十几单，台账也会对不上额度。

```bash
# 1) 逐条开详情页核验：按钮是「继续沟通」= 已发出，「立即沟通」= 真没发出
#    核验脚本见下面的排坑记录，结果写 acc2/verify-YYYYMMDD.json
# 2) 已发出的改 success、真没发出的改 failed，两边都补进去
# 3) 补 stream_progress.json 的 delivered（否则汇总页少算），再生成汇总页
```

实测：脚本报 135 成功 + 16 unknown + 3 risk_control，核验后 15 条已发出、4 条真没发出，
实际发出 **150 单**，与平台额度严丝合缝。**脚本的成功数不是最终数，核验后的才是。**

### 汇总页显示 0 份的坑

`report_builder.build_report()` 里 `from scripts import stats_core` 拿的是**包内模块**，
patch 顶层 `stats_core` 不生效，会走会话统计返回 0、生成一个 5 KB 空模板。正确写法：

```python
import sys; sys.path.insert(0, '.')
import scripts.stats_core as sc
sc.report_payload = lambda *a, **k: (_ for _ in ()).throw(RuntimeError())  # 强制读文件
import scripts.report_builder as rb
rb.build_report('acc2/stream_progress.json', '投递汇总-账号2-1208.html')
```

生成后确认文件大小在 100 KB 量级、且 `成功投递` 数字等于 `stream_progress.json` 里
`delivered` 的长度；只有 5 KB 就是又走了空模板。

**命中风控会立即停机**，原因码写入进度文件，人工确认页面正常后：

```bash
python scripts/serial_loop.py --step init --ack-risk
```

---

## 目录结构

```
SKILL.md                        # 本文件：定位、安装、配置、两种跑法
README.md                       # 快速上手（对外介绍）
references/execution-manual.md  # 执行手册（Agent 必读的执行口径）
dist/
  plan.json                     # 页面适配数据（内置，不联网）
  trust_anchor.json             # JS 片段摘要白名单
user_profile.example.json       # 画像模板
scripts/
  # —— 批量跑量链路 ——
  api_collector.py              # 接口采集（30 条/页，推荐）→ cand_pool.json
  card_collector.py             # DOM 采集（接口被限流时的备选）
  batch_deliver.py              # 并发投递器（分层 + 台账）
  selection.py                  # 选岗规则单一来源
  job_tier.py                   # 三档分层与排序
  jd_parse.py                   # 详情页正文解析
  detail_deliver.py             # 详情页投递通道
  cleanup.py                    # 收尾清理
  # —— Agent 串行链路 ——
  serial_loop.py                # 主编排 CLI
  deliver_engine.py             # 投递执行
  jd_reader.py                  # JD 读取
  job_filter.py                 # 规则层初筛
  activity.py                   # 活跃度解析
  stats_core.py / report_builder.py  # 统计与汇总页
  # —— 基础 ——
  webbridge_client.py           # 浏览器扩展通信（HTTP 10086）
  profile_loader.py             # 画像加载
  env_check.py                  # 环境自检
  entitlement.py                # 授权门禁（本地放行）
```

---

## 本地版说明（无需激活码 / 无需联网）

- 页面结构、选择器与点击脚本**内置**在 `dist/plan.json`，授权门禁本地放行。
- 不需要激活码、不联网核验、不上传设备信息或个人数据。
- 查看状态：`python scripts/entitlement.py --status`（应显示 `本地版 · 已就绪`）。
- 页面改版后需手工维护 `dist/plan.json`，结构要求见 `scripts/plan_guard.py`。

---

## 风险提示

自动化投递属于对平台页面的批量操作，存在账号风控风险。建议：

- 日投递量控制在合理范围（100-150 是平台上限，别想着突破）；
- `--workers` 保持 2-3，别为了快把点击间隔压到 1 秒以下；
- 出现验证码立即停手，人工处理后再说；
- 本 skill 只在你本机操作你自己的账号，不上传任何个人数据。

详见 [README](README.md) 与 [NOTICE](NOTICE)。
