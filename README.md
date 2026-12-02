# BOSS直聘自动化投递（本地版）

> 把「刷职位 → 读 JD → 判断合不合适 → 投递 → 留痕」这一整套重复劳动交给 AI Agent。
> 完全本地运行：**无需激活码、不连接任何云端服务、不上传任何个人数据**。

---

## 特性

| 能力 | 说明 |
|---|---|
| 🔌 完全离线 | 页面结构、选择器、点击脚本全部内置于 `dist/plan.json`，授权门禁本地放行 |
| 🎯 三层循环 | 外层关键词进化 → 中层分批加载 → 内层逐条读 JD 并决策 |
| 🧠 AI 语义决策 | 由 Agent 按你的画像判断投不投，不是硬编码关键词匹配 |
| 🟢 活跃度过滤 | 解析招聘者「今日活跃 / 3日内活跃 / 本月活跃…」，可按阈值过滤僵尸岗 |
| 🚫 防重复投递 | 以 jobId 为唯一键跨会话去重，终止态失败不再重投 |
| 💾 断点续传 | 所有状态文件原子写（临时文件 + fsync + `os.replace`），中断不留半截 JSON |
| 🔒 单实例运行 | 运行锁防止两个进程同时写台账互相覆盖 |
| 🛑 风控即停 | 页面出现验证码/访问受限立即停机，不重试、不绕过 |
| 📊 HTML 汇报 | 结束时生成投递汇总，含明细与统计 |

---

## 与上游的关系

本项目改造自一份第三方技能包，主要变化：

1. **知识内置**：原本由云端加密下发的页面适配数据，改为随包内置，不再联网。
2. **授权本地化**：移除激活码、设备指纹、有效期校验与服务端核验。
3. **新增活跃度过滤**：原版没有的能力，见下文。
4. **去除引流内容**：汇报页不再包含作者二维码与联系方式。

详见 [NOTICE](NOTICE)。

---

## 环境要求

