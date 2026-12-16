#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""遍历消息列表，给「回复过我们」的 Boss 补发最新附件简历。

判定口径（用户要求）：
    - 对方回过话就发，**不管他是感兴趣、已拒绝、还是不合适**
    - 只处理最近 N 天（默认 7 天）还有来往的对话，更早的不管
    - 已经发过简历的会话跳过，不重复骚扰
    - 我方最后一条还挂着 [送达]/[已读]、对方根本没回的，跳过

四条硬经验（改代码前先看，都是从失败里试出来的）：

1) **点击必须走扩展的 click 接口**（CDP 级可信点击）。`el.click()` 能把 selected
   类加上、事件也收到，但不会触发发送逻辑；`mouse_click` 要配合 id 打标，
   页面一重渲染标记就失效。现在的做法：先用 JS 给目标元素打 `data-wbt`
   属性，再用 `click` 传 CSS 选择器点它——一次到位。

2) **不要刷新聊天页**。页面一刷新，会话列表退回只加载 44 条，之后翻页请求
   基本不再返回（实测滚到底 scrollHeight 纹丝不动）。要挑一个已经加载满
   的标签页直接用（本脚本按 scrollHeight 选最大的那个）。

3) **发送成功的唯一判据是「会话里出现简历卡片」**，不是弹窗关没关。
   弹窗经常发出去了还开着；等弹窗关闭会大面积误判成失败。

4) **发简历按钮带 `unable` 类 = 已经发过 / 不可发**。这时候点它什么也不会发生，
   弹窗也不会开。所以先读按钮状态，比去点弹窗省 3 秒。

用法：
    python chat_resume.py --dry-run          # 只看会给谁发，不动手
    python chat_resume.py --limit 5          # 先小批量
    python chat_resume.py                     # 全量
    python chat_resume.py --days 3            # 只处理最近 3 天
    python chat_resume.py --state-dir ~/.boss_zhipin_deliver/acc2
"""

import argparse
import datetime
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import webbridge_client as w

CHAT_URL = "https://www.zhipin.com/web/geek/chat"

# 列表最后一条出现这些字样 = 简历已经发过
SENT_HINTS = ("附件简历已发送", "预览附件简历", "您的简历已发送", "点击预览",
              "已发送给Boss", "点击查看附件", "附件简历请求已发送")
# 系统提示，不是对方真说话
SYSTEM_HINTS = ("您正在与Boss", "对方已同意", "以上是打招呼的内容", "简历请求已发送")
# 会话里出现这个 = 我们的简历卡片（核验发送成功就靠它）
RESUME_CARD = "预览附件简历"
RESUME_SENT_CARD = ("附件简历已发送", "您的附件简历已发送给对方", "点击预览附件简历")

RESUME_FILE_RE = re.compile(r"\.pdf\b|\.docx?\b", re.I)

GRAB_ROWS = """JSON.stringify([...document.querySelectorAll('.user-list li')].map(li => {
  const q = s => { const e = li.querySelector(s); return e ? e.innerText : ''; };
  const sp = li.querySelectorAll('.name-box span');
  const st = li.querySelector('.message-status');
  return {
    t: q('.time'),
    nm: q('.name-text'),
    co: sp.length > 1 ? sp[1].innerText : '',
    role: sp.length > 2 ? sp[2].innerText : '',
    status: st ? st.innerText.trim() : '',
    msg: q('.last-msg-text')
  };
}))"""

# 带绝对下标的抓取：列表是虚拟滚动（44 个复用节点 + 78px 行高），
# 行在整体列表里的位置 = (scrollTop + 行顶相对容器顶) / 行高，可以直接算出来，
# 后面「跳转到某一行」就不用一屏屏找了。
GRAB_INDEXED = """JSON.stringify((() => {
  const c = document.querySelector('.user-list-content');
  if (!c) return [];
  const cr = c.getBoundingClientRect();
  const st = c.scrollTop;
  const items = [...document.querySelectorAll('.user-list li')];
  if (!items.length) return [];
  const rh = items[0].getBoundingClientRect().height || 78;
    return items.map(li => {
    const q = s => { const e = li.querySelector(s); return e ? e.innerText : ''; };
    const sp = li.querySelectorAll('.name-box span');
    const stx = li.querySelector('.message-status');
    const r = li.getBoundingClientRect();
    return {
      idx: Math.round((st + (r.top - cr.top)) / rh),
      px: Math.round(st + (r.top - cr.top)),
      t: q('.time'),
      nm: q('.name-text'),
      co: sp.length > 1 ? sp[1].innerText : '',
      role: sp.length > 2 ? sp[2].innerText : '',
      status: stx ? stx.innerText.trim() : '',
      msg: q('.last-msg-text')
    };
  });
})())"""


METRICS_JS = """JSON.stringify((() => {
  const c = document.querySelector('.user-list-content');
  const li = document.querySelector('.user-list li');
  return c ? {st: Math.round(c.scrollTop), sh: Math.round(c.scrollHeight),
              ch: Math.round(c.clientHeight), rowh: li ? Math.round(li.getBoundingClientRect().height) : 78,
              rows: document.querySelectorAll('.user-list li').length} : {err: 1};
})())"""


def log(msg):
    print(msg, flush=True)


def js(code):
    return str(w.evaluate(code) or "")


def page_hidden():
    return js("document.hidden") in ("True", "true")


def focus_tab():
    """让标签页「可见」但又不抢用户焦点。

    这是整件事里最隐蔽的一个坑：标签页被切到后台后 document.hidden = true，
    聊天记录区直接渲染成空（.chat-record 长度 0），「发简历」按钮还会带上
    unable 类——所有状态判断全错，表现为「明明没发过却说不可发」。
    Page.bringToFront 走的是 focus emulation：页面照常渲染、照常接收真实输入，
    但不会把用户的窗口切走。
    """
    if not page_hidden():
        return True
    try:
        w.api("cdp", {"method": "Page.bringToFront"})
        time.sleep(0.4)
        return not page_hidden()
    except Exception:
        return False


def metrics():
    try:
        return json.loads(js(METRICS_JS))
    except Exception:
        return {"err": 1}


def click(selector, retries=2):
    """扩展级可信点击。返回 True 表示真的点到了元素。"""
    for i in range(retries):
        try:
            r = w.api("click", {"selector": selector})
        except Exception:
            time.sleep(0.7)
            continue
        if r.get("ok") and (r.get("data") or {}).get("success"):
            return True
        if not r.get("ok"):
            time.sleep(0.6)
            continue
        return False
    return False


def wait_until(fn, timeout=2.0, interval=0.25):
    """轮询直到条件成立，返回 (是否成立, 耗时)。比固定 sleep 快也稳。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if fn():
                return True, time.time() - t0
        except Exception:
            pass
        time.sleep(interval)
    return False, time.time() - t0


# ---------------------------------------------------------------- 标签页

def chat_tabs():
    r = w.api("list_tabs")
    tabs = (r.get("data") or {}).get("tabs") or []
    return [t for t in tabs if "/web/geek/chat" in (t.get("url") or "")]


