# -*- coding: utf-8 -*-
"""详情页投递通道（Detail-Page Delivery）

背景
----
BOSS 新版搜索结果页（/web/geek/jobs）把卡片内嵌详情面板的“立即沟通”按钮改成了
装饰性按钮（常驻 `is-disabled`），在列表页点击不会触发任何请求。真正的投递入口
在岗位详情页（/job_detail/<encryptJobId>.html）的 `.btn-startchat` 上。

本模块提供一条独立、可验证的投递通道：

1. 在**独立会话**（`<主会话>-detail`）里开一个标签页打开岗位详情页，
   不触碰列表页标签页，避免列表状态（页码/排序/滚动）被破坏；
2. 校验按钮文案：`继续沟通` 视为已投递，`立即沟通` 才执行点击；
3. 点击后轮询确认：按钮变为 `继续沟通`，或会话窗出现 `已发送` 证据；
4. 若平台弹出手动发送弹窗（未开启自动打招呼时），自动点 `发送`；
5. 全过程只读 + 精确点击，不做任何列表级跳转。

返回 (status, detail)：
    success / skip / comm_limit / risk_control / login_expired /
    selector_broken / unknown
"""

from __future__ import annotations

import json
import os
import sys
import time

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SKILL_DIR not in sys.path:
    sys.path.insert(0, SKILL_DIR)

from scripts.webbridge_client import (
    SESSION,
    api,
    evaluate,
    health_check,
)

DETAIL_SESSION = SESSION + "-detail"

DETAIL_URL = "https://www.zhipin.com/job_detail/{jid}.html"

BTN_SELECTOR = ".btn-startchat, .op-btn-chat, .job-chat-btn"

_STATE_JS = """
(function(){
  var btn = document.querySelector('.btn-startchat, .op-btn-chat, .job-chat-btn');
  var txt = btn ? (btn.textContent || '').trim() : '';
  var disabled = btn ? /is-disabled/.test(btn.className || '') : false;

  var dlg = [], sendBtn = false;
  var ns = document.querySelectorAll(
      '.dialog-wrap, .greet-pop, .dialog-container, .layer-dialog, ' +
      '.ant-modal-wrap, .layer-ext, .chat-dialog');
  for (var i = 0; i < ns.length; i++) {
    var r = ns[i].getBoundingClientRect(), st = getComputedStyle(ns[i]);
    if (r.width > 0 && r.height > 0 && st.display !== 'none' && st.visibility !== 'hidden') {
      dlg.push((ns[i].innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 300));
      var bs = ns[i].querySelectorAll('a, button, .btn');
      for (var j = 0; j < bs.length; j++) {
        var t = (bs[j].textContent || '').trim();
        if (t === '\\u53d1\\u9001' || t === '\\u53d1\\u9001\\u62db\\u547c' || t === '\\u53d1\\u9001\\u6d88\\u606f') {
          sendBtn = true;
        }
      }
    }
  }

  var body = (document.body ? document.body.innerText : '') || '';
  var risk = '';
  if (/\\u64cd\\u4f5c\\u8fc7\\u4e8e\\u9891\\u7e41|\\u8bf7\\u7a0d\\u540e\\u518d\\u8bd5/.test(body)) risk = 'rate_limit';
  if (/\\u9a8c\\u8bc1\\u7801|\\u5b89\\u5168\\u9a8c\\u8bc1/.test(body)) risk = 'captcha';
  if (/\\u767b\\u5f55\\u5df2\\u8fc7\\u671f|\\u8bf7\\u91cd\\u65b0\\u767b\\u5f55|\\u767b\\u5f55\\u540e\\u67e5\\u770b/.test(body)) risk = 'login';

  return JSON.stringify({
    url: location.href,
    btn: txt,
    disabled: disabled,
    dialogs: dlg,
    sendBtn: sendBtn,
    risk: risk
  });
})()
"""

_POPUP_FATAL = None


