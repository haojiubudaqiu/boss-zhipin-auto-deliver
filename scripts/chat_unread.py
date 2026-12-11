#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""巡检 BOSS 未读消息，找出「我们漏看的重要消息」并出一份报告。

用户口径（2026-12-11）：
    - 只看最近 N 天（默认 7 天）
    - 只看**未读**（左侧「未读」栏里有、头像上方有红色徽章）
    - 与 C++ 开发完全不相关的不用管（物流/骑手/主播/房产/教培/群发广告）
    - 对方明确拒绝的不用管（"不太合适""已招满""祝您找到理想工作"）
    - **只出报告，不回复任何人的消息**

三个关键事实（都是实测出来的，改代码前先看）：

1) 未读徽章是 `.figure .notice-badge`（含数字），没未读时该位置是空的
   `<!---->` 注释位。所以「有徽章」= `li.querySelector('.notice-badge')` 非空。

2) 「未读」栏是 `.label-list ul li:nth-child(2)`，点它之后 `.user-list`
   只剩未读会话，不用逐行判断徽章。实测账号1 有 166 条。
   注意这个 tab 的 `(99+)` 只是封顶显示，真实条数要滚到底才知道。

3) `.message-status` 非空 = **我方最后发的消息**（挂着 [送达]/[已读]）。
   为空 = 最后一条是对方发的 = **我们没回** —— 这才是「漏看」的正确定义。
   实测 166 条未读里,144 条是对方最后说的。

判定分两级：
    列表层（只看最后一条消息）→ 剔掉行业不相关/群发广告，成本几乎为零
    会话层（打开读完整对话）→ 才判是不是约面试/机试/要简历这类真该处理的事

用法：
    python chat_unread.py --dry-run        # 只统计，不打开任何会话
    python chat_unread.py --days 7         # 默认 7 天
    python chat_unread.py --limit 20       # 只精读前 20 条（调试用）
    python chat_unread.py --state-dir ~/.boss_zhipin_deliver/acc2
