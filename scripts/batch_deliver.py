#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""批量投递器：并发标签页 + 分层选岗 + 实时台账。

它解决什么问题
--------------
`serial_loop.py` 是「一次读一条、由 AI 逐条决策」的串行流程，准但慢（约 1-2 单/分）。
当你要在一天内把 100-150 个沟通额度用满时，瓶颈不是判断而是"翻页 + 点按钮"。
这个脚本把判断固化成规则（来自 `selection.py`），用 3 个并行标签页跑详情页通道，
实测约 15-20 单/分。

流程
----
1. 从 `<state-dir>/cand_pool.json` 读候选（由 `card_collector.py` 采集）；
2. 卡片层先分层排序：一类 → 二类 → 三类兜底，同档内按城市优先级、薪资倒序；
3. 每个 worker 占一个标签页：打开详情页 → 解析正文 → 规则复核 → 点击沟通 → 轮询确认；
4. 结果写 `deliver_ledger.jsonl`，成功的同步进 `stream_progress.json`（与串行流程共用台账）；
5. 命中每日上限 / 风控 / 登录失效时全局停机，不硬刷。

用法
----
    # 先看会投哪些，不开浏览器（强烈建议第一次这么跑）
    python scripts/batch_deliver.py --dry-run

    # 正式投 100 单，3 个并发
    python scripts/batch_deliver.py --budget 100 --workers 3

    # 只投川渝、兜底教学最多 10 单、最多跑 30 分钟
    python scripts/batch_deliver.py --budget 60 --tier3-max 10 --minutes 30

产物
----
    <state-dir>/deliver_ledger.jsonl   每单一行：jobId / 判定 / 状态 / 原因 / 时间
    <state-dir>/stream_progress.json   成功台账（--step finish 会用它生成汇总页）