def _state(session=DETAIL_SESSION):
    raw = evaluate(_STATE_JS, session=session) or ""
    try:
        return json.loads(raw)
    except Exception:
        return {"btn": "", "disabled": False, "dialogs": [], "sendBtn": False,
                "risk": "", "raw": raw}


def _tabs(session=DETAIL_SESSION):
    r = api("list_tabs", {}, session=session)
    data = (r or {}).get("data")
    if isinstance(data, dict):
        return data.get("tabs") or []
    if isinstance(data, list):
        return data
    return []


def _reuse_tab_id(session):
    """取本会话已存在的标签页 id，用于复用同一个页面而不是每次新开。

    扩展带 tab_lifecycle 能力时，navigate 省略目标会「新建页面」，
    这就是历史上一轮投递攒下上百个标签页、把浏览器拖垮的原因。
    """
    for t in _tabs(session):
        if not isinstance(t, dict):
            continue
        for k in ("tabId", "tab_id", "id"):
            v = t.get(k)
            if v not in (None, ""):
                return v
    return None


def _open(jid, session=DETAIL_SESSION, wait_load=14.0):
    """在独立会话里打开岗位详情页，返回是否就绪（复用同一标签页）"""
    url = DETAIL_URL.format(jid=jid)
    tid = _reuse_tab_id(session)
    args = {"url": url}
    if tid is None:
        args["newTab"] = True
    else:
        args["tabId"] = tid
    last_err = ""
    for attempt in range(3):
        try:
            r = api("navigate", args, session=session, timeout=35)
            if not (r or {}).get("ok"):
                last_err = str(((r or {}).get("error") or {}).get("message") or r)
                # 会话绑定丢失时，下一次强制新开标签页
                args.pop("tabId", None)
                args["newTab"] = True
                time.sleep(1.5)
                continue
            break
        except Exception as exc:  # 守护进程重启等
            last_err = repr(exc)
            time.sleep(2)
    else:
        return False, f"打开详情页失败: {last_err}"

    deadline = time.time() + wait_load
    while time.time() < deadline:
        st = _state(session)
        if st.get("btn"):
            return True, ""
        time.sleep(0.6)
    return False, "详情页按钮未出现（加载超时或职位已失效）"


def _classify_limit(text):
    """把平台限制文案归类"""
    t = text or ""
    if not t:
        return None
    if "沟通" in t and any(k in t for k in ("上限", "已达", "达到")):
        return "comm_limit"
    if any(k in t for k in ("今日投递", "每日投递", "明天再来", "已达今日")):
        return "fatal_limit"
    return None


