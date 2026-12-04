# BOSS直聘自动化投递

> 把「刷职位 → 读 JD → 判合不合适 → 投递 → 留痕」交给脚本。
> 完全本地运行：**无需激活码、不连接云端、不上传任何个人数据**。

每天几十上百个岗位，手点「立即沟通」点到手指发麻，投完还记不清投了谁——这个项目就是干这件事的。
它在你已登录的浏览器里跑，用你自己的账号，按你填的求职画像筛岗、读 JD、投递、记账。

---

## 它到底怎么工作

```
      ┌──────────────┐   卡片    ┌──────────────┐  分层排序  ┌──────────────┐
      │card_collector│ ────────► │  cand_pool   │ ─────────► │batch_deliver │
      │ 城市×关键词  │           │  候选池      │            │ 并发投递     │
      └──────────────┘           └──────────────┘            └──────┬───────┘
              ▲                                                     │
              │ 搜索页 DOM                                          │ 详情页 /job_detail/<id>.html
              │                                                     ▼
      ┌──────────────┐                                     ┌──────────────┐
      │  BOSS 直聘   │ ◄────────────────────────────────── │ 点「立即沟通」│
      └──────────────┘        确认「继续沟通」/「已发送」    └──────────────┘
                                                                    │
                                                    ┌───────────────┴───────────────┐
                                                    ▼                               ▼
                                          deliver_ledger.jsonl              stream_progress.json
                                              （逐单留痕）                    （成功台账 → 汇总页）
```

三条关键设计：

1. **走详情页，不走列表页**。2026-12 改版后列表卡片里的「立即沟通」是装饰性按钮
   （常驻 `is-disabled`），点了不发请求。真入口在 `/job_detail/<id>.html` 的
   `.btn-startchat` 上。
2. **走 DOM，不走接口**。`/wapi/...joblist.json` 带签名风控，批量调必挂（code 37
   「环境异常」）。读页面卡片慢一点，但稳定。
3. **点击串行 + 标签页复用**。并发的是「读页面」，点击走全局锁并留 1.6s 间隔；
   每个 worker 固定复用自己那一个标签页，不然一轮能开上百个页把浏览器拖死。

---

## 5 分钟上手

```bash
git clone https://github.com/haojiubudaqiu/boss-zhipin-auto-deliver.git
cd boss-zhipin-auto-deliver
pip install -r requirements.txt
cp user_profile.example.json user_profile.json
```

然后：

1. **改配置**：`user_profile.json` 里至少改这 5 项——
   `target_city`、`city_code`、`search_keywords`、`daily_target`、
   `selection.primary_keywords`（你的技术栈/方向词）。