"""

import argparse
import datetime
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import chat_resume as cr
import webbridge_client as w

# 采集时多带一个 badge 字段（原采集器没有未读徽章）
GRAB_UNREAD = """JSON.stringify((() => {
  const c = document.querySelector('.user-list-content');
  if (!c) return [];
  const cr0 = c.getBoundingClientRect();
  const st = c.scrollTop;
  const items = [...document.querySelectorAll('.user-list li')];
  if (!items.length) return [];
  const rh = items[0].getBoundingClientRect().height || 78;
  return items.map(li => {
    const q = s => { const e = li.querySelector(s); return e ? e.innerText : ''; };
    const sp = li.querySelectorAll('.name-box span');
    const stx = li.querySelector('.message-status');
    const bd = li.querySelector('.notice-badge');
    const r = li.getBoundingClientRect();
    return {
      idx: Math.round((st + (r.top - cr0.top)) / rh),
      px: Math.round(st + (r.top - cr0.top)),
      t: q('.time'),
      nm: q('.name-text'),
      co: sp.length > 1 ? sp[1].innerText : '',
      role: sp.length > 2 ? sp[2].innerText : '',
      status: stx ? stx.innerText.trim() : '',
      msg: q('.last-msg-text'),
      badge: bd ? (bd.innerText || '1') : ''
    };
  });
})())"""

UNREAD_TAB = ".label-list ul li:nth-child(2)"

# 系统通知（简历被接收/招呼建联），不是对方在说话
SENT_HINTS = ("附件简历已发送", "您的简历已发送", "预览附件简历", "已发送给Boss",
              "点击查看附件", "附件简历请求已发送")

# ---------------------------------------------------------------- 判定词表

# 明确拒绝：对方已经把话说死了，再花时间没有意义
REJECT = ("不太合适", "不合适", "不适合", "不匹配", "不够匹配", "不完全匹配",
          "不完全符合", "不太符合", "暂不匹配", "暂时不匹配", "没有匹配",
          "已招满", "招满了", "已经招到", "招到人了", "岗位已关闭", "职位已关闭",
          "暂时没有", "暂时不招", "没有名额", "没名额", "名额已满",
          "祝您找到", "祝您早日", "希望您早日", "祝您求职", "祝工作顺利",
          "后续有合适", "有合适机会", "保持联系", "很遗憾", "非常抱歉",
          "抱歉，", "不好意思", "暂时与该职位", "暂不考虑", "不感兴趣",
          "已读不回", "拒绝了您的发送请求", "对方拒绝")

# 需要立刻处理的动作信号：任何一个命中都值得人工看一眼
HOT = ("面试", "面谈", "机试", "笔试", "技术面", "现场", "复试", "初试", "一面",
       "二面", "终面", "一面", "到岗", "入职", "什么时候能", "何时能",
       "加微信", "微信号", "加我微信", "电话", "手机号", "联系方式", "留个电话",
       "发一份简历", "发简历", "简历发", "发份简历", "附件简历", "简历给我",
       "薪资", "待遇", "谈薪", "offer", "录用", "通过了", "录取",
       "明天", "后天", "今天下午", "上午", "下午", "几点", "周一到", "本周",
       "地址", "地点", "公司地址", "来公司", "线下面", "视频面", "电话面",
       "方便来", "安排一下", "确认一下", "麻烦回复", "请回复", "等你回复",
       "题库", "备考", "测评", "性格测试", "入职材料", "背调", "体检")

# 值得跟进但不是急事：技术岗主动打招呼、问意向
MED = ("方便聊", "可以聊", "聊聊", "有兴趣", "感兴趣", "有意向", "考虑一下",
       "考虑的话", "看看机会", "换工作", "看新机会", "觉得蛮合适", "蛮符合",
       "挺符合", "很匹配", "联系推荐", "推荐给你", "可以推荐", "期待和你聊",
       "期待和您聊")

# 技术岗特征（公司/岗位/消息任一处命中，说明这条消息至少沾开发）
TECH = ("c++", "cpp", "c语言", "c#", "java", "python", "golang", "go语言",
        "开发", "研发", "后端", "服务端", "客户端", "嵌入式", "驱动", "内核",
        "算法", "音视频", "图形", "渲染", "架构", "软件", "程序", "linux",
        "qt", "固件", "bsp", "sdk", "引擎", "编译", "dpdk", "fpga")

# 带具体时间点的句子最有价值：说明对方给了明确安排
TIME_RE = re.compile(r"(今[天日]|明[天日]|后[天日]|周[一二三四五六日末]|下?周[一二三四五六日]|"
                     r"\d{1,2}[月/]\d{1,2}|\d{1,2}[点时]|\d{1,2}:\d{2}|上午|下午|晚上)")


def log(msg):
    print(msg, flush=True)


def hits(text, words):
    t = (text or "").lower()
    return [x for x in words if x in t]


def pick_url(text, limit=2):
    """从消息里捞出链接（有的 HR 让「点链接自投」）。"""
    urls = re.findall(r"https?://[^\s，。；、）)】\"']+", text or "")
    return urls[:limit]


# ---------------------------------------------------------------- 列表层

def open_unread_tab():
    """切到「未读」栏。返回 True 表示切换成功（或本来就在该栏）。"""
    try:
        cur = w.evaluate("""(() => {
          const ul = document.querySelector('.label-list ul');
          if (!ul) return -1;
          const li = ul.children[1];
          return li && /(^| )selected( |$)/.test(li.className) ? 1 : 0;
        })()""")
        if str(cur) == "1":
            return True
    except Exception:
        pass
    try:
        r = w.api("click", {"selector": UNREAD_TAB})
        if r.get("ok"):
            time.sleep(1.6)
            return True
    except Exception as e:
        log("  [!] 点「未读」栏失败：%s" % e)
    return False


def collect_unread():
    """采集未读栏里的全部会话（虚拟列表，靠绝对像素跳读）。"""
    cr.GRAB_INDEXED = GRAB_UNREAD
    cr.scroll_top()
    chats = cr.collect_chats(max_rounds=120)
    # 兜底：万一 tab 没切成功，按徽章过滤
    return [c for c in chats if (c.get("badge") or "").strip()]


def list_level(row, days):
    """列表层判断：只看最后一条消息，成本为零。返回 (是否保留, 原因)。"""
    d = cr.days_ago(row.get("t"))
    if d is None:
        return False, "时间读不出"
    if d > days:
        return False, "超%d天" % days
    if (row.get("status") or "").strip():
        return False, "我方已回（最后一条是我方）"
    # 系统通知不是对方在说话：实测未读栏里一大半是
    # 「对方已同意，您的附件简历已发送给对方」「您正在与Boss张女士沟通」，
    # 这些是简历被接收 / 招呼建联的提示，不代表漏看了什么
    if any(h in (row.get("msg") or "") for h in cr.SYSTEM_HINTS):
        return False, "系统通知"
    if any(h in (row.get("msg") or "") for h in SENT_HINTS):
        return False, "系统通知（简历已发）"
    bad = cr.industry_skip(row)
    if bad:
        return False, bad
    if hits(row.get("msg"), REJECT):
        return False, "对方明确拒绝"
    return True, ""


# ---------------------------------------------------------------- 会话层

def read_chat(row):
    """打开会话，返回 [(who, text)]，who ∈ friend / me / sys。

    坑（12-11 踩过）：`.chat-record` 的 innerText 会把历史消息、系统通知、
    页面按钮文字（"电话联系TA""点击预览附件简历"）全揉在一起，
    拿它直接做关键词判断 → 12 条里 11 条判成「需要处理」，全是误报。
    真正可靠的是 `.im-list` 下每个 `.message-item` 的 class：
    `item-friend` 对方 / `item-myself` 我方 / `item-system` 系统。
    """
    ok, why = cr.open_chat(row)
    if not ok:
        return [], why
    for _ in range(14):
        items = bubble_items()
        if items:
            return items, ""
        time.sleep(0.2)
    return [], "会话记录读不到"


BUBBLE_JS = """JSON.stringify((() => {
  const il = document.querySelector('.chat-record .im-list');
  if (!il) return [];
  return [...il.children].map(k => {
    const c = (k.className || '').toString();
    const who = c.indexOf('item-friend') >= 0 ? 'friend'
              : c.indexOf('item-myself') >= 0 ? 'me'
              : c.indexOf('item-system') >= 0 ? 'sys' : 'other';
    return {who: who, txt: (k.innerText || '').trim()};
  });
})())"""


def bubble_items():
    try:
        return json.loads(cr.js(BUBBLE_JS) or "[]")
    except Exception:
        return []


# 页面噪声：这些是按钮/运营卡片的文字，不是对方说的话，但会被 item-friend 带出来
NOISE = ("PK情况", "投递情况", "竞争者", "查看详细分析", "电话联系TA",
         "点击预览", "查看附件", "已读", "送达")


def grade(row, items):
    """会话层分级：返回 (等级, 证据列表, 一句话摘要)。

    只看**对方说的**（item-friend），且以最近 3 条为主——对方可能先说
    「有兴趣吗」后说「已招满」，拿全文判断就会把拒信当成机会。

    HOT  需要你立刻处理：约面试/机试安排/要简历电话/谈薪资
    MED  值得跟进：技术岗 HR 主动搭话、问意向
    COLD 可以不理：明确拒绝、纯群发、与开发无关、我方已回
    """
    def clean(xs):
        return [x for x in xs
                if (x.get("txt") or "").strip()
                and not any(n in x["txt"] for n in NOISE)]

    seq = clean([x for x in items if x.get("who") in ("friend", "me")])
    friend = [x["txt"] for x in clean([x for x in items if x.get("who") == "friend"])]
    if not friend:
        return "COLD", ["对方没有实质发言"], "对方没说话"

    last_i = max(i for i, x in enumerate(seq) if x["who"] == "friend")
    if any(x["who"] == "me" for x in seq[last_i + 1:]):
        return "COLD", ["我方已回复"], "我们回过了，不算漏看"

    recent = " ".join(friend[-3:])
    # 列表层只能看到最后一条短句，全会话读进来才看得全——
    # 「海雀智选」那种主播群发，列表里只说「你好，看了你的经历」，
    # 打开才看到「提成36%」「日结」「保底」，必须在这一层再过一遍行业词
    _r = dict(row)
    _r["msg"] = recent
    bad = cr.industry_skip(_r)
    if bad:
        return "COLD", [bad.split("（")[0]], friend[-1][:60]
    hot = hits(recent, HOT)
    rej = hits(recent, REJECT)
    tech = hits(" ".join([row.get("co") or "", row.get("role") or "",
                          row.get("msg") or "", recent]), TECH)

    if rej and not hot:
        return "COLD", ["拒绝：%s" % rej[0]], friend[-1][:60]
    if hot:
        if rej and len(hot) <= 1:
            return "COLD", ["拒绝：%s" % rej[0]], friend[-1][:60]
        ev = hot[:4]
        tm = TIME_RE.findall(recent)
        if tm:
            ev.append("提到时间：%s" % tm[0])
        if pick_url(recent):
            ev.append("含链接")
        return "HOT", ev, brief(friend, hot)
    if tech and hits(recent, MED):
        return "MED", (tech[:2] + hits(recent, MED)[:2]), brief(friend, MED)
    # MED 不强制要求技术词：行业黑名单已经在这之前把主播/物流/房产筛掉了，
    # 「云和恩墨：看过你的简历，觉得蛮合适的，期待和你聊一下」「华为OD：考虑的话
    # 这边可以联系推荐」这类公司名干干净净、但明显是技术岗在搭话的消息，
    # 要求必须出现 "c++/开发/嵌入式" 会整片漏掉。
    if hits(recent, MED):
        return "MED", hits(recent, MED)[:3], brief(friend, MED)
    if tech:
        return "MED", tech[:2], brief(friend, [])
    return "COLD", [], friend[-1][:60]


def brief(friend, keys, width=90):
    """取对方最后说的、且命中关键词的那一句。"""
    for p in reversed(friend):
        if not keys or any(k in p for k in keys):
            return p.replace("\n", " ")[:width]
    return friend[-1].replace("\n", " ")[:width]


# ---------------------------------------------------------------- 累积存档

def seen_key(r):
    return "%s|%s" % ((r.get("nm") or "").strip(), (r.get("co") or "").strip()[:8])


def load_seen(sdir):
    p = os.path.join(sdir, "unread_seen.json")
    if not os.path.exists(p):
        return {}
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return {}


def save_seen(sdir, seen):
    """巡检会把会话标记成已读，下次就采不到了。

    所以每轮结果必须落盘累积，否则「今天判成重要、明天已读消失」的消息
    就彻底没人知道了。
    """
    # 超过 21 天的清掉，只留一屏量
    cut = (datetime.datetime.now() - datetime.timedelta(days=21)).isoformat()
    seen = {k: v for k, v in seen.items() if (v.get("last_seen") or "") >= cut}
    json.dump(seen, open(os.path.join(sdir, "unread_seen.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    return seen


# ---------------------------------------------------------------- 报告

def advice(ev, grade):
    """根据命中的证据给一句「该干什么」，别让人自己再想一遍。"""
    s = " ".join(ev)
    if "机试" in s or "笔试" in s or "题库" in s:
        return "有笔试/机试安排，按对方要求准备"
    if "面试" in s or "现场" in s or "复试" in s:
        return "对方约面试，尽快回复确认时间"
    if "薪资" in s or "待遇" in s or "谈薪" in s:
        return "对方在谈薪，回复你的期望"
    if "简历" in s or "附件" in s:
        return "对方要简历，发最新版附件"
    if "微信" in s or "电话" in s or "联系" in s:
        return "对方要联系方式，回一个能接通的"
    if grade == "MED":
        return "技术岗在搭话，值得回一句"
    return "看一眼，需要就回"


def build_html(rows, account, days, out_path, leftover=(), total=0):
    hot = [r for r in rows if r["grade"] == "HOT"]
    med = [r for r in rows if r["grade"] == "MED"]
    cold = [r for r in rows if r["grade"] == "COLD"]
    lhot = [r for r in leftover if r.get("grade") == "HOT"]
    lmed = [r for r in leftover if r.get("grade") == "MED"]
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    def card(r, cls):
        ev = "".join("<span class='tag'>%s</span>" % esc(x) for x in r["ev"][:5])
        adv = advice(r.get("ev") or [], r.get("grade"))
        return ("<div class='row %s'><div class='l'><div class='co'>%s</div>"
                "<div class='nm'>%s · %s</div></div>"
                "<div class='m'><div class='msg'>%s</div><div class='ev'>%s</div>"
                "<div class='adv'>→ %s</div></div>"
                "<div class='r'>%s</div></div>"
                % (cls, esc(r["co"]), esc(r["nm"]), esc(r["role"]),
                   esc(r["summ"] or r["msg"]), ev, esc(adv), esc(r["t"])))

    html = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>未读重要消息巡检 · %s</title><style>
*{box-sizing:border-box}body{margin:0;background:#f5f6f8;color:#1c2028;
font:14px/1.6 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1040px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:22px;margin:0 0 6px}.sub{color:#7a8290;font-size:13px;margin-bottom:22px}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:26px}
.card{background:#fff;border-radius:12px;padding:16px 18px;box-shadow:0 1px 3px rgba(16,24,40,.06)}
.card .n{font-size:26px;font-weight:650;line-height:1.2}
.card .k{color:#7a8290;font-size:12px;margin-top:2px}
.card.h{border-left:3px solid #d92d20}.card.m{border-left:3px solid #f79009}
.card.c{border-left:3px solid #98a2b3}.card.t{border-left:3px solid #175cd3}
h2{font-size:16px;margin:26px 0 10px;display:flex;align-items:center;gap:8px}
h2 .dot{width:8px;height:8px;border-radius:50%%}
.row{display:grid;grid-template-columns:210px 1fr 74px;gap:14px;background:#fff;
border-radius:10px;padding:12px 16px;margin-bottom:8px;box-shadow:0 1px 2px rgba(16,24,40,.05)}
.row.h{border-left:3px solid #d92d20}.row.m{border-left:3px solid #f79009}
.row.c{border-left:3px solid #e4e7ec;opacity:.62}
.co{font-weight:600;font-size:13px}.nm{color:#7a8290;font-size:12px;margin-top:2px}
.msg{font-size:13px;color:#333a45}.ev{margin-top:6px}
.tag{display:inline-block;background:#eff4ff;color:#175cd3;border-radius:6px;
padding:1px 7px;font-size:11px;margin:2px 4px 0 0}
.row.h .tag{background:#fef3f2;color:#b42318}
.row.c .tag{background:#f2f4f7;color:#667085}
.r{color:#98a2b3;font-size:12px;text-align:right}
.adv{margin-top:6px;font-size:12px;color:#175cd3}
.empty{color:#98a2b3;padding:10px 2px}
.note{margin-top:26px;background:#fff;border-radius:10px;padding:14px 18px;
color:#667085;font-size:12.5px;line-height:1.75}
.note b{color:#1c2028}
</style></head><body><div class="wrap">
<h1>未读重要消息巡检</h1>
<div class="sub">%s · 最近 %d 天 · 生成于 %s · 只做判断，未回复任何消息</div>
<div class="cards">
<div class="card t"><div class="n">%d</div><div class="k">未读会话（有红标）</div></div>
<div class="card h"><div class="n">%d</div><div class="k">需要你处理</div></div>
<div class="card m"><div class="n">%d</div><div class="k">值得跟进</div></div>
<div class="card c"><div class="n">%d</div><div class="k">可以不理（本次）</div></div>
</div>
""" % (account, account, days, now, total or len(rows), len(hot) + len(lhot),
       len(med) + len(lmed), len(cold))

    html += ("<h2><span class='dot' style='background:#d92d20'></span>需要你处理（%d）</h2>"
             % (len(hot) + len(lhot)))
    html += ("".join(card(r, "h") for r in hot) if hot
             else "<div class='empty'>本次新发现 0 条。</div>")
    if lhot:
        html += ("<div class='empty' style='margin:6px 0 10px'>以下 %d 条是之前巡检就判为重要、"
                 "这次红标已消失（会话被点开过）的：</div>" % len(lhot))
        html += "".join(card(r, "h") for r in lhot)
    html += ("<h2><span class='dot' style='background:#f79009'></span>值得跟进（%d）</h2>"
             % (len(med) + len(lmed)))
    html += ("".join(card(r, "m") for r in med) if med
             else "<div class='empty'>本次新发现 0 条。</div>")
    if lmed:
        html += ("<div class='empty' style='margin:6px 0 10px'>之前巡检到、红标已消失的：</div>")
        html += "".join(card(r, "m") for r in lmed)
    html += "<h2><span class='dot' style='background:#98a2b3'></span>可以不理（%d）</h2>" % len(cold)
    html += ("".join(card(r, "c") for r in cold[:60]) if cold else "<div class='empty'>没有。</div>")

    html += """<div class="note">
<b>怎么判的：</b>先看列表最后一条消息——我方已回的、超过窗口的、行业不相关的、对方明确拒绝的，
全部在这一层就剔掉（成本几乎为零）。剩下的才逐个打开读完整对话，看有没有
「面试/机试/笔试/谈薪/要简历/要联系方式/给时间地点」这类<b>要你做出动作</b>的信号。<br>
<b>「漏看」的定义：</b>最后一条是对方说的（`.message-status` 为空），也就是我们没回。<br>
<b>注意：</b>本报告只做判断，没有回复任何人。
</div></div></body></html>"""

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return out_path