def deliver_via_detail(jid, job_info=None, session=DETAIL_SESSION, poll_seconds=9.0):
    """通过岗位详情页投递。返回 (status, detail)。"""
    if not health_check():
        return "fail", "WebBridge 不可达"

    title = (job_info or {}).get("title") or jid
    ok, err = _open(jid, session=session)
    if not ok:
        return "selector_broken", err

    st = _state(session)
    btn = st.get("btn") or ""

    if "继续沟通" in btn:
        return "skip", "已沟通过（详情页按钮为继续沟通）"
    if "已投递" in btn or "已沟通" in btn:
        return "skip", f"已沟通过（按钮：{btn}）"

    if st.get("risk") == "login":
        return "login_expired", "详情页提示需要登录"
    if st.get("risk") == "captcha":
        return "risk_control", "详情页出现安全验证（captcha）"

    if "立即沟通" not in btn:
        return "selector_broken", f"详情页按钮文案异常: {btn!r}"

    if st.get("disabled"):
        # 详情页按钮也禁用：多半是求职者资料未完善或职位停止招聘
        body = evaluate("(document.body?document.body.innerText:'').slice(0,1500)", session=session) or ""
        if any(k in body for k in ("职位已关闭", "职位不存在", "已下线", "停止招聘")):
            return "skip", "职位已关闭/下线"
        return "selector_broken", "详情页立即沟通按钮为禁用态（可能需完善在线简历）"

    # ---- 点击 ----
    clicked = evaluate("""
    (function(){
      var b = document.querySelector('.btn-startchat, .op-btn-chat, .job-chat-btn');
      if (!b) return 'not_found';
      b.click();
      return 'clicked';
    })()
    """, session=session)

    if clicked != "clicked":
        return "selector_broken", "点击时按钮消失"

    # ---- 轮询确认 ----
    sent_evidence = ""
    limit_hit = ""
    deadline = time.time() + poll_seconds
    while time.time() < deadline:
        time.sleep(0.45)
        st = _state(session)
        btn_now = st.get("btn") or ""
        dialogs = st.get("dialogs") or []
        joined = " ".join(dialogs)

        if "继续沟通" in btn_now:
            ev = "已发送" if "已发送" in joined else ""
            return "success", ("投递成功（按钮已变继续沟通）"
                               + (f"|证据:{ev}" if ev else "")
                               + (f"|{title}" if title else ""))

        if st.get("sendBtn"):
            # 未开启自动打招呼：手动点发送
            evaluate("""
            (function(){
              var ns = document.querySelectorAll('.dialog-wrap, .greet-pop, .dialog-container, .layer-dialog, .ant-modal-wrap, .layer-ext, .chat-dialog');
              for (var i=0;i<ns.length;i++){
                var bs = ns[i].querySelectorAll('a, button, .btn');
                for (var j=0;j<bs.length;j++){
                  var t = (bs[j].textContent||'').trim();
                  if (t === '\\u53d1\\u9001' || t === '\\u53d1\\u9001\\u62db\\u547c' || t === '\\u53d1\\u9001\\u6d88\\u606f') {
                    bs[j].click(); return 'sent';
                  }
                }
              }
              return 'no_btn';
            })()
            """, session=session)
            continue

        if "已发送" in joined or "发送成功" in joined:
            sent_evidence = "已发送"
            # 等按钮状态同步，再给一次确认机会
            time.sleep(0.8)
            st2 = _state(session)
            if "继续沟通" in (st2.get("btn") or ""):
                return "success", f"投递成功（已发送招呼+按钮继续沟通）|{title}"
            return "success", f"投递成功（会话窗显示已发送）|{title}"

        lim = _classify_limit(joined)
        if lim:
            limit_hit = lim
            break

        if st.get("risk") == "captcha":
            return "risk_control", "点击后出现安全验证"
        if st.get("risk") == "rate_limit":
            return "risk_control", "点击后提示操作过于频繁"

    st = _state(session)
    btn_now = st.get("btn") or ""
    if "继续沟通" in btn_now:
        return "success", f"投递成功（延迟确认）|{title}"
    if limit_hit:
        return limit_hit, f"平台限制: {' '.join(st.get('dialogs') or [])[:120]}"
    if sent_evidence:
        return "success", f"投递成功（{sent_evidence}）|{title}"
    return "unknown", (f"未确认成功: btn={btn_now!r} dialogs="
                       f"{json.dumps(st.get('dialogs') or [], ensure_ascii=False)[:160]}")


def close_detail_tab(session=DETAIL_SESSION):
    """收尾：关掉详情探测标签页，避免标签页堆积"""
    try:
        for t in _tabs(session):
            tid = t.get("tabId")
            if tid is None:
                continue
            try:
                api("close_tab", {"tabId": int(tid)}, session=session, timeout=6)
            except Exception:
                pass
        return True
    except Exception:
        return False


def _main():
    import argparse
    ap = argparse.ArgumentParser(description="详情页投递通道自检")
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--title", default="")
    ap.add_argument("--dry-run", action="store_true", help="只检查按钮状态，不点击")
    args = ap.parse_args()

    if args.dry_run:
        ok, err = _open(args.job_id)
        print("open:", ok, err)
        print("state:", json.dumps(_state(), ensure_ascii=False))
        return 0

    status, detail = deliver_via_detail(args.job_id, {"title": args.title})
    print(f"status: {status}")
    print(f"detail: {detail}")
    return 0 if status in ("success", "skip") else 1


if __name__ == "__main__":
    raise SystemExit(_main())