2. **起环境**：浏览器装 [Kimi WebBridge](https://www.kimi.com/products/kimi-webbridge) 扩展、
   开本地 Agent 模式（端口 10086），登录 BOSS 直聘。
3. **自检**：`python scripts/env_check.py`，全部通过再往下。
4. **先试跑**：

```bash
python scripts/api_collector.py --group core --keywords "C++" --max-pages 2
python scripts/batch_deliver.py --dry-run           # 看会投哪些，不投递
python scripts/batch_deliver.py --budget 10         # 真投 10 单试试水
python scripts/cleanup.py                           # 收尾：关页 + 删中间文件
```

跑顺了再放开量：

```bash
python scripts/api_collector.py --group core,secondary,tertiary --max-pages 3
python scripts/batch_deliver.py --budget 150 --workers 3
```

> **采集为什么用 `api_collector.py`**：新版搜索页一屏只渲染 15 张卡片，`page` 参数
> 无效、滚动也不触发加载，抓 DOM 一城最多拿到十几条。搜索接口
> `/wapi/zpgeek/search/joblist.json` 一次 30 条、支持翻页，还额外返回
> `skills`（技术栈）和 `proxyJob`（是否代招）——一城几百条，速度是 DOM 的十倍。
> 请求密集时会返回 `code=37`（环境异常），脚本会自动重建页面会话并退避重试。
> `card_collector.py` 保留作为接口被限流时的备选。

> 想装成 Agent 技能（说一句话就开跑）：把整个目录放进 `~/.workbuddy/skills/`，
> 之后直接说「按我的画像开始投递」。技能文档见 [SKILL.md](SKILL.md)。

---

## 两种跑法，按场景选

| | A. 交给 Agent（串行） | B. 脚本批量（并发） |
|---|---|---|
| 入口 | `serial_loop.py --step ...` | `batch_deliver.py` |
| 判断方式 | Agent 读 JD 做语义判断 | 规则判断（`selection.py`） |
| 速度 | 约 1-2 单/分 | 约 15-20 单/分（3 并发） |
| 适合 | 岗位少、要求细、想逐条斟酌 | 想当天把额度投满 |
| 产物 | `投递汇总.html` + 台账 | 同一份台账（可共用） |

两者共用 `stream_progress.json` 台账，**不会重复投同一家**。可以先用 B 跑量，
再用 A 的 `--step finish` 出汇总页。

---

## 选岗：分层，而不是一刀切

`selection.py` + 画像里的 `selection` 段决定「投什么、先投谁」：

| 档位 | 含义 | 什么时候投 |
|---|---|---|
| 一类 | 标题或 `skills` 里明确写了目标方向 + 经验不限/应届 | 最先 |
| 二类 | 目标方向但带 1-3/3-5 年门槛，或技术栈对口的泛开发岗 | 一类投完 |
| 三类 | 教学/培训（默认要求「编程/计算机」相关） | 前两档没量了才用，可设配额 |
| 排除 | 销售客服行政、匿名/外包/大厂、硕博、5 年以上、跑题学科、时薪兼职 | 永不 |

档位内部再排：

```
档位 > 是否校招/实习 > 城市等级 > 薪资倒序
```

- **档位最硬**：岗位方向匹配永远压过城市，外地对口岗排在本地泛开发岗前面。
- **校招/实习加分**：标题含「校招/秋招/2027届/应届/实习」的优先。对在校生和应届生，
  这类岗位的回复率远高于「经验不限」的社招岗。
- **城市只是排序微调**，分四级，写在配置里：

```json
"city_priority": {
  "core": ["重庆", "成都"],
  "secondary": ["武汉", "宜昌", "绵阳"],
  "tertiary": ["深圳", "上海", "北京", "广州", "杭州", "苏州", "南京", "东莞", "惠州"]
}
```

为什么要有 `tertiary` 这一档：C++ / 嵌入式的岗位密度最高的就是长三角、珠三角和一线，
校招名额也集中在那里。只盯着本地一两个省，很容易在本地岗位淘干后陷入"没得投"。
**但城市只影响同档内的出场顺序，不会把外地岗位排除掉。**

同档内还有一层**城市组轮转**：不是"本地投完才轮到外地"，而是按
`core : secondary : tertiary : 其他 = 2:2:2:1` 的权重轮流取。否则本地候选动辄上千条，
一天 150 单会被本地全部吃掉，发达地区一条都轮不到。想关掉这层用 `--no-balance`。

设计取舍：**1-3 年经验、编程老师这类岗位不是不能投，而是"排后面"**。
硬卡会把候选池砍到个位数，完全不卡又会让教学岗抢在开发岗前面。

换行业只改配置，不用动代码（`primary_keywords` = 你的方向词，
`exclude_experience_over` = 几年以上算资深不投，`teach_subject_keywords` = 兜底档认哪些教学方向）：

```json
"selection": {
  "primary_keywords": ["c++", "c语言"],
  "exclude_experience_over": 5,
  "teach_subject_keywords": ["编程", "计算机"],
  "city_priority": {"core": ["重庆"], "secondary": ["成都"]}
}
```

---

## 配置速查

必需：`target_city` `city_code` `search_keywords` `daily_target`
推荐：`cities` `selection` `boss_activity` `domain_description`

| 字段 | 作用 |
|---|---|
| `cities` | 多城市采集：`{"name":"成都","code":"101270100","priority":1}` |
| `boss_activity` | 招聘者活跃度过滤，默认 7 天内活跃才投 |
| `prefer_no_big_company` | 排除大厂（内置名单） |
| `prefer_no_headhunter` | 排除外包/派遣/猎头（内置名单） |
| `anon_company_forbidden` | 排除「某大型公司」匿名岗 |
| `delivery.workers` | 并发标签页数默认值，建议 2-3 |

完整字段见 [SKILL.md](SKILL.md#配置user_profilejson)。

---

## 常用命令

```bash
# 采集候选（城市默认取画像里的 cities）
python scripts/card_collector.py --pages 2 --keywords "C++,C++开发"

# 只看筛选结果，不投
python scripts/batch_deliver.py --dry-run

# 投 100 单，3 并发，教学岗最多 10 单
python scripts/batch_deliver.py --budget 100 --workers 3 --tier3-max 10

# 看候选池分层分布
python scripts/job_tier.py ~/.boss_zhipin_deliver/cand_pool.json

# 收尾清理（关标签页 + 删中间文件）
python scripts/cleanup.py
```

`--state-dir` 默认 `~/.boss_zhipin_deliver`，可用环境变量 `BOSS_STATE_DIR` 覆盖。

---

## 常见问题

**Q：需要激活码 / 要联网校验吗？**
不需要。页面适配数据内置在 `dist/plan.json`，授权本地放行。
`python scripts/entitlement.py --status` 应显示「本地版 · 已就绪」。

**Q：会不会被封号？**
批量自动化一定有风控风险。这个项目能做的：点击串行化、随机等待、遇验证码立即停机不重试、
日投递量不超平台上限。**不能保证**账号安全，请自己评估，别拿主号裸奔。

**Q：为什么投递成功了但汇总页是 0？**
汇总页读的是 `stream_progress.json`。批量投递器会同步写它；如果你手工改过台账，
跑 `python scripts/serial_loop.py --step status` 核对一下。

**Q：页面改版了怎么办？**
出现成片 `selector_broken` 就是选择器失效。改 `dist/plan.json`，跑
`python scripts/plan_guard.py` 校验；新增 JS 片段要同步更新 `dist/trust_anchor.json`。

**Q：投过的会不会重复投？**
不会。以 `jobId` 为唯一键去重，台账 + 进度双写；按钮已是「继续沟通」的直接跳过。
想重投某批岗位：`python scripts/serial_loop.py --step reset-failed`。

**Q：数据在哪？**
全在你本机：`user_profile.json`、`~/.boss_zhipin_deliver/` 下的候选池与台账。
没有任何上报。

---

## 环境要求

| 项 | 要求 |
|---|---|
| 浏览器 | Chrome / Edge，已登录自己的 BOSS 账号 |
| Kimi WebBridge | 浏览器扩展本地 Agent 模式（端口 10086），免费、无需登录 Kimi |
| Python | 3.9+，仅一个外部依赖 `certifi` |

---

## 免责声明

本项目仅供技术学习与研究。使用者需自行承担账号风控风险，并遵守 BOSS 直聘用户协议。
作者不对投递效果、账号安全或任何衍生损失负责。

## 致谢

- 浏览器自动化基于 [Kimi 浏览器扩展](https://www.kimi.com/products/kimi-webbridge)。
- 设计思路参考了 [jobclaw](https://github.com/GUANYJACK/jobclaw)、[JobPilot](https://github.com/lzdev42/JobPilot) 等开源项目。

## License

[MIT](LICENSE)（仅覆盖本项目改造部分，详见 [NOTICE](NOTICE)）