| 项 | 要求 |
|---|---|
| 浏览器 | Chrome 或 Edge，已登录你自己的 BOSS直聘账号 |
| Kimi 浏览器扩展 | 本地 Agent 模式（端口 10086）。[官方安装指引](https://www.kimi.com/products/kimi-webbridge) |
| Python | 3.9+ |
| 网络 | 运行本技能不需要联网，但浏览器访问 BOSS 本身需要 |

> Kimi 浏览器扩展的本地 Agent 模式免费，连接本地 Agent 无需登录 Kimi 账号。

---

## 安装

```bash
git clone https://github.com/haojiubudaqiu/boss-zhipin-auto-deliver.git
cd boss-zhipin-auto-deliver
pip install -r requirements.txt
```

1. 把整个目录放进你的 Agent 技能目录（如 `~/.workbuddy/skills/`）。
2. 复制配置模板：
   ```bash
   cp user_profile.example.json user_profile.json
   ```
3. 编辑 `user_profile.json`，至少填 `target_city`、`city_code`、`search_keywords`、`daily_target`。
4. 启动 Kimi 浏览器扩展并登录 BOSS，跑一次自检：
   ```bash
   python scripts/env_check.py
   ```

**城市码**：打开 `https://www.zhipin.com/`，切换目标城市，地址栏 `?city=XXXXXX` 里的数字即城市码（北京 `101010100`，重庆 `101040100`）。

---

## 配置说明（user_profile.json）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `target_city` / `city_code` | string | ✅ | 目标城市及城市码 |
| `search_keywords` | string[] | ✅ | 搜索关键词，**顺序即权重** |
| `daily_target` | number | ✅ | 每日投递目标 |
| `min_salary_k` | number | | 月薪下限（K），0 = 不限；按区间**上限**判定 |
| `prefer` / `avoid` | string[] | | 偏好 / 排除方向词 |
| `domain_description` | string | | 目标领域描述，语义判断比 prefer/avoid 更准 |
| `core_prefer` / `generic_prefer` | string[] | | 核心方向词 / 泛方向词（兼职门槛用） |
| `black_title` / `black_industry` | string[] | | 标题 / 行业黑名单 |
| `prefer_no_big_company` | bool | | 是否排除大厂 |
| `prefer_no_headhunter` | bool | | 是否排除猎头 |
| `boss_activity` | object | | **活跃度过滤**，见下节 |

### 活跃度过滤（新增）

BOSS 详情页会显示招聘者活跃度。本功能把它归一化成「最近活跃天数」，避免投给长期不上线的 HR。

```json
"boss_activity": {
  "enabled": true,
  "max_inactive_days": 7,
  "hard_filter": false
}
```

| 字段 | 说明 |
|---|---|
| `enabled` | 是否解析活跃度 |
| `max_inactive_days` | 超过多少天不活跃视为低效 |
| `hard_filter` | `true` = 超阈值直接跳过；`false` = 只标注在 `current_jd.json`，交 AI 参考 |

识别范围：在线 / 刚刚活跃 / 今日活跃 / 3日内 / 本周 / 2周内 / 本月 / 2月内 / 3月内 / 半年前 / 一年内。
**解析不到时一律放行**，不会误杀。

---

## 使用

直接对 Agent 说「按我的画像开始投递」，它会按顺序执行：

```bash
python scripts/serial_loop.py --step init              # 校验 + 打开职位页
python scripts/serial_loop.py --step next-batch        # 加载一批岗位
python scripts/serial_loop.py --step build-queue       # 生成与页面等长同序的队列
python scripts/serial_loop.py --step read --index N    # 读第 N 条 JD（含活跃度解析）
python scripts/serial_loop.py --step decide --index N  # 投或不投
python scripts/serial_loop.py --step evolve            # 换关键词继续
python scripts/serial_loop.py --step finish            # 生成投递汇总.html
```

查看进度：`python scripts/serial_loop.py --step status`
查看适配数据：`python scripts/cloud_client.py --status`

> ⚠️ 运行期**严禁**切换/刷新/导航/切标签页，否则列表重排会导致读错岗位。技能自身会管理独立标签页并在投递前校验落点。

### 投递通道：列表页内联 → 详情页（2026-12 改版）

BOSS 新版搜索结果页（`/web/geek/jobs`）把卡片内嵌详情的「立即沟通」改成了**装饰性按钮**（常驻 `is-disabled`），在列表页点击不会触发任何请求 —— 这是投递全部失败、台账 `results: 0` 的真实原因。

`scripts/detail_deliver.py` 因此提供独立可验证的**详情页通道**：

1. 在独立会话（`<session>-detail`）里单开标签页打开 `/job_detail/<encryptJobId>.html`，不破坏列表页的页码/排序/滚动状态；
2. 按钮文案为「继续沟通」→ 判定已投递并跳过；「立即沟通」才执行点击；
3. 点击后轮询确认：按钮变「继续沟通」或会话窗出现「已发送」，才算成功；
4. 账号未开启自动打招呼时，脚本自动点弹窗里的「发送」；**脚本永不写死招呼语**；
5. 命中验证码 / 操作频繁 / 登录过期会分别返回 `risk_control` / `login_expired` 并停机。

`--step decide` 会自动回退：列表页内联通道返回 `selector_broken` / `unknown` / `fail` 时切到详情页通道，无需人工干预。也可单独跑：

```bash
python scripts/detail_deliver.py --job-id <encryptJobId> --dry-run      # 只读检查按钮状态
python scripts/detail_deliver.py --job-id <encryptJobId> --title "岗位名"  # 单跑一单
```

实测结果（2026-12-02，重庆 / C++ 应届方向）：列表页通道 0 单成功；详情页通道 2/2 成功，按钮均变为「继续沟通」，会话窗出现「已发送」且招呼语为账号内配置的第一条常用语。

---

## 目录结构

```
├── SKILL.md                     # 技能主文档
├── references/execution-manual.md # 执行手册（Agent 必读）
├── dist/
│   ├── plan.json                # 页面适配数据（内置）
│   └── trust_anchor.json        # JS 片段摘要白名单
└── scripts/
    ├── detail_deliver.py        # 详情页投递通道（2026-12 改版后的主通道）
    ├── serial_loop.py           # 主编排 CLI
    ├── deliver_engine.py        # 投递执行
    ├── jd_reader.py             # JD 读取
    ├── activity.py              # 活跃度解析（新增）
    ├── job_filter.py            # 规则层初筛
    ├── cloud_client.py          # 适配数据加载（已本地化）
    ├── entitlement.py           # 授权门禁（本地放行）
    └── ...
```

---

## 常见问题

**Q：需要激活码吗？**
不需要。授权门禁本地放行，`entitlement.py --status` 显示「本地版 · 已就绪」。

**Q：页面改版了怎么办？**
出现 `selector_broken` 说明选择器失效。需要手工更新 `dist/plan.json`，改完跑 `python scripts/plan_guard.py` 校验；若新增 JS 片段，还要把摘要登记进 `dist/trust_anchor.json`。

**Q：会不会被封号？**
自动化批量操作存在风控风险。建议控制日投递量（如 20-50 份/天），遇到验证码立即人工处理。

**Q：数据安全吗？**
所有数据都在本机：`user_profile.json`、状态文件、台账、汇报。不上传任何内容。

---

## 免责声明

本项目仅供技术学习与研究。使用者需自行承担账号风控风险，并遵守 BOSS 直聘的用户协议。
作者不对投递效果、账号安全或任何衍生损失负责。

## 致谢

- 浏览器自动化基于 [Kimi 浏览器扩展](https://www.kimi.com/products/kimi-webbridge)。
- 设计思路参考了 [jobclaw](https://github.com/GUANYJACK/jobclaw)、[JobPilot](https://github.com/lzdev42/JobPilot) 等开源项目。

## License

[MIT](LICENSE)（仅覆盖本项目改造部分，详见 [NOTICE](NOTICE)）