def ensure_session():
    """保证会话绑着一个聊天标签页。

    坑：`attach_tab` 在浏览器没把 BOSS 页放在前台时会卡死（扩展要抢焦点），
    所以先试一次 evaluate，能用就别 attach；用不了再 find_tab(active)/navigate。
    """
    try:
        if str(w.evaluate("1")) == "1":
            return True
    except Exception:
        pass

    try:
        r = w.api("find_tab", {"url": CHAT_URL, "active": True})
        if r.get("ok") and str(w.evaluate("1")) == "1":
            return True
    except Exception:
        pass

    try:
        r = w.api("navigate", {"url": CHAT_URL})
        if r.get("ok"):
            time.sleep(5)
            return str(w.evaluate("1")) == "1"
    except Exception:
        pass
    return False


def activate(tab_id, retries=3):
    """把标签页切到前台（不要 attach，见 ensure_session 里的坑）。"""
    for _ in range(retries):
        try:
            r = w.api("activate_tab", {"tabId": tab_id})
            if r.get("ok"):
                time.sleep(0.35)
                return True
        except Exception:
            pass
        time.sleep(0.4)
    return False


def pick_tab():
    """确认会话已绑到某个聊天标签页。

    注意：不要主动关标签页——扩展的会话可能正绑在其中一个上，关错了
    后面所有 evaluate 都会返回空。多余的标签页由用户/收尾脚本处理。
    """
    if not ensure_session():
        return None
    tabs = chat_tabs()
    if not tabs:
        return None
    keep = next((t for t in tabs if t.get("active")), tabs[0])
    return keep.get("tabId")


# ---------------------------------------------------------------- 列表滚动

def scroll_top():
    js("""(() => {const c = document.querySelector('.user-list-content');
      if (c) {c.scrollTop = 0; c.dispatchEvent(new Event('scroll', {bubbles: true}));} return 1;})()""")
    time.sleep(0.35)


def scroll_by(delta):
    raw = js("""(() => {const c = document.querySelector('.user-list-content');
      if (!c) return '0'; const b = c.scrollTop;
      c.scrollTop = b + (%d); c.dispatchEvent(new Event('scroll', {bubbles: true}));
      return String(c.scrollTop - b);})()""" % int(delta))
    try:
        return float(raw)
    except Exception:
        return 0.0


def scroll_bottom():
    js("""(() => {const c = document.querySelector('.user-list-content');
      if (c) {c.scrollTop = c.scrollHeight; c.dispatchEvent(new Event('scroll', {bubbles: true}));}
      return 1;})()""")


# ---------------------------------------------------------------- 采集

def grab_rows():
    try:
        return json.loads(js(GRAB_ROWS) or "[]")
    except Exception:
        return []


def load_all_pages(max_loads=30, rowh=78):
    """先把会话列表翻到底（每翻一次多加载 100 条），翻完才能按下标跳读。

    返回 (条数, scrollHeight)。
    """
    last, still = -1, 0
    for i in range(max_loads):
        m = metrics()
        sh = m.get("sh") or 0
        scroll_bottom()
        time.sleep(1.15)
        m2 = metrics()
        sh2 = m2.get("sh") or 0
        if sh2 <= sh + rowh * 5:
            still += 1
            if still >= 2:
                break
        else:
            still = 0
        last = sh2
    return (metrics().get("sh") or 0) // rowh, metrics().get("sh") or 0


def collect_chats(max_rounds=200, quiet_rounds=3):
    """整列扫一遍，给每个会话记下它的绝对下标（用于后面直接跳转）。

    列表是虚拟滚动：44 个复用节点、行高 78px，直接设置 scrollTop 就能让任意
    位置的行渲染出来。所以先翻页把全部会话加载出来，再按 30 行一步跳着读，
    1100 条会话 30 秒左右读完、一条不漏——比一屏屏挪快一个量级，也完整得多。
    """
    scroll_top()
    n, sh = load_all_pages()
    log("  列表已加载 %d 条会话（高 %d）" % (n, sh))

    seen = {}
    m = metrics()
    rowh = m.get("rowh") or 78
    step = int(rowh * 30)
    pos, prev_sig = 0, None

    for rnd in range(max_rounds):
        sh = m.get("sh", 0)
        pos = min(pos, max(0, sh - (m.get("ch") or 528)))
        js("""(() => {const c = document.querySelector('.user-list-content');
          c.scrollTop = %d; c.dispatchEvent(new Event('scroll', {bubbles: true})); return 1;})()""" % pos)

        t0, rows = time.time(), []
        while time.time() - t0 < 1.2:
            rows = grab_indexed()
            sig = tuple((r["idx"], r["nm"]) for r in rows)
            if sig != prev_sig:
                prev_sig = sig
                break
            time.sleep(0.1)

        before = len(seen)
        for r in rows:
            if (r.get("nm") or "").strip() and r["px"] not in seen:
                seen[r["px"]] = r

        if (rnd + 1) % 6 == 0 or len(seen) < 80:
            log("  采集 %2d：偏移 %6d/%6d，累计 %4d 条" % (rnd + 1, pos, sh, len(seen)))

        if pos >= sh - (m.get("ch") or 528) - 10:
            if len(seen) == before:
                quiet_rounds -= 1
                if quiet_rounds <= 0:
                    break
            else:
                quiet_rounds = 3
        pos += step
        m = metrics()

    uniq = []
    for px in sorted(seen.keys()):
        c = dict(seen[px])
        c["px"] = px
        uniq.append(c)

    # 同名同公司只留一条（同一个人可能因为消息变化出现两个位置）
    out, hit = [], set()
    for c in uniq:
        key = led_key(c["nm"], c["co"])
        if key in hit:
            continue
        hit.add(key)
        out.append(c)
    return out


# ---------------------------------------------------------------- 时间