def esc(s):
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default=os.path.expanduser("~/.boss_zhipin_deliver"))
    ap.add_argument("--days", type=int, default=7, help="只看最近 N 天（默认 7）")
    ap.add_argument("--limit", type=int, default=0, help="最多精读多少条（0=不限）")
    ap.add_argument("--account", default="", help="报告标题里的账号名")
    ap.add_argument("--dry-run", action="store_true", help="只统计，不打开任何会话")
    ap.add_argument("--no-html", action="store_true", help="不生成报告文件")
    ap.add_argument("--clear-seen", action="store_true",
                    help="清空累积存档（处理完历史遗留后跑一次，之后报告只剩新消息）")
    args = ap.parse_args()

    if not w.health_check():
        log("WebBridge 不可用：先启动守护进程（kimi-webbridge start）")
        return 2

    sdir = os.path.expanduser(args.state_dir)
    os.makedirs(sdir, exist_ok=True)
    account = args.account or ("账号2" if "acc2" in sdir else "账号1")

    if args.clear_seen:
        p = os.path.join(sdir, "unread_seen.json")
        if os.path.exists(p):
            os.remove(p)
        log("已清空累积存档，报告只保留本次采集到的消息")

    if not cr.pick_tab():
        log("找不到聊天标签页：请先把 BOSS 消息页打开")
        return 2
    cr.focus_tab()
    if not open_unread_tab():
        log("[!] 没能切到「未读」栏，继续尝试按徽章过滤")
    time.sleep(1.0)

    log("采集「未读」栏…")
    t0 = time.time()
    chats = collect_unread()
    log("未读会话 %d 条（耗时 %.1fs）" % (len(chats), time.time() - t0))
    json.dump(chats, open(os.path.join(sdir, "unread_raw.json"), "w", encoding="utf-8"),
              ensure_ascii=False)

    keep, drop = [], {}
    for c in chats:
        ok, why = list_level(c, args.days)
        if ok:
            keep.append(c)
        else:
            k = re.split(r"[（，]", why)[0]
            drop[k] = drop.get(k, 0) + 1
    log("列表层筛完：进入精读 %d 条｜剔除 %s" % (len(keep), drop))

    if args.dry_run:
        log("\n--- 待精读名单（前 40）---")
        for i, c in enumerate(keep[:40], 1):
            log("  %2d. %-8s %-18s %-12s %s"
                % (i, c.get("t", ""), (c.get("co") or "")[:18],
                   (c.get("nm") or "")[:10], (c.get("msg") or "")[:40]))
        if len(keep) > 40:
            log("  … 还有 %d 条" % (len(keep) - 40))
        json.dump(keep, open(os.path.join(sdir, "unread_todo.json"), "w", encoding="utf-8"),
                  ensure_ascii=False)
        return 0

    if args.limit:
        keep = keep[:args.limit]

    rows = []
    for i, c in enumerate(keep, 1):
        items, err = read_chat(c)
        if err:
            g, ev, summ = "COLD", ["读不到会话：%s" % err[:20]], ""
        else:
            g, ev, summ = grade(c, items)
        rec = " / ".join("对方：%s" % (x["txt"] or "").replace("\n", " ")
                         for x in items if x.get("who") == "friend")[-1200:]
        rows.append({"nm": c.get("nm", ""), "co": c.get("co", ""), "role": c.get("role", ""),
                     "t": c.get("t", ""), "msg": c.get("msg", ""), "badge": c.get("badge", ""),
                     "grade": g, "ev": ev, "summ": summ, "record": rec})
        flag = {"HOT": "!!", "MED": " +", "COLD": " -"}[g]
        log("[%s] %2d/%d %-16s %-10s %s"
            % (flag, i, len(keep), (c.get("co") or "")[:16], (c.get("nm") or "")[:10],
               (summ or c.get("msg") or "")[:52]))

    json.dump(rows, open(os.path.join(sdir, "unread_report.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)

    # 累积存档：本轮打开过的会话已被置为已读，下一轮采不到，必须留档
    now_iso = datetime.datetime.now().isoformat()
    seen = load_seen(sdir)
    cur_keys = set()
    leftover = []
    for r in rows:
        k = seen_key(r)
        cur_keys.add(k)
        prev = seen.get(k) or {}
        r["last_seen"] = now_iso
        r["first_seen"] = prev.get("first_seen") or now_iso
        r["times"] = (prev.get("times") or 0) + 1
        seen[k] = r
    for k, v in seen.items():
        if k not in cur_keys and v.get("grade") in ("HOT", "MED"):
            leftover.append(v)
    save_seen(sdir, seen)

    hot = [r for r in rows if r["grade"] == "HOT"]
    med = [r for r in rows if r["grade"] == "MED"]
    log("\n精读 %d 条 → 需要你处理 %d｜值得跟进 %d｜可以不理 %d"
        % (len(rows), len(hot), len(med), len(rows) - len(hot) - len(med)))
    if leftover:
        log("另有 %d 条之前判为重要/值得跟进、本次红标已消失（会话被点开过）" % len(leftover))

    if not args.no_html:
        out = os.path.join(sdir, "未读重要消息-%s-%s.html"
                           % (account, datetime.datetime.now().strftime("%m%d-%H%M")))
        build_html(rows, account, args.days, out, leftover, total=len(chats))
        log("报告：%s" % out)

    # 收尾把列表切回「全部」，别让用户打开浏览器看到的是筛选态
    try:
        cr.js("""(()=>{const l=document.querySelector('.label-list ul li'); if(l) l.click(); return 1})()""")
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