退出码：0 正常；2 没有候选或配置缺失；3 浏览器扩展连不上。
"""

import argparse
import json
import os
import re
import sys
import threading
import time
from collections import Counter

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import detail_deliver as dd      # noqa: E402
from scripts import jd_parse as jp           # noqa: E402
from scripts import job_tier as jt           # noqa: E402
from scripts import selection as sel         # noqa: E402
from scripts import webbridge_client as wb   # noqa: E402
from scripts.webbridge_client import ProgressManager  # noqa: E402

# 画像缺失时这里会打印"首次使用请先填 user_profile.json"并以退出码 2 结束
from scripts.profile_loader import USER_PROFILE  # noqa: E402

DEFAULT_STATE_DIR = os.environ.get("BOSS_STATE_DIR") or os.path.expanduser("~/.boss_zhipin_deliver")

CLICK_JS = """
(function(){
  var b = document.querySelector('.btn-startchat, .op-btn-chat, .job-chat-btn');
  if (!b) return 'not_found';
  b.click();
  return 'clicked';
})()
"""

SEND_JS = r"""
(function(){
  var ns = document.querySelectorAll('.dialog-wrap, .greet-pop, .dialog-container, .layer-dialog, .ant-modal-wrap, .layer-ext, .chat-dialog');
  for (var i=0;i<ns.length;i++){
    var bs = ns[i].querySelectorAll('a, button, .btn');
    for (var j=0;j<bs.length;j++){
      var t = (bs[j].textContent||'').trim();
      if (t === '\u53d1\u9001' || t === '\u53d1\u9001\u62db\u547c' || t === '\u53d1\u9001\u6d88\u606f') {
        bs[j].click(); return 'sent';
      }
    }
  }
  return 'no_btn';
})()
"""

# 临近每日上限时平台会弹「您今天已与 N 位 BOSS 沟通，还剩 M 次」，不点「好」发不出去
OK_JS = r"""
(function(){
  var ns = document.querySelectorAll('.dialog-wrap, .greet-pop, .dialog-container, .layer-dialog, .ant-modal-wrap, .layer-ext, .chat-dialog');
  for (var i=0;i<ns.length;i++){
    var bs = ns[i].querySelectorAll('a, button, .btn, span');
    for (var j=0;j<bs.length;j++){
      var t = (bs[j].textContent||'').trim();
      if (t === '\u597d' || t === '\u77e5\u9053\u4e86' || t === '\u786e\u5b9a') { bs[j].click(); return 'ok'; }
    }
  }
  return 'no_btn';
})()
"""

# 全局点击间隔。并发点击太密会触发"操作过于频繁"，这里串行化点击并留间隔。
CLICK_GAP = [1.6]
_click_lock = threading.Lock()
_last_click = [0.0]


class Paths(object):
    """一次运行涉及的所有落盘位置，集中在 <state-dir> 下。"""

    def __init__(self, state_dir):
        self.dir = os.path.abspath(state_dir)
        self.pool = os.path.join(self.dir, "cand_pool.json")
        self.cache = os.path.join(self.dir, "surface_cache.json")
        self.ledger = os.path.join(self.dir, "deliver_ledger.jsonl")
        self.progress = os.path.join(self.dir, "stream_progress.json")

    def ensure(self):
        try:
            os.makedirs(self.dir, exist_ok=True)
        except Exception as e:
            print("[×] 建不了状态目录 {0}: {1}".format(self.dir, e))
            sys.exit(2)


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def click_paced(session):
    """串行化点击，保证全局间隔 >= CLICK_GAP。"""
    with _click_lock:
        wait = _last_click[0] + CLICK_GAP[0] - time.time()
        if wait > 0:
            time.sleep(wait)
        r = wb.evaluate(CLICK_JS, session=session)
        _last_click[0] = time.time()
        return r


# ------------------------------------------------------------------ 判定
# JD 没写"c++"、但写了这些词，视为同源方向（嵌入式/上位机基本都是 C/C++）
JD_DIRECTION_FALLBACK = [
    "嵌入式", "上位机", "单片机", "驱动开发", "驱动程序", "内核", "固件",
    "mfc", "qt", "linux应用", "linux c", "底层开发", "音视频", "sdk开发",
]


# JD 全文里出现就算方向不符的技术栈（只在明确的异构方向上）
JD_HARD_SKIP = [
    "ros2", "slam", "fpga", "ic验证", "芯片验证", "数字前端", "版图",
    "catia", "solidworks", "unity", "ue4", "ue5", "虚幻引擎", "3d建模",
    "plc编程", "组态王", "labview",
]


def judge(card, detail, tier, rules, max_activity_days=7, skip_unknown_activity=False):
    """详情页语义复核（分层感知）。返回 (verdict, 理由)。"""
    city = detail.get("city") or card.get("city") or ""
    exp = detail.get("exp") or card.get("experience") or ""
    deg = detail.get("degree") or card.get("degree") or ""
    company = card.get("company") or detail.get("company") or ""
    title = card.get("title") or detail.get("title") or ""
    jd = detail.get("jd") or ""
    days = detail.get("activity_days")
    r_jd_skip = rules.get("jd_skip_direction_keywords") or JD_HARD_SKIP

    if sel.is_anon_company(company):
        return "REJECT", "匿名公司/代招"
    hit = sel.first_hit(company, rules.get("exclude_company_keywords"))
    if hit:
        return "REJECT", "排除机构「{0}」".format(hit)
    hit = sel.first_hit(title, rules.get("exclude_title_keywords"))
    if hit:
        return "REJECT", "非目标岗「{0}」".format(hit)
    hit = sel.first_hit(deg, rules.get("exclude_degree_keywords"))
    if hit:
        return "REJECT", "学历{0}".format(deg)

    years = sel.experience_years(exp)
    over = rules.get("exclude_experience_over")
    if years is not None and over and years >= int(over):
        return "REJECT", "经验{0}".format(exp)
    if max_activity_days and days is not None and days > max_activity_days:
        return "REJECT", "活跃度{0}（超{1}天）".format(
            detail.get("activity") or "未知", max_activity_days)
    # 严格模式：详情页读不出活跃度的岗也跳过。默认关（校招/新岗常无活跃度标记），
    # 追求"只投活人"时再打开——代价是候选量明显变少。
    if skip_unknown_activity and days is None:
        return "REJECT", "活跃度未知（严格模式跳过）"

    headline = "{0}/{1}/{2}；活跃度{3}".format(
        sel.city_of(city), exp or "经验未标", deg or "学历未标",
        detail.get("activity") or "未知")

    # 兜底档：教学/培训岗不要求方向关键词命中，但挂着教学名头卖课的不收
    if tier == 3:
        if sel.hits(title, ("销售", "课程顾问", "客服", "招商")):
            return "REJECT", "教学岗实为销售"
        return "APPROVE", "[兜底] " + headline

    primary = rules.get("_primary_low") or []
    if primary:
        blob = jd + " " + title
        if not sel.hits(blob, primary):
            # 嵌入式/上位机/驱动类岗位的 JD 经常只写技术栈不写语言，
            # 这类岗九成以上是 C/C++，算同源方向放行，别把对口岗当跑题。
            fb = rules.get("jd_direction_fallback") or JD_DIRECTION_FALLBACK
            if not sel.hits(blob, fb):
                return "REJECT", "JD 未提目标方向（{0}）".format(
                    "/".join(rules.get("primary_keywords"))[:20])
    # 标题里的方向词已在卡片层判过；JD 全文只查"强排除"的技术栈，
    # 不用「硬件/机械」这类泛词——嵌入式、上位机岗的 JD 里常写
    # "配合硬件调试"，一刀切会把对口岗全砍掉。
    hit = sel.first_hit(title, rules.get("skip_direction_keywords"))
    if hit:
        return "REJECT", "方向偏离（{0}）".format(hit)
    hit = sel.first_hit(jd, r_jd_skip)
    if hit:
        return "REJECT", "方向偏离（{0}）".format(hit)
    if "硕士" in jd and "本科" not in jd:
        return "REJECT", "JD 要求硕士"

    floor = (rules.get("jd_experience_floor") or {}).get("tier{0}".format(tier), 5)
    lo = sel.jd_lower_bound(jd)
    if lo is not None and lo >= int(floor):
        return "REJECT", "JD 要求 {0} 年以上".format(lo)

    return "APPROVE", headline


# ------------------------------------------------------------------ 投递
def deliver_now(session, poll_seconds=8.0):
    """在已打开的详情页上点「立即沟通」并确认结果。"""
    st = dd._state(session)
    btn = st.get("btn") or ""
    if any(k in btn for k in ("继续沟通", "已投递", "已沟通")):
        return "skip", "已沟通过（{0}）".format(btn)
    if st.get("risk") == "login":
        return "login_expired", "需登录"
    if st.get("risk") == "captcha":
        return "risk_control", "安全验证"
    if "立即沟通" not in btn:
        return "selector_broken", "按钮异常：{0!r}".format(btn)
    if st.get("disabled"):
        body = wb.evaluate("(document.body?document.body.innerText:'').slice(0,1200)",
                           session=session) or ""
        if any(k in body for k in ("职位已关闭", "职位不存在", "已下线", "停止招聘")):
            return "skip", "职位已关闭"
        return "selector_broken", "按钮禁用（可能需完善在线简历）"

    if click_paced(session) != "clicked":
        return "selector_broken", "点击时按钮消失"

    deadline = time.time() + poll_seconds
    tip_handled = 0
    while time.time() < deadline:
        time.sleep(0.4)
        st = dd._state(session)
        b = st.get("btn") or ""
        joined = " ".join(st.get("dialogs") or [])
        if re.search(r"还剩\s*0\s*次", joined):
            return "fatal_limit", "今日沟通次数已用完"
        if ("沟通机会" in joined or "已与" in joined) and tip_handled < 2:
            # 上限提示点掉后重试一次点击，否则这一单会永远"未确认"
            tip_handled += 1
            wb.evaluate(OK_JS, session=session)
            time.sleep(0.8)
            if "继续沟通" in (dd._state(session).get("btn") or ""):
                return "success", "限额提示后已发送"
            click_paced(session)
            continue
        if "继续沟通" in b:
            time.sleep(0.3)
            return "success", "按钮已变继续沟通"
        if st.get("sendBtn"):
            wb.evaluate(SEND_JS, session=session)
        if "已发送" in joined or "发送成功" in joined:
            time.sleep(0.6)
            if "继续沟通" in (dd._state(session).get("btn") or ""):
                return "success", "已发送+继续沟通"
            return "success", "会话窗显示已发送"
        lim = dd._classify_limit(joined)
        if lim:
            return lim, joined[:100]
        if st.get("risk") == "captcha":
            return "risk_control", "点击后安全验证"
        if st.get("risk") == "rate_limit":
            return "risk_control", "操作过于频繁"

    if "继续沟通" in (dd._state(session).get("btn") or ""):
        return "success", "延迟确认"
    return "unknown", "未确认"


def deliver_with_retry(session, tries=2, jid=""):
    """操作过于频繁时退避重试；确认不了的退回详情页通道补投一次。"""
    last = ("unknown", "")
    for i in range(tries):
        st, dt = deliver_now(session)
        if st in ("success", "skip", "comm_limit", "fatal_limit", "login_expired"):
            return st, dt
        last = (st, dt)
        if st == "risk_control":
            CLICK_GAP[0] = min(CLICK_GAP[0] + 0.5, 3.5)
            time.sleep(6 + i * 6)
            continue
        if st == "unknown":
            time.sleep(2)
            continue
        break

    if last[0] in ("unknown", "selector_broken") and jid:
        try:
            s2, d2 = dd.deliver_via_detail(jid, session=session)
            if s2 == "success":
                return "success", "详情页通道补投成功"
            return s2, d2
        except Exception as e:
            return last[0], "{0} / 补投异常 {1!r}".format(last[1], e)
    return last


# ------------------------------------------------------------------ 运行态
class State(object):
    def __init__(self, budget, tier3_max=0):
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.ok = 0
        self.rej = 0
        self.skip = 0
        self.fail = 0
        self.scanned = 0
        self.budget = budget
        self.limit_hits = 0
        self.t0 = time.time()
        self.used = set()
        self.t3_ok = 0
        self.tier3_max = tier3_max
        self.idle_rounds = 0

    def full(self):
        return self.ok >= self.budget


def record(paths, row):
    with open(paths.ledger, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def stats_line(state):
    el = time.time() - state.t0
    rate = state.ok / (el / 60) if el > 0 else 0
    return "[{0}s] 成功{1} 拒{2} 跳{3} 失败{4} 扫描{5} | {6:.1f}单/分".format(
        int(el), state.ok, state.rej, state.skip, state.fail, state.scanned, rate)


def worker(wid, tasks, state, paths, prog, pm_lock, rules, max_activity_days,
           skip_unknown_activity=False):
    session = "{0}-w{1}".format(wb.SESSION, wid)
    stuck = 0
    while not state.stop.is_set():
        with state.lock:
            if state.ok >= state.budget:
                return
            card = None
            if tasks:
                if (tasks[0].get("tier") == 3 and state.tier3_max
                        and state.t3_ok >= state.tier3_max):
                    card = None       # 兜底档配额已满，等开发岗补货
                else:
                    card = tasks.pop(0)
                    state.used.add(card["jobId"])
                    state.scanned += 1
        if card is None:
            if state.stop.wait(2):
                return
            continue

        jid = card["jobId"]
        tier = card.get("tier") or 2
        head = "{0}|{1}|{2}|{3}".format(sel.city_of(card.get("city")), card.get("title"),
                                        card.get("company"), card.get("salary"))
        try:
            opened, err = dd._open(jid, session=session, wait_load=11.0)
        except Exception as e:
            opened, err = False, repr(e)
        if not opened:
            print("  [×]{0} {1} 打开失败：{2}".format(wid, head, err), flush=True)
            with state.lock:
                state.fail += 1
            # 必须落台账并永久排除：同一个 jobId 反复打不开基本都是失效/下架岗，
            # 不记的话下一轮排序还会把它们排在前面，成批重撞、白烧扫描配额
            # （实测一天能撞掉 60+ 次，占掉四成扫描量）。
            record(paths, {"jobId": jid, "head": head, "tier": tier,
                           "verdict": "APPROVE", "status": "failed",
                           "detail": "打开失败：{0}".format(err),
                           "worker": wid, "ts": int(time.time())})
            continue

        text = wb.evaluate("document.body.innerText", session=session) or ""
        d = jp.parse_detail(text)
        verdict, reason = judge(card, d, tier, rules, max_activity_days,
                                skip_unknown_activity)

        if verdict == "REJECT":
            with state.lock:
                state.rej += 1
            print("  [-]{0} {1} -> {2}".format(wid, head, reason), flush=True)
            record(paths, {"jobId": jid, "head": head, "tier": tier, "verdict": "REJECT",
                           "reason": reason, "worker": wid, "ts": int(time.time())})
            continue

        status, detail = deliver_with_retry(session, jid=jid)
        row = {"jobId": jid, "head": head, "tier": tier, "verdict": "APPROVE",
               "status": status, "detail": detail, "activity": d.get("activity"),
               "worker": wid, "ts": int(time.time())}

        if status == "success":
            stuck = 0
            with state.lock:
                state.ok += 1
                if tier == 3:
                    state.t3_ok += 1
                with pm_lock:
                    prog.add_delivered(jid, card)
                    prog.save()
            tag = " [兜底]" if tier == 3 else (" [一类]" if tier == 1 else "")
            print("  [✓]{0}{1} {2} ({3}) <{4}/{5}>".format(
                wid, tag, head, d.get("activity") or "活跃度未知", state.ok, state.budget),
                flush=True)
        elif status == "skip":
            with state.lock:
                state.skip += 1
            print("  [=]{0} {1} -> {2}".format(wid, head, detail), flush=True)
        elif status in ("comm_limit", "fatal_limit", "login_expired"):
            with state.lock:
                state.limit_hits += 1
                state.fail += 1
            print("  [!!] 平台限制 {0}: {1} —— 全局停止".format(status, detail), flush=True)
            state.stop.set()
        else:
            with state.lock:
                state.fail += 1
            print("  [✗]{0} {1} -> {2}:{3}".format(wid, head, status, detail), flush=True)
            stuck += 1
            if stuck >= 3:
                # 同一标签页连挂三次，多半是页面状态坏了，关掉重开
                print("  [reset]{0} 连续失败，重置标签页".format(wid), flush=True)
                try:
                    dd.close_detail_tab(session=session)
                except Exception:
                    pass
                stuck = 0
                time.sleep(1.5)
        record(paths, row)


# ------------------------------------------------------------------ 候选
def read_ledger_ids(paths, extra_ledgers=(), recycle_days=0):
    """从台账恢复"已处理"，但只把硬结论永久排除。

    规则放宽（比如把 1-3 年从排除改成二类）后，旧的"经验不符"拒绝应该允许重判，
    否则候选池会越跑越窄。

    extra_ledgers：额外要合并进来的台账路径（多账号场景用 --exclude-ledger 传入）。
    两个账号若共用候选池、又都从池子头部投，前 150 单会大比例重合——同一个 HR
    收到两个账号的招呼，既浪费沟通名额又容易被判定为骚扰。合并进来即可互相避让。

    recycle_days：>0 时，比这个天数更早投过的岗位不再算"已办"，重新进候选。
    池子投穿之后，一批老岗位的 HR 还在活跃招人，值得再打一次招呼
    （只对本月台账生效；另一账号的台账永远不回收，避免同一个 HR 被两号轮流骚扰）。

    返回 (已办集合, 被回收集合)。
    """
    done = set()
    recycled = set()
    for i, lp in enumerate([paths.ledger] + [str(x) for x in extra_ledgers]):
        d, old = _read_one_ledger(lp, recycle_days if i == 0 else 0)
        done |= d
        recycled |= old
    return done, recycled


def _read_one_ledger(ledger_path, recycle_days=0):
    done = set()
    recycled = set()
    if not ledger_path or not os.path.exists(ledger_path):
        return done, recycled
    # 只有"平台事实"和"明确不对口"才永久排除。
    # "JD 未提目标方向"是规则判断，规则放宽后要允许重判，所以不放进来。
    hard_prefix = ("活跃度", "学历", "匿名", "排除机构", "非目标岗", "方向偏离",
                   "JD 要求", "职位已关闭", "教学岗实为销售")
    latest = {}   # jobId -> (最新 ts, 最新 status)
    with open(ledger_path, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except Exception:
                continue
            jid = r.get("jobId")
            if not jid:
                continue
            if r.get("verdict") == "REJECT":
                # 只有硬结论才永久排除；规则放宽后旧的"经验不符"要允许重判
                if str(r.get("reason") or "").startswith(hard_prefix):
                    done.add(jid)
                continue
            st = r.get("status")
            ts = r.get("ts") or 0
            # 真正投成功的、以及"已沟通过/职位关闭"这类不必再试的，才算处理完；
            # 其余（未确认、按钮异常、风控）是临时失败，下次还可以重试
            if st in ("success", "skip"):
                prev = latest.get(jid)
                if prev is None or ts >= prev[0]:
                    latest[jid] = (ts, st)
            elif st == "failed" and "打开失败" in str(r.get("detail") or ""):
                # 详情页打不开 = 职位已下架/失效，重试无意义，永久排除
                done.add(jid)
    # cutoff 以前投成功的，允许重新打招呼；skip 不回收（多是职位关闭/不可沟通）
    cutoff = (time.time() - recycle_days * 86400) if recycle_days else 0
    for jid, (ts, st) in latest.items():
        if cutoff and ts < cutoff and st == "success":
            recycled.add(jid)
        else:
            done.add(jid)
    done -= recycled
    return done, recycled


# 标题里出现这些词，说明是校招/应届/实习转正岗——对在校生和应届生
# 命中率远高于"经验不限"的社招岗，同一档位内优先投。
FRESH_HINT = ("校招", "校园", "秋招", "春招", "2026届", "2027届", "26届", "27届",
              "应届", "实习", "管培", "储备干部")


def is_fresh_job(card):
    title = card.get("title") or ""
    return 1 if any(k in title for k in FRESH_HINT) else 0


def is_hourly(card):
    """时薪岗基本都是兼职/外包按小时结算，画像里明确不投。"""
    sal = card.get("salary") or ""
    return ("元/时" in sal) or ("元/小时" in sal) or ("/h" in sal.lower())


# 同一档位内各城市组的取样权重：核心区 : 次优先 : 发达城市带 : 其他
# 做成轮转而不是"本地投完再外地"，是因为湖北+川渝的候选动辄七八百条，
# 按优先级平铺排序时 150 单会被本地岗位全部吃掉，发达地区的 C++ 岗
# 一条都轮不到——这正是之前北上广深杭苏投得太少的原因。
CITY_WEIGHTS = (2, 2, 2, 1)


def balance_by_city(cands, weights=CITY_WEIGHTS):
    """同一档位内按城市组轮转交错，保证外地岗位有稳定出场机会。

    cands 需已按 (tier, city_rank, 薪资) 排好序。返回重新交错后的列表：
    档位顺序不变（一类永远在前），档位内部各城市组按权重轮流取。
    """
    out = []
    for tier in sorted({c.get("tier") or 9 for c in cands}):
        buckets = {}
        for c in cands:
            if (c.get("tier") or 9) != tier:
                continue
            buckets.setdefault(c.get("city_rank", 3), []).append(c)
        idx = {g: 0 for g in buckets}
        while any(idx[g] < len(buckets[g]) for g in buckets):
            for g in sorted(buckets):
                take = weights[g] if g < len(weights) else 1
                for _ in range(take):
                    if idx[g] < len(buckets[g]):
                        out.append(buckets[g][idx[g]])
                        idx[g] += 1
    return out


def build_candidates(paths, done, rules, limit=0, min_salary_k=0, balance=True):
    cards = []
    for p in (paths.pool, paths.cache):
        for c in (load_json(p, []) or []):
            if isinstance(c, dict) and c.get("jobId"):
                cards.append(dict(c))

    seen, cands = set(), []
    dropped, tier_cnt = Counter(), Counter()
    for c in cards:
        jid = c["jobId"]
        if jid in seen or jid in done:
            continue
        seen.add(jid)
        c["city"] = sel.city_of(c.get("city"))
        tier, why = jt.classify(c, rules)
        if tier is None:
            dropped[why.split("「")[0].split("（")[0]] += 1
            continue
        if is_hourly(c):
            dropped["时薪/兼职"] += 1
            continue
        # 薪资下限只做"筛掉明显低于预期"的用，面议(0)保留
        smax = float(c.get("salary_max_k") or 0)
        if min_salary_k and smax and smax < min_salary_k:
            dropped["薪资偏低"] += 1
            continue
        c["tier"] = tier
        tier_cnt[tier] += 1
        cands.append(c)

    for c in cands:
        c["city_rank"] = sel.city_rank(c.get("city"), rules)
        c["fresh"] = is_fresh_job(c)
    # 档位 > 是否校招/实习 > 城市 > 薪资。城市排在岗位和岗位性质之后，
    # 就是"岗位 c++ 开发 > 地区"的落地方式。
    cands.sort(key=lambda x: (x["tier"], -x["fresh"], x["city_rank"],
                              -float(x.get("salary_max_k") or 0)))
    if balance:
        cands = balance_by_city(cands)
    if limit:
        cands = cands[:limit]
    return cards, cands, dropped, tier_cnt


def print_plan(cands, dropped, tier_cnt, rules, top=25):
    print("[规则] " + sel.describe(rules))
    print("[分层] " + " / ".join("{0}:{1}".format(jt.TIER_LABEL.get(k, k), v)
                                 for k, v in sorted(tier_cnt.items())))
    if dropped:
        print("[卡片层排除] " + "，".join("{0}={1}".format(k, v) for k, v in dropped.most_common(10)))
    print("[待投] {0} 条，前 {1} 条预览：".format(len(cands), min(top, len(cands))))
    for c in cands[:top]:
        print("   {0} | {1} | {2} | {3} | {4}".format(
            jt.TIER_LABEL.get(c["tier"], c["tier"]), c.get("city") or "-",
            c.get("title"), c.get("company"), c.get("salary")))
    if len(cands) > top:
        print("   …… 另有 {0} 条未展示".format(len(cands) - top))


def main():
    ap = argparse.ArgumentParser(
        description="BOSS直聘批量投递器（并发 + 分层 + 台账）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    delivery = USER_PROFILE.get("delivery") or {}
    ap.add_argument("--budget", type=int, default=int(USER_PROFILE.get("daily_target") or 100),
                    help="本轮目标成功数（默认取画像 daily_target）")
    ap.add_argument("--workers", type=int, default=int(delivery.get("workers") or 3),
                    help="并发标签页数，建议 2-3，越大风控越紧")
    ap.add_argument("--limit", type=int, default=600, help="本轮最多扫描多少候选")
    ap.add_argument("--minutes", type=float, default=0, help="时间上限（分钟），0=不限")
    ap.add_argument("--tier3-max", type=int, default=0, help="兜底档（教学/培训）最多投几单，0=不限")
    ap.add_argument("--no-balance", action="store_true",
                    help="关闭同档内的城市轮转（默认开启：本地与外地岗位交替出场）")
    ap.add_argument("--min-salary-k", type=float,
                    default=float(USER_PROFILE.get("min_salary_k") or 0),
                    help="薪资上限低于该值(K)的岗位直接跳过；面议不受影响"
                         "（默认取画像 min_salary_k，0=不限）")
    ap.add_argument("--skip-unknown-activity", action="store_true",
                    help="严格模式：详情页读不出活跃度的岗也跳过（只投确认活跃的）")
    ap.add_argument("--max-activity-days", type=int, default=None,
                    help="招聘者超过多少天不活跃就跳过，0=不限制（默认读画像 boss_activity）")
    ap.add_argument("--state-dir", default=DEFAULT_STATE_DIR, help="候选池/台账目录")
    ap.add_argument("--exclude-ledger", default="",
                    help="额外排除的台账（逗号分隔）。多账号共用候选池时，"
                         "指向另一账号的 deliver_ledger.jsonl，避免两个号投同一个 HR")
    ap.add_argument("--recycle-days", type=int, default=0,
                    help="把本账号 N 天以前投过的岗位重新纳入候选（0=不回收）。"
                         "池子投穿后，老岗位的 HR 若还在活跃，值得再打一次招呼")
    ap.add_argument("--dry-run", action="store_true",
                    help="只做卡片层筛选与排序，打印将要投的清单，不打开浏览器、不投递")
    ap.add_argument("--keep-tabs", action="store_true", help="结束后不关标签页（默认会关）")
    args = ap.parse_args()

    paths = Paths(args.state_dir)
    paths.ensure()
    rules = sel.get_rules()
    CLICK_GAP[0] = float(delivery.get("click_gap_seconds") or 1.6)

    prof_act = (USER_PROFILE.get("boss_activity") or {})
    if args.max_activity_days is None:
        max_activity_days = int(prof_act.get("max_inactive_days") or 7) \
            if prof_act.get("enabled", True) else 0
        if prof_act.get("hard_filter") is False:
            max_activity_days = 0
    else:
        max_activity_days = args.max_activity_days

    prog = ProgressManager(paths.progress).load()
    extra_ledgers = [os.path.expanduser(x.strip())
                     for x in (args.exclude_ledger or "").split(",") if x.strip()]
    _ledger_done, _recycled = read_ledger_ids(paths, extra_ledgers, args.recycle_days)
    done = (set(prog.delivered_ids) | _ledger_done) - _recycled
    if _recycled:
        print("[回收] {0} 个 {1} 天以前投过的岗位重新纳入候选".format(
            len(_recycled), args.recycle_days))
    if extra_ledgers:
        print("[排除] 已合并 {0} 份外部台账：{1}".format(
            len(extra_ledgers), ", ".join(os.path.basename(x) for x in extra_ledgers)))
    cards, cands, dropped, tier_cnt = build_candidates(
        paths, done, rules, args.limit, args.min_salary_k, not args.no_balance)

    print("[状态] 画像 {0}｜候选池原始 {1} 条｜台账已成功 {2} 单".format(
        USER_PROFILE.get("user_name") or "-", len(cards), prog.delivered_count))
    print("[状态] 状态目录 {0}".format(paths.dir))
    print_plan(cands, dropped, tier_cnt, rules, top=40)

    if args.dry_run:
        print("\n[dry-run] 以上是卡片层筛选结果，未打开浏览器、未投任何岗位。")
        print("[dry-run] 确认无误后去掉 --dry-run 正式执行。")
        return

    if not cands:
        print("\n[×] 没有可投候选。先采集一批：")
        print("    python scripts/card_collector.py --pages 2")
        sys.exit(2)

    if not wb.health_check():
        print("\n[×] 连不上浏览器扩展（127.0.0.1:10086）。")
        print("    1) 确认 Kimi WebBridge 已启动；2) 浏览器已登录 BOSS直聘；")
        print("    3) 跑 python scripts/env_check.py 看具体哪项没通过。")
        sys.exit(3)

    from scripts import cleanup
    for i in range(1, args.workers + 1):
        cleanup.register_session("{0}-w{1}".format(wb.SESSION, i))

    state = State(args.budget, tier3_max=args.tier3_max)
    pm_lock = threading.Lock()
    tasks = list(cands[:args.limit])
    print("\n[启动] 目标 {0} 单｜{1} 个并发｜扫描上限 {2}｜活跃度阈值 {3}".format(
        args.budget, args.workers, len(tasks),
        "{0}天".format(max_activity_days) if max_activity_days else "不限"))

    threads = [threading.Thread(target=worker,
                                args=(i + 1, tasks, state, paths, prog, pm_lock,
                                      rules, max_activity_days, args.skip_unknown_activity),
                                daemon=True)
               for i in range(args.workers)]
    for t in threads:
        t.start()

    while any(t.is_alive() for t in threads):
        time.sleep(15)
        print("  · {0} 剩余候选 {1}".format(stats_line(state), len(tasks)), flush=True)
        if args.minutes and (time.time() - state.t0) / 60 > args.minutes:
            print("  [time] 到达时间上限，正在收尾", flush=True)
            state.stop.set()
            break
        if not tasks and state.ok < args.budget:
            _dn, _rc = read_ledger_ids(paths, extra_ledgers, args.recycle_days)
            done_now = (set(prog.delivered_ids) | _dn) - _rc
            _cards, more, _d, _t = build_candidates(paths, done_now, rules, 0)
            more = [c for c in more if c["jobId"] not in state.used]
            if more:
                with state.lock:
                    tasks.extend(more)
                    tasks.sort(key=lambda x: (x["tier"], sel.city_rank(x.get("city"), rules),
                                              -float(x.get("salary_max_k") or 0)))
                    for c in more:
                        state.used.add(c["jobId"])
                print("  [reload] 补充候选 {0} 条".format(len(more)), flush=True)
                continue
            state.idle_rounds += 1
            if state.idle_rounds >= 8:
                print("  [empty] 候选耗尽", flush=True)
                break
            print("  [wait] 候选耗尽，等待采集补货…（{0}/8）".format(state.idle_rounds), flush=True)
            time.sleep(15)

    state.stop.set()
    for t in threads:
        t.join(timeout=20)

    print("\n===== 汇总 =====")
    print(stats_line(state))
    print("本轮成功 {0} 单（兜底档 {1} 单），台账累计 {2} 单".format(
        state.ok, state.t3_ok, prog.delivered_count))
    print("台账：{0}".format(paths.ledger))

    if not args.keep_tabs:
        for i in range(1, args.workers + 1):
            try:
                dd.close_detail_tab(session="{0}-w{1}".format(wb.SESSION, i))
            except Exception:
                pass
        print("已关闭本轮标签页。整轮任务结束后建议再跑一次：")
        print("    python scripts/cleanup.py          # 关残留标签页 + 清中间文件")
        print("    python scripts/serial_loop.py --step finish   # 生成投递汇总.html")


if __name__ == "__main__":
    main()