def parse_when(t, today=None):
    today = today or datetime.date.today()
    t = (t or "").strip()
    if not t:
        return None
    if re.match(r"^\d{1,2}:\d{2}$", t):
        return today
    if "昨天" in t:
        return today - datetime.timedelta(days=1)
    if "前天" in t:
        return today - datetime.timedelta(days=2)
    m = re.match(r"^(\d{1,2})月(\d{1,2})日$", t)
    if m:
        try:
            d = datetime.date(today.year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
        return d if d <= today else datetime.date(today.year - 1, d.month, d.day)
    m = re.match(r"^(\d{1,2})[-/](\d{1,2})$", t)
    if m:
        try:
            d = datetime.date(today.year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
        return d if d <= today else datetime.date(today.year - 1, d.month, d.day)
    m = re.match(r"^(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", t)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def days_ago(t):
    d = parse_when(t)
    return None if d is None else (datetime.date.today() - d).days


# ---------------------------------------------------------------- 行业过滤

# 教培 / 人力中介 / 直播传媒这类公司，投了纯属浪费（用户明确要求不发）
EXCLUDE_CO = ("教育", "培训", "学院", "学校", "学堂", "辅导", "考研", "职教",
              "教辅", "中学", "小学", "幼儿园", "大学", "技工学校", "人才服务",
              "劳务", "人力资源", "人力", "中介", "传媒", "互娱", "文化传播",
              "快递", "物流", "快运", "生鲜", "零售", "超市", "门店",
              "经纪", "置业", "地产", "房产", "物业", "保险", "小额贷款",
              # 零售/餐饮/服务业：这批名字里根本不带"科技/软件"，只能靠行业词拦
              # （实测 12-11 漏进：盒马鲜生、喜茶、房屋租赁、电竞、0元入职招工）
              "盒马", "喜茶", "瑞幸", "奈雪", "蜜雪", "茶饮", "奶茶", "餐饮",
              "食品", "便利店", "百货", "商超", "服饰", "服装", "电器", "家电",
              "汽车销售", "4s店", "租赁", "房屋", "公寓", "租房",
              "电竞", "影视", "娱乐", "文化", "酒店", "旅游", "健身", "美容",
              # 机电设备销售/维修类（12-14 漏进「重庆迈鸿机电设备」自动回复）
              "机电设备", "机械设备", "自动化设备")
# 硬排除：这类消息一看就不是 C++ 开发岗，**无条件**跳，不看技术词。
# 为什么要单独一层：`TECH_HINTS` 里的「编程」「软件」会把教培护住——
# 「大型乐高机器人编程中心，开设少儿编程课程」命中「编程」，于是被当成技术岗放行；
# 「执行甲方营销方案做互联网产品推广」这种也被「软件」类词带过去。
# 实测 12-11 的 26 条待发名单里，这类混进了 4 条。
HARD_SKIP_MSG = ("营销方案", "推广", "乐高", "少儿编程", "机器人编程",
                 "编程中心", "培训中心", "课程", "招生", "试听", "体验课",
                 "大模型评测", "拎包入住", "空调冰箱", "宿舍", "包吃",
                 # 零售/仓储/配送岗：岗位名本身就说明不是开发
                 "上架员", "上架", "分拣", "打包员", "理货", "收银", "导购",
                 "促销员", "店员", "营业员", "店员", "店长",
                 "骑手", "外卖", "配送员", "装卸", "搬运",
                 # 仓库/物流操作岗（实测 12-12 漏进「重庆仓中供应链·高位叉车工」，
                 # 公司名只带「供应链」，行业词拦不住，只能靠消息里的岗位名）
                 "叉车", "仓管", "库管", "搬运工", "装卸工", "分拣员",
                 # 弱电/施工类工程岗（实测 12-14 漏进「俱进科技·弱电工程师」）
                 "弱电", "综合布线", "安防监控", "门禁", "一卡通",
                 # 招工话术：这类群发广告不看岗位名也能认出来
                 "押金", "0元入职", "零元入职", "无需押金", "提供车", "车吃住",
                 "包住宿", "提供住宿", "常年大量用人", "客源稳定", "轻松岗位",
                 "换份工作", "找到工作了吗", "有意向换", "收入稳定", "长白班",
                 # AI 数据/评测类岗位：挂着"人工智能科技"的壳，实际是标注/评测
                 "ai训练", "评测体系", "数据标注", "标注员", "评测员",
                 # 教培/兼职辅导话术（公司名截断成"营口市鲅鱼圈区正..."时只能靠消息拦）
                 "补习班", "兼职老师", "保研辅导", "家教", "晚托",
                 # 收费招工套路
                 "报名费", "培训费", "服装费", "体检费",
                 # 群发搭话（实测 12-12 账号2 混进 4 条：时代星途"帅哥可以聊聊嘛"、
                 # 燃梦方舟"可开实习证明/不打电话/无责4500"、海雀智选"还在找工作不"）
                 "实习证明", "不打电话", "无责底薪", "还在找工作", "回应一声", "帅哥",
                 # 账单催收岗（12-15 实测：仕鑫科技昨天说"觉得蛮合适"，今天发来
                 # 「合规沟通账单未处理原因」的催收岗详情，还标了无责底薪 3400）
                 "催收", "账单未处理",
                 # 网约车/司机（12-16 实测：拓步网约车「高德直营站点直招司机」被判 HOT）
                 "网约车", "司机", "驾照", "直营站点", "平台一对一派单",
                 # 海雀智选换皮群发话术（12-12 是「还在找工作不」，12-16 换成
                 # 「您可能正在几个岗位里做对比…把最在意的点告诉我」）
                 "您可能正在几个岗位里做对比", "最在意的点")
# 对方的岗位/消息里出现这些，说明跟 C++ 开发完全不沾边。
# 「区域经理」「跨境电商」这类最容易被漏掉：它们既不是销售也不是运营，
# 但明显是业务岗；昨天的会话顶部就挂着一条跨境电商的区域经理招呼。
EXCLUDE_MSG = ("普工", "操作工", "销售", "主播", "直播", "带货", "客服",
               "话务", "店员", "理货", "配送", "骑手", "中介", "房产",
               "置业", "地产", "保险", "贷款", "催收", "招生", "教务",
               "讲师", "助教", "课程顾问", "托管", "提成", "无责底薪",
               "包吃住", "坐班", "文员", "前台", "运营", "促销", "导购",
               "区域经理", "销售经理", "客户经理", "大客户", "bd岗", "商务拓展",
               "市场专员", "渠道", "招商", "加盟", "电销", "面销", "地推",
               "跨境电商", "外贸", "报关", "单证", "采购", "供应链",
               "质检", "品质", "车间", "产线", "仓管", "储备干部", "管培生（销售",
               # 公司名被截断时（"重庆到家了晓瑷房..."），只能靠消息里的岗位名拦
               "房屋", "租赁", "租房", "管培生", "老师",
               # 移动端应用岗（12-16 实测：元时空「招聘Android 应用工程师」被当待发）
               "android", "ios")
# 对方身份标签就是业务/教培岗位的，也排除（招聘方的 title 本身说明他招的不是技术岗）。
# 注意只能放**不会出现在技术岗 HR 头衔里**的词：「人事经理」「HRBP」「招聘专员」
# 是正常 HR 的 title，加进来会把 400+ 条正常会话全误杀（踩过）。
EXCLUDE_ROLE = ("教务", "教师", "讲师", "助教", "课程顾问", "班主任",
                "辅导员", "招生", "区域经理", "客户经理", "电销", "面销", "地推")
# 硬技术词：命中就认为岗位跟开发相关，不做行业排除
# 注意不要放「工程师」「技术」这种泛词——「销售工程师」会被它护住而漏网
TECH_HINTS = ("c++", "cpp", "c#", "java", "python", "golang", "go语言",
              "开发", "后端", "服务端", "客户端", "架构", "嵌入式", "qt",
              "linux", "算法", "驱动", "内核", "音视频", "图形", "渲染",
              "软件", "研发", "程序设计", "编程")


def _techy(*texts):
    blob = " ".join((t or "") for t in texts).lower()
    return any(k in blob for k in TECH_HINTS)


# 招聘语境词：消息里至少得有一个，才说明这是一次真实的岗位沟通，
# 而不是群发的鸡汤/广告。实测漏网：「天越来越黑，星星越来越亮，去努力做
# 困难且正确的事，改变自己最快的方法」——公司叫"麦秀网络科技"命中「网络」，
# 于是被当成技术公司放行，但这条消息跟岗位毫无关系。
JOB_TALK = ("简历", "岗位", "职位", "招聘", "面试", "团队", "项目", "技术",
            "匹配", "合适", "机会", "沟通", "聊聊", "经验", "研发", "工程师",
            "投递", "回复", "候选", "应聘", "入职", "offer", "薪资", "待遇",
            # 校招语境（12-15 实测：「正在进行华为 27 届校招，留意到你的经历很对口」
            # 这条一个 JOB_TALK 词都没命中，被兜底判成"无岗位线索"）
            "校招", "秋招", "春招", "应届", "届", "实习", "内推", "同学")

# 对方已经明确拒绝的，别再发简历——这层之前漏了，实测 12-14 账号2 的 26 条待发里
# 有 19 条是「不太合适」「不符合我们当前项目的需求」这类婉拒，给拒绝你的人补发简历
# 既没用又难看。判据只看**对方最后一句**，命中即跳，不再看技术词（婉拒话术里常带
# 「简历」「经验」这类词，先判技术词一定漏）。
REJECT_MSG = ("不合适", "不太合适", "不适合", "不太适合", "不符合", "不匹配", "不吻合",
              "不完全匹配", "不完全符合", "匹配度不高", "暂不匹配",
              "暂时没有匹配", "暂无匹配", "其他资质", "其他经验", "其他经验和技能",
              "更匹配的候选人", "更合适的机会", "更合适的工作", "祝您早日找到",
              "祝您找到", "祝您在boss直聘找到", "暂不招", "已招满", "招满截止",
              "名额已满", "经过我们的评估", "经过认真评估", "简历已归档", "进入人才库",
              "不予考虑", "谢绝", "希望后续有机会", "希望未来有", "暂时与我们的需求",
              # 12-15 实测补：婉拒变体
              "不够匹配", "不能与您共事", "无法邀请你进入", "暂时无法邀请",
              "有合适机会之后再沟通", "有合适机会再沟通", "之后再沟通", "暂不邀请",
              "招聘将在", "春招时开始",
              # 12-15 实测补：应届/实习类拒绝
              "暂时不招", "不招27届", "不招26届", "不招应届", "不需要实习",
              # 12-16 实测补：通道未开/暂无需求类婉拒
              "招聘通道未开", "暂未开放", "暂无需求", "年后若有新需求",
              "没有招27届", "没招27届", "没有招26届", "没招26届",
              # 12-16 实测补：账号1 未读里混进的婉拒变体
              "匹配度不是很高", "匹配度较低", "匹配度低", "同行业经验", "需要同行业",
              "还没有实习生", "没有实习生", "实习生招聘需求", "不招实习生", "暂无实习",
              "后续有开放再联系", "有开放再联系")

# 已在流程中的回执：对方已收到/递交了简历，再发一份纯属噪音
# （12-15 实测：「简历已收到~内推进入审批流程」「简历先递交上去了，通过初筛会通知」）
PROCESS_MSG = ("简历已收到", "已收到您的简历", "简历已递交", "递交上去了",
               "内推进入审批", "进入审批流程", "如果通过了初筛", "通过初筛会通知",
               "先进行推送", "合适的话与你联系",
               # 12-16 实测补：对方确认收到简历的回执变体
               "收到您的简历了", "收到您的附件简历", "收到您的简历", "收到简历了",
               "简历已投递", "简历已完成投递")

# 对方在提问/确认流程（要不要上机考试、能不能接受笔试、什么时候到岗），
# 这类不是"要简历"，自动发简历答非所问，应留给本人手动回一句。
# 实测 12-16 账号1：科锐国际「这个职位需要上机考试，可以吗」差点被当待发。
ASK_HOLD_MSG = ("上机考试", "在线笔试", "需要笔试", "是否接受", "能否接受", "是否考虑",
                "到岗时间", "毕业时间", "什么时候可以", "能否到岗", "是否方便")


# 是否跳过「对方已明确拒绝」的会话。默认跳过（SKILL 里早期口径是"已拒绝也发"，
# 但实测 12-14 账号2 的 26 条待发里 19 条是婉拒，给拒绝你的人补简历既没用又难看）。
# 想回到老口径就加 --include-rejected。
OPT = {"skip_rejected": True}


def industry_skip(row):
    """判断这条会话值不值得发简历：返回 None 表示放行，否则返回跳过原因。

    聊天列表里 `.name-box span` 的第 3 段是「招聘者 / 人事经理 / 资深招聘顾问」
    这类**对方身份**，不是岗位名，拿它判行业会把正常 HR 全误杀（实测 441 条），
    所以身份只在出现教务/讲师这种教培特征词时才作为依据。
    """
    co = (row.get("co") or "").strip()
    role = (row.get("role") or "").strip()
    msg = (row.get("msg") or "").strip()

    for w in EXCLUDE_ROLE:
        if w in role:
            return "教培岗招聘方（%s）" % role[:14]

    # 明确拒绝优先：婉拒话术里几乎一定带「简历/经验/岗位」，放在技术词判断之后必漏
    if OPT["skip_rejected"]:
        ml = msg.lower()
        for w in REJECT_MSG:
            if w in ml:
                return "对方已明确拒绝（命中「%s」）" % w
    for w in PROCESS_MSG:
        if w in msg:
            return "简历已在流程中（命中「%s」）" % w
    for w in ASK_HOLD_MSG:
        if w in msg:
            return "对方在提问，需你手动回复（命中「%s」）" % w

    # 硬排除优先于技术词判断：教培/推广/包住宿招工这类写什么都不能发
    blob = (co + " " + msg).lower()
    for w in HARD_SKIP_MSG:
        if w in blob:
            return "岗位与开发无关（命中「%s」）" % w

    if not _techy(co, role, msg):
        for w in EXCLUDE_CO:
            if w in co:
                return "不相关行业（%s）" % co[:14]
        for w in EXCLUDE_MSG:
            if w in msg.lower():
                return "推的岗位不相关（命中「%s」）" % w

    # 兜底：整条消息既没有技术线索、也没有任何招聘语境 → 群发广告，别发简历
    if not any(w in msg.lower() for w in JOB_TALK):
        return "消息无岗位/技术线索"
    return None


# ---------------------------------------------------------------- 分类

def classify(row, ledger, max_days=2):
    msg = row.get("msg") or ""
    if led_key(row.get("nm", ""), row.get("co", "")) in ledger:
        return "skip", "台账已发过"
    if any(h in msg for h in SENT_HINTS):
        return "skip", "会话里已发过简历"
    if RESUME_FILE_RE.search(msg):
        return "skip", "最后一条是我方简历"
    if any(h in msg for h in SYSTEM_HINTS):
        return "skip", "系统提示，不算回复"
    bad = industry_skip(row)
    if bad:
        return "skip", bad
    d = days_ago(row.get("t"))
    if d is not None and d > max_days:
        return "skip", "超%d天（%s）" % (max_days, row.get("t"))
    if (row.get("status") or "").strip():
        return "skip", "对方未回复（我方 %s）" % row["status"].strip()
    return "send", "对方回复过：%s" % msg[:30]


# ---------------------------------------------------------------- 定位并打开会话

def grab_indexed():
    try:
        return json.loads(js(GRAB_INDEXED) or "[]")
    except Exception:
        return []


def _co_match(a, b):
    """公司名常被截断成「成都振芯科技股份...」，互相包含即算同一家。"""
    a, b = (a or "").strip(), (b or "").strip()
    if a == b:
        return True
    a2, b2 = a.rstrip("."), b.rstrip(".")
    if len(a2) >= 4 and len(b2) >= 4 and (a2.startswith(b2[:len(a2)]) or b2.startswith(a2[:len(b2)])):
        return True
    return False


def jump_to(pos, ch=528, target=None):
    """把某一绝对像素位置送到视窗。

    行高不统一（有的消息两行），所以用像素定位而不是「下标×行高」。
    大跨度跳转后虚拟列表要 0.3-1s 才重渲染，读早了拿到的是上一屏的行 ——
    必须轮询到「渲染窗口真的覆盖目标位置」再动手。
    """
    js("""(() => {const c = document.querySelector('.user-list-content');
      c.scrollTop = %d; c.dispatchEvent(new Event('scroll', {bubbles: true})); return 1;})()"""
       % max(0, int(pos - ch // 3)))
    t0 = time.time()
    while time.time() - t0 < 1.2:
        rows = grab_indexed()
        if rows and (target is None or
                     (rows[0].get("px", 0) <= target + 4 <= rows[-1].get("px", 0) + 200)):
            return True
        time.sleep(0.1)
    return False


def tag_by_window(row, rowh=78, ch=528):
    """在当前位置的渲染窗口里按「姓名 + 公司」找行并打标记。

    返回 (选择器, 该行真实下标)。虚拟列表一屏渲染 44 行（视窗上下各带一段缓冲），
    所以只要下标偏差在 ±15 行以内都能直接命中，不用重扫。
    每次打标记前先清掉所有 data-wbt：不清的话 querySelector 会命中上一轮
    留在旧元素上的标记，点击就打到别人身上了。
    """
    nm = (row.get("nm") or "").strip()
    co = (row.get("co") or "").strip()

    for r in grab_indexed():
        if r["nm"].strip() != nm:
            continue
        if not _co_match(r["co"], co):
            continue
        ok = js("""(() => {
          document.querySelectorAll('[data-wbt]').forEach(e => e.removeAttribute('data-wbt'));
          const items = [...document.querySelectorAll('.user-list li')];
          const li = items.find(x => {
            const n = ((x.querySelector('.name-text') || {}).innerText || '').trim();
            const sp = x.querySelectorAll('.name-box span');
            const c = sp.length > 1 ? sp[1].innerText.trim() : '';
            return n === %s && (c === %s || (c && (c.startsWith(%s) || %s.startsWith(c))));
          });
          if (!li) return 'no';
          const fc = li.querySelector('.friend-content') || li;
          fc.setAttribute('data-wbt', '1');
          return 'ok';
        })()""" % (json.dumps(nm, ensure_ascii=False), json.dumps(co, ensure_ascii=False),
                   json.dumps(co[:6], ensure_ascii=False), json.dumps(co[:6], ensure_ascii=False)))
        if ok == "ok":
            return '.user-list [data-wbt="1"]', r.get("px")
    return None, None


def scan_px(row, rowh=78, ch=528, step_rows=24):
    """整列扫一遍，找出目标行当前的绝对像素位置（只在直跳落空时才用）。"""
    nm, co = (row.get("nm") or "").strip(), (row.get("co") or "").strip()
    m = metrics()
    sh = m.get("sh") or 0
    if not sh:
        return None
    rowh = m.get("rowh") or rowh
    pos = 0
    js("""(() => {const c = document.querySelector('.user-list-content');
      c.scrollTop = 0; c.dispatchEvent(new Event('scroll', {bubbles: true})); return 1;})()""")
    time.sleep(0.3)
    while pos <= sh:
        for r in grab_indexed():
            if r["nm"].strip() == nm and _co_match(r["co"], co):
                return r.get("px")
        pos += int(rowh * step_rows)
        js("""(() => {const c = document.querySelector('.user-list-content');
          c.scrollTop = %d; c.dispatchEvent(new Event('scroll', {bubbles: true})); return 1;})()""" % pos)
        time.sleep(0.26)
    return None


def local_scan(row, base_px, rowh=78, ch=528, span=3200, step_rows=14):
    """在记录位置上下各 span 像素范围内小范围找（约 2 秒）。

    名单生成后收到新消息的会话会跳到列表顶部，后面的行整体位移；多数情况
    位移不大，扫 ±3200px（约 ±40 行）就够，比整列扫快 4 倍。
    """
    nm, co = (row.get("nm") or "").strip(), (row.get("co") or "").strip()
    step = int(rowh * step_rows)
    for pos in range(max(0, base_px - span), base_px + span + 1, step):
        jump_to(pos, ch, target=pos)
        for r in grab_indexed():
            if r["nm"].strip() == nm and _co_match(r["co"], co):
                return r.get("px")
    return None


def find_row(row, rowh=None, ch=None):
    """定位目标行：像素直跳 → 局部扫 → 整列扫。

    返回 (选择器, 真实像素位置, 位移差)。
    """
    m = metrics()
    rowh = rowh or m.get("rowh") or 78
    ch = ch or m.get("ch") or 528
    base = row.get("px")

    if base is not None:
        for d in (0, rowh, -rowh, 2 * rowh, -2 * rowh):
            jump_to(base + d, ch, target=base + d)
            sel, real = tag_by_window(row, rowh, ch)
            if sel:
                return sel, real, (real - base if real is not None else 0)

        real = local_scan(row, base, rowh, ch)
        if real is not None:
            jump_to(real, ch, target=real)
            sel, real2 = tag_by_window(row, rowh, ch)
            return sel, (real2 if real2 is not None else real), real - base

    real = scan_px(row, rowh, ch)
    if real is None:
        return None, None, 0
    jump_to(real, ch, target=real)
    sel, real2 = tag_by_window(row, rowh, ch)
    delta = (real - base) if base is not None else 0
    return sel, (real2 if real2 is not None else real), delta


def panel_info():
    return js("""(() => {const e = document.querySelector('.base-info');
      return e ? e.innerText.replace(/\\n+/g, ' | ') : '';})()""")


# ---------------------------------------------------------------- 搜索定位（主路径）

SEARCH_INPUT = ".boss-search-input"
SEARCH_ITEM = ".boss-search-result li"
SR_COUNT = 'document.querySelectorAll(".boss-search-result li").length'
SR_TEXT = 'JSON.stringify([...document.querySelectorAll(".boss-search-result li")].map(x => (x.innerText || "").replace(/[\\n\\r]+/g, " | ")))'


def clear_search():
    if js('(document.querySelector(".boss-search-input") || {}).value'):
        w.api("fill", {"selector": SEARCH_INPUT, "value": ""})
        time.sleep(0.25)


def search_results(name):
    """在消息列表搜索框里搜这个人，返回 [{'i': 序号, 't': 文本}]。

    这是定位会话最快最稳的路子：直接命中，不用滚虚拟列表。搜索框只覆盖
    最近 30 天，我们的处理窗口是 7 天，够用。

    坑：搜索结果是**异步覆盖**的，填完新词后 DOM 里还挂着上一次的结果。
    直接读会拿到别人的行（表现为「搜韩宇音返回蒋女士」，然后判定失败退回
    滚动查找，慢十倍）。所以必须先清空，再轮询到「结果里真的出现这个名字」。
    """
    w.api("fill", {"selector": SEARCH_INPUT, "value": ""})
    time.sleep(0.18)
    w.api("click", {"selector": SEARCH_INPUT})
    time.sleep(0.1)
    w.api("fill", {"selector": SEARCH_INPUT, "value": name})

    t0 = time.time()
    while time.time() - t0 < 3.0:
        try:
            out = json.loads(js(SR_TEXT) or "[]")
        except Exception:
            out = []
        if any(name in (t or "") for t in out):
            return [{"i": i, "t": t} for i, t in enumerate(out)]
        time.sleep(0.12)
    return []


def _row_fields(text):
    p = [x.strip() for x in (text or "").split(" | ")]
    return {"nm": p[0] if p else "", "co": p[1] if len(p) > 1 else "",
            "role": p[2] if len(p) > 2 else ""}


def open_chat_by_search(row):
    """用搜索框精确定位并点开会话。

    先按「公司名」搜（最准，结果里就是这个公司的几个人），再退回按「姓名」搜。
    不管走哪条，都必须**结果行文本里同时命中姓名和公司**才点——同名不同公司
    的情况太常见（陈女士有 25 个），点错就是给不相干的人发简历。
    """
    nm = (row.get("nm") or "").strip()
    co = (row.get("co") or "").strip()
    co_key = co.rstrip(".… ").strip()

    for kw in ([co_key] if len(co_key) >= 3 else []) + [nm]:
        hits = search_results(kw)
        if not hits:
            continue
        picked = None
        for h in hits:
            f = _row_fields(h["t"])
            if f["nm"] != nm:
                continue
            if co and not _co_match(co, f["co"]):
                continue
            picked = h
            break
        if not picked:
            continue
        if not click("%s:nth-child(%d)" % (SEARCH_ITEM, picked["i"] + 1)):
            continue
        ok, _ = wait_until(lambda: nm in panel_info(), timeout=2.0, interval=0.15)
        if ok:
            return True, "ok"
    return False, "搜索结果里没找到完全匹配的联系人"


def open_chat_by_scroll(row):
    """兜底：按像素位置跳转（搜索结果找不到时用）。"""
    nm = (row.get("nm") or "").strip()
    sel, real, delta = find_row(row)
    if not sel:
        return False, "整列都找不到这一行"
    if not click(sel):
        return False, "点不中列表行"
    ok, _ = wait_until(lambda: nm in panel_info(), timeout=2.0, interval=0.2)
    return ok, "ok" if ok else "点击后右侧面板没切到该会话"


def open_chat(row):
    clear_search()
    ok, why = open_chat_by_search(row)
    if ok:
        return True, "ok"
    ok2, why2 = open_chat_by_scroll(row)
    if ok2:
        return True, "ok"
    return False, "%s / %s" % (why, why2)


# ---------------------------------------------------------------- 会话内状态

def chat_record_text():
    return js("""(() => {const r = document.querySelector('.chat-record');
      return r ? r.innerText : '';})()""")


def wait_record(timeout=2.5):
    """等聊天记录渲染出来。

    点开会话后消息是异步拉的，立刻读 `.chat-record` 是空的。空记录会被后续
    逻辑误判成「还没发过简历」→ 去点发简历弹窗，白白多花十几秒，
    所以判断任何状态之前都先等它有内容。
    """
    t0 = time.time()
    while time.time() - t0 < timeout:
        txt = chat_record_text()
        if txt.strip():
            return txt
        time.sleep(0.15)
    return chat_record_text()


def resume_sent_in_chat():
    """会话里有没有我们的简历卡片（各种文案都要认，漏一种就会被判成「没发过」）。"""
    txt = chat_record_text()
    hints = set(SENT_HINTS) | set(RESUME_SENT_CARD) | {"已发送给Boss", "点击查看附件"}
    return any(h in txt for h in hints)


def toolbar_state():
    """返回 {'has': 是否有发简历按钮, 'unable': 是否置灰, 'sel': 选择器}。"""
    raw = js("""JSON.stringify((() => {
      document.querySelectorAll('.chat-controls [data-wbt]').forEach(e => e.removeAttribute('data-wbt'));
      const bs = [...document.querySelectorAll('.chat-controls .toolbar-btn')];
      const i = bs.findIndex(x => x.innerText.trim() === '发简历');
      if (i < 0) return {has: false};
      bs[i].setAttribute('data-wbt', '1');
      return {has: true, unable: /(^| )unable( |$)/.test(bs[i].className)};
    })())""")
    try:
        st = json.loads(raw or "{}")
    except Exception:
        st = {}
    st["sel"] = '.chat-controls .toolbar-btn[data-wbt="1"]'
    return st


VIS_DLG = ("([...document.querySelectorAll('.choose-resume-dialog')]"
           ".find(x => x.offsetParent !== null) || document.querySelector('.choose-resume-dialog'))")


def dialog_info():
    """读弹窗里每条简历的更新日期与选中态。

    页面里会挂着两个 `.choose-resume-dialog`（一个是上一次留下的壳），
    必须取「当前真正可见的那个」，否则打标打在隐藏弹窗上，点发送毫无反应。
    """
    raw = js("""JSON.stringify((() => {
      const d = %s;
      if (!d) return {n: 0};
      const items = [...d.querySelectorAll('.list-item')];
      const out = items.map((it, i) => {
        const m = (it.innerText || '').match(/更新于\\s*(\\d{4})[.\\-/](\\d{2})[.\\-/](\\d{2})/);
        return {
          i: i,
          date: m ? m[1] + m[2] + m[3] : '',
          selected: /(^| )selected( |$)/.test(it.className),
          name: ((it.querySelector('.resume-name') || {}).innerText || '').trim()
        };
      });
      const b = d.querySelector('button.btn-sure-v2');
      return {n: items.length, items: out, canSend: !!(b && !b.disabled)};
    })())""" % VIS_DLG)
    try:
        return json.loads(raw or "{}")
    except Exception:
        return {"n": 0}


def open_resume_dialog(tries=3):
    """点「发简历」，以「弹窗真的弹出来」为唯一判据。

    不要拿按钮 class 里的 unable 预判：切换到新会话时工具栏是复用的 DOM，
    class 会先带着上一会话的 unable、接口回来后才刷掉，甚至加载态本身就带
    unable。实测这样会把按钮明明可点的会话误判成「已发过」，一次漏掉 9 个人。
    直接点、等弹窗，不可点的按钮点了本来也不会响。
    """
    if dialog_info().get("n"):
        return True, "ok"
    for _ in range(tries):
        st = toolbar_state()
        if not st.get("has"):
            time.sleep(0.4)
            st = toolbar_state()
            if not st.get("has"):
                return False, "页面没有发简历按钮"
        click(st["sel"])
        ok, _ = wait_until(lambda: dialog_info().get("n", 0) > 0, timeout=1.8, interval=0.15)
        if ok:
            return True, "ok"
        time.sleep(0.35)
    st = toolbar_state()
    if st.get("unable"):
        return False, "发简历按钮置灰（不可发）"
    return False, "点了发简历，弹窗没出来"


def pick_latest():
    """选中「更新于」最新的那条。

    坑：弹窗打开时第一条默认就是 selected，这时候再点它是「取消选中」，
    发送按钮直接变灰。所以先读状态，没选中才点；点完必须复核。
    """
    info = dialog_info()
    items = info.get("items") or []
    if not items:
        return False, "弹窗里没有简历条目"
    best = max(items, key=lambda x: (x["date"], -x["i"]))
    if best["selected"]:
        return True, best

    js("""(() => {const d = %s;
      if (!d) return 'no';
      d.querySelectorAll('[data-wbt]').forEach(e => e.removeAttribute('data-wbt'));
      const it = d.querySelectorAll('.list-item')[%d];
      if (it) it.setAttribute('data-wbt', '2'); return 1;})()""" % (VIS_DLG, best["i"]))
    for _ in range(2):
        if not click('.choose-resume-dialog .list-item[data-wbt="2"]'):
            time.sleep(0.4)
            continue
        ok, _ = wait_until(lambda: any(x["selected"] and x["i"] == best["i"]
                                       for x in dialog_info().get("items") or []),
                           timeout=1.2, interval=0.2)
        if ok:
            best["selected"] = True
            return True, best
    return False, "选不中简历条目"


def _sent_signals():
    """发送成功的两个独立信号：会话里出现简历卡片 / 工具栏「发简历」变不可发。

    卡片的渲染依赖消息列表重新排版，实测经常滞后十几秒；而按钮状态几乎是
    立刻变的。两个都认，才不会把已经发出去的记成失败、再发一遍。
    """
    if resume_sent_in_chat():
        return True
    st = toolbar_state()
    return bool(st.get("has") and st.get("unable"))


def confirm_send():
    """点发送，用「简历卡片或按钮置灰」当成功判据（弹窗关没关不作数）。"""
    clicked = False
    for _ in range(3):
        tagged = js("""(() => {const d = %s;
          if (!d) return 'no';
          const b = d.querySelector('button.btn-sure-v2');
          if (!b || b.disabled) return 'dis';
          b.setAttribute('data-wbt', '3'); return 'ok';})()""" % VIS_DLG)
        if tagged == "no":
            break                        # 弹窗自己关了，可能已经发出去了
        if tagged == "dis":
            time.sleep(0.4)
            continue
        if click('.choose-resume-dialog button[data-wbt="3"]'):
            clicked = True
            break
        time.sleep(0.3)

    ok, _ = wait_until(lambda: dialog_info().get("n", 0) == 0 and _sent_signals(),
                       timeout=5.0, interval=0.25)
    if ok:
        return True, "会话里已出现简历卡片" if resume_sent_in_chat() else "发简历按钮已置灰（已发出）"
    if _sent_signals():
        return True, "发简历按钮已置灰（已发出）"
    if not clicked:
        return False, "发送按钮点不到"
    return False, "点了发送，会话里没出现简历卡片"


def close_dialog():
    """万一弹窗残留，按 ESC / 点空白关掉，避免影响下一个会话。"""
    if dialog_info().get("n"):
        try:
            w.api("send_keys", {"keys": ["Escape"]})
        except Exception:
            pass
        time.sleep(0.4)
        if dialog_info().get("n"):
            js("""(() => {const m = document.querySelector('.dialog-wrap, .boss-dialog__mask, .mask');
              if (m) m.click(); return 1;})()""")
            time.sleep(0.3)


VERBOSE = os.environ.get("WBT_VERBOSE") == "1"


def _vp(*a):
    if VERBOSE:
        log("      · " + " ".join(str(x) for x in a))


def send_one(row):
    """返回 (状态, 说明)。"""
    t0 = time.time()
    focus_tab()
    opened, why = open_chat(row)
    _vp("open %.2fs" % (time.time() - t0), why)
    if not opened:
        return "failed", why

    t1 = time.time()
    rec = wait_record()
    _vp("record %.2fs len=%d" % (time.time() - t1, len(rec)))
    if not rec.strip():                      # 后台标签页会渲染成空，再给一次机会
        focus_tab()
        time.sleep(0.8)
        rec = chat_record_text()
        if not rec.strip():
            return "failed", "会话内容为空（页面未渲染）"

    if resume_sent_in_chat():
        return "skip", "会话内已有简历"

    t2 = time.time()
    dok, dwhy = open_resume_dialog()
    _vp("dialog %.2fs" % (time.time() - t2), dwhy)
    if not dok:
        if "置灰" in dwhy:                 # 真不可发才算跳过，下一轮不再重试
            return "skip", dwhy
        return "failed", dwhy

    t3 = time.time()
    pok, meta = pick_latest()
    _vp("pick %.2fs" % (time.time() - t3), "ok" if pok else "FAIL", str(meta)[:120])
    if not pok:
        close_dialog()
        return "failed", "选不中简历条目"

    t4 = time.time()
    sok, swhy = confirm_send()
    _vp("send %.2fs" % (time.time() - t4), sok, swhy)
    close_dialog()
    if not sok:
        return "failed", swhy
    return "success", "%s（更新于 %s）" % (meta.get("name") or "?", meta.get("date") or "?")


# ---------------------------------------------------------------- 台账

def led_key(nm, co):
    """台账键：姓名 + 公司名前 8 个字。

    列表里的公司名有时被截断成「成都振芯科技股份...」，和台账里的全名对不上，
    会导致同一个会话被当成新目标重新处理一遍。截断到 8 字即可稳定对齐。
    """
    co = (co or "").rstrip(".… ").strip()
    return "%s|%s" % ((nm or "").strip(), co[:8])


def load_ledger(path):
    """只把「真发过简历」的会话载入为已办。

    早期实现把 skip 也当成已办，结果是：某会话昨天因为「对方还没回复」被跳过，
    今天对方回了消息，却因为台账里有记录而永远发不出去。所以 skip 要按原因
    区分——「已有简历」算已办，「未回复 / 超时」不算，下一轮重新判。
    """
    d = {}
    if not os.path.exists(path):
        return d
    for line in open(path, encoding="utf-8"):
        try:
            r = json.loads(line)
        except Exception:
            continue
        st = r.get("status")
        det = r.get("detail") or ""
        if st == "success" or (st == "skip" and "会话内已有简历" in det):
            d[led_key(r.get("nm", ""), r.get("co", ""))] = r
    return d


def append_ledger(path, rec):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def build_report(sdir):
    """把 resume_ledger.jsonl 汇总成一个 HTML，方便一眼看今天给谁发了简历。"""
    path = os.path.join(sdir, "resume_ledger.jsonl")
    if not os.path.exists(path):
        return None
    latest = {}
    for line in open(path, encoding="utf-8"):
        try:
            r = json.loads(line)
        except Exception:
            continue
        k = led_key(r.get("nm", ""), r.get("co", ""))
        # 同一个会话可能被反复处理后写多条，只留最后一条，报表才不重复
        if k not in latest or (r.get("ts") or 0) >= (latest[k].get("ts") or 0):
            latest[k] = r
    rows = list(latest.values())
    if not rows:
        return None

    ok = [r for r in rows if r.get("status") == "success"]
    skip = [r for r in rows if r.get("status") == "skip"]
    fail = [r for r in rows if r.get("status") == "failed"]

    def day(ts):
        return datetime.datetime.fromtimestamp(ts or 0).strftime("%m-%d %H:%M")

    def tr(r, kind):
        color = {"success": "#c62828", "skip": "#8a8a8a", "failed": "#b26a00"}[kind]
        return ('<tr><td>%s</td><td><b>%s</b></td><td>%s</td><td style="color:%s">%s</td>'
                '<td>%s</td><td class="msg">%s</td></tr>'
                % (day(r.get("ts")), r.get("nm", ""), r.get("co", ""), color,
                   r.get("detail", ""), r.get("resume", "") or "—", (r.get("reply") or "")[:40]))

    def table(rs, kind):
        if not rs:
            return '<p class="empty">无</p>'
        head = ('<table><thead><tr><th>时间</th><th>联系人</th><th>公司</th>'
                '<th>结果</th><th>简历</th><th>对方最后一句</th></tr></thead><tbody>')
        return head + "".join(tr(r, kind) for r in rs[-200:]) + "</tbody></table>"

    html = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>补发简历汇总</title><style>
body{margin:0;padding:28px 32px;font:14px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;color:#1b1b1b;background:#f7f8fa}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:26px 0 10px}
.sub{color:#777;font-size:12.5px;margin-bottom:18px}
.cards{display:flex;gap:12px;flex-wrap:wrap;margin:14px 0 4px}
.card{background:#fff;border:1px solid #e6e8ec;border-radius:10px;padding:12px 18px;min-width:104px}
.card b{display:block;font-size:22px;line-height:1.25}
.card span{color:#777;font-size:12px}
table{width:100%%;border-collapse:collapse;background:#fff;border:1px solid #e6e8ec;border-radius:10px;overflow:hidden}
th,td{padding:8px 10px;border-bottom:1px solid #f0f1f4;text-align:left;vertical-align:top;font-size:13px}
th{background:#fafbfc;color:#666;font-weight:600;font-size:12.5px}
td.msg{color:#666;font-size:12.5px}
.empty{color:#999;font-size:13px}
</style></head><body>
<h1>给回复过的 Boss 补发简历 · 汇总</h1>
<div class="sub">生成于 %s｜台账：%s</div>
<div class="cards">
  <div class="card"><b style="color:#c62828">%d</b><span>已发出</span></div>
  <div class="card"><b>%d</b><span>跳过</span></div>
  <div class="card"><b style="color:#b26a00">%d</b><span>失败</span></div>
  <div class="card"><b>%d</b><span>记录总数</span></div>
</div>
<h2>已发出</h2>%s
<h2>跳过</h2>%s
<h2>失败（下轮自动重试）</h2>%s
</body></html>""" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                    path, len(ok), len(skip), len(fail), len(rows),
                    table(ok, "success"), table(skip, "skip"), table(fail, "failed"))

    out = os.path.join(sdir, "补发简历汇总-%s.html" % datetime.datetime.now().strftime("%m%d-%H%M"))
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    return out


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default=os.path.expanduser("~/.boss_zhipin_deliver"))
    ap.add_argument("--dry-run", action="store_true", help="只列名单，不发送")
    ap.add_argument("--limit", type=int, default=0, help="本次最多发几个")
    ap.add_argument("--days", type=int, default=2, help="只处理最近 N 天有来往的对话（默认 2）")
    ap.add_argument("--max-rounds", type=int, default=200)
    ap.add_argument("--resend", action="store_true", help="忽略台账重发（慎用）")
    ap.add_argument("--include-rejected", action="store_true",
                    help="连明确拒绝我们的会话也补发简历（默认跳过）")
    args = ap.parse_args()

    if args.include_rejected:
        OPT["skip_rejected"] = False

    if not w.health_check():
        log("WebBridge 不可用：先启动守护进程（kimi-webbridge start）")
        return 2

    sdir = os.path.expanduser(args.state_dir)
    os.makedirs(sdir, exist_ok=True)
    ledger_path = os.path.join(sdir, "resume_ledger.jsonl")
    ledger = {} if args.resend else load_ledger(ledger_path)

    tab = pick_tab()
    if not tab:
        log("找不到可用的聊天标签页：请把 BOSS 消息页放到浏览器前台再跑")
        return 2
    log("聊天标签页：%s" % tab)
    if not focus_tab():
        log("[!] 标签页没能切到可见状态，聊天内容可能渲染成空；"
            "请把浏览器窗口切到前台后重跑。")

    log("采集会话列表…")
    t0 = time.time()
    chats = collect_chats(max_rounds=args.max_rounds)
    log("会话总数：%d（耗时 %.1fs）" % (len(chats), time.time() - t0))

    todo, skipped = [], {}
    for c in chats:
        act, why = classify(c, ledger, args.days)
        if act == "send":
            todo.append(c)
        else:
            head = re.split(r"[（，]", why)[0]
            skipped[head] = skipped.get(head, 0) + 1

    log("\n最近 %d 天有回复、待发简历：%d 个" % (args.days, len(todo)))
    log("跳过：%s" % skipped)

    if args.dry_run:
        log("\n--- 待发名单 ---")
        for i, c in enumerate(todo[:80], 1):
            log("  %2d. %-22s %-20s %s" % (i, c["nm"][:22], c["co"][:20], c["msg"][:34]))
        if len(todo) > 80:
            log("  … 还有 %d 个" % (len(todo) - 80))
        return 0

    limit = args.limit or len(todo)
    batch = todo[:limit]
    scroll_top()

    ok_cnt = skip_cnt = fail_cnt = 0
    for i, row in enumerate(batch, 1):
        head = "%s / %s" % (row["nm"], row["co"])
        t1 = time.time()
        status, detail = send_one(row)
        if status == "failed":            # 失败多半是偶发（搜索结果迟到、弹窗没开），再来一遍
            time.sleep(0.8)
            status, detail = send_one(row)

        rec = {"ts": int(time.time()), "nm": row["nm"], "co": row["co"],
               "status": status, "detail": detail, "reply": (row.get("msg") or "")[:40]}
        append_ledger(ledger_path, rec)
        if status in ("success", "skip"):
            ledger[led_key(row["nm"], row["co"])] = rec

        cost = time.time() - t1
        if status == "success":
            ok_cnt += 1
            log("[%d/%d] √ %s %s ← %s｜对方说：%s" % (i, limit, head, detail, "%.1fs" % cost,
                                                  (row.get("msg") or "")[:22]))
        elif status == "skip":
            skip_cnt += 1
            log("[%d/%d] = %s %s（%.1fs）" % (i, limit, head, detail, cost))
        else:
            fail_cnt += 1
            log("[%d/%d] × %s %s（%.1fs）" % (i, limit, head, detail, cost))
        time.sleep(0.4)

    log("\n完成：发出 %d｜跳过 %d｜失败 %d" % (ok_cnt, skip_cnt, fail_cnt))
    log("台账：%s" % ledger_path)
    rep = build_report(sdir)
    if rep:
        log("汇总页：%s" % rep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
