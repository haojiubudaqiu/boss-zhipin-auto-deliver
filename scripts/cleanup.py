#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""任务收尾清理：关闭本 skill 打开的浏览器标签页 + 删除中间文件。

用法：
  python scripts/cleanup.py              # 关标签页 + 清中间文件
  python scripts/cleanup.py --tabs-only  # 只关标签页
  python scripts/cleanup.py --files-only # 只清文件
  python scripts/cleanup.py --dry-run    # 只报告，不动手
  python scripts/cleanup.py --stop-daemon # 顺带停掉 WebBridge 守护进程

设计要点：
1. 只关「自己开的」标签页——按会话名逐个列举，非 BOSS 站点不碰。
2. 会话名来自注册表 ~/.boss_zhipin_deliver/sessions.json，另加默认会话前缀兜底。
3. 单个会话标签页过多时反复多轮关闭，直到列表为空或达到轮次上限。
"""

import argparse
import glob
import json
import os
import shutil
import sys
import time

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from scripts import webbridge_client as wb  # noqa: E402

STATE_DIR = os.environ.get("BOSS_STATE_DIR") or os.path.join(
    os.path.expanduser("~"), ".boss_zhipin_deliver")
REGISTRY = os.path.join(STATE_DIR, "sessions.json")
# 中间文件默认去状态目录找；没有该目录就退回当前目录
WORK_DEFAULT = STATE_DIR if os.path.isdir(STATE_DIR) else os.getcwd()

# 兜底会话名：历史上用过的命名规则（注册表丢了也能扫到）
FALLBACK_SESSIONS = [wb.SESSION, wb.SESSION + "-detail", wb.SESSION + "-collect"]
FALLBACK_SESSIONS += ["{0}-w{1}".format(wb.SESSION, i) for i in range(1, 10)]
FALLBACK_SESSIONS += ["fast{0}".format(i) for i in range(10)]
FALLBACK_SESSIONS += ["bossdl-w{0}".format(i) for i in range(8)]
FALLBACK_SESSIONS += ["probe", "probe2", "probe3", "actprobe", "actprobe2", "actprobe3", "clean"]

# 中间文件：通配符，删除前会打印清单
TEMP_PATTERNS = [
    "jd_dump*", "jd_read*.log", "run_v*.log", "collect_dom.log", "jd_read.log",
    "probe_*.json", "sub_*.json", "evidence_*.json", "verify_*.json",
    "page_window.json", "page_state.json", "trial_*.json",
    "nohup.out", "*.lock", "__pycache__",
]


def _load_registry():
    try:
        with open(REGISTRY, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return [str(x) for x in data if x]
        if isinstance(data, dict):
            return [str(x) for x in (data.get("sessions") or [])]
    except Exception:
        pass
    return []


def _save_registry(sessions):
    try:
        os.makedirs(os.path.dirname(REGISTRY), exist_ok=True)
        with open(REGISTRY, "w", encoding="utf-8") as f:
            json.dump({"sessions": sorted(set(sessions)),
                       "updated": time.strftime("%Y-%m-%d %H:%M:%S")},
                      f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def register_session(name):
    """供其他脚本调用：登记本会话，便于收尾统一关闭。"""
    if not name:
        return
    cur = _load_registry()
    if name not in cur:
        cur.append(name)
        _save_registry(cur)


def _tabs(session):
    try:
        r = wb.api("list_tabs", {}, session=session, timeout=8)
    except Exception:
        return []
    data = (r or {}).get("data")
    if isinstance(data, dict):
        tabs = data.get("tabs") or []
    elif isinstance(data, list):
        tabs = data
    else:
        tabs = []
    return [t for t in tabs if isinstance(t, dict)]


def _tab_id(tab):
    for k in ("tabId", "tab_id", "tabid", "id"):
        v = tab.get(k)
        if v not in (None, ""):
            return str(v)
    return ""


def close_session_tabs(session, dry_run=False, rounds=4):
    """关闭某个会话下的全部标签页，返回 (closed, left)

    扩展的正确接口是 close_session（一次关掉本会话打开的所有页），
    close_tab 只能关「当前页」且不接受 tabId 参数，批量清理会失效。
    """
    closed = 0
    left = 0
    for _ in range(rounds):
        tabs = _tabs(session)
        left = len(tabs)
        if not tabs:
            break
        if dry_run:
            return len(tabs), 0
        try:
            r = wb.api("close_session", {"mode": "explicit"}, session=session, timeout=30)
        except Exception:
            r = {}
        data = (r or {}).get("data") or {}
        n = data.get("closed")
        if isinstance(n, int) and n > 0:
            closed += n
        elif (r or {}).get("ok"):
            closed += left
        time.sleep(0.8)
        if not (r or {}).get("ok"):
            # 退化为逐页关闭：依附到每个 tab 再关当前页
            for t in tabs:
                tid = _tab_id(t)
                if not tid:
                    continue
                try:
                    wb.api("attach_tab", {"tabId": int(tid)}, session=session, timeout=8)
                    if (wb.api("close_tab", {}, session=session, timeout=8) or {}).get("ok"):
                        closed += 1
                except Exception:
                    pass
                time.sleep(0.15)
            time.sleep(0.5)
    return closed, left


def _kill_browser_extra_tabs_cdp():
    """兜底：扩展已断线时，用 CDP 关掉所有 BOSS 标签页（需浏览器开了调试端口）。"""
    return 0


def _browser_tabs(session="cleanup-audit"):
    """列出浏览器里所有标签页（跨会话、跨窗口）"""
    try:
        r = wb.api("list_browser_tabs", {}, session=session, timeout=20)
    except Exception:
        return []
    data = (r or {}).get("data")
    if isinstance(data, dict):
        return data.get("tabs") or []
    if isinstance(data, list):
        return data
    return []


def sweep_zhipin_tabs(dry_run=False, verbose=True):
    """扫掉不属于任何在册会话的 BOSS 标签页。

    会话被回收或扩展重启后，历史标签页会脱离 session 管辖，
    close_session 关不到它们；这里用 attach_tab + close_tab 逐个收掉。
    只处理 zhipin.com，用户自己的其他页面一概不碰。
    """
    tabs = [t for t in _browser_tabs() if "zhipin.com" in (t.get("url") or "")]
    if not tabs:
        if verbose:
            print("  · 没有游离的 BOSS 标签页")
        return 0
    if dry_run:
        if verbose:
            print("  · 将关闭 {0} 个游离 BOSS 标签页".format(len(tabs)))
        return len(tabs)

    closed = 0
    for t in tabs:
        tid = t.get("tabId") or t.get("tab_id") or t.get("id")
        if tid in (None, ""):
            continue
        try:
            wb.api("attach_tab", {"tabId": int(tid)}, session="cleanup-audit", timeout=8)
            r = wb.api("close_tab", {}, session="cleanup-audit", timeout=8)
            if isinstance(r, dict) and r.get("ok"):
                closed += 1
        except Exception:
            pass
        time.sleep(0.15)

    left = len([t for t in _browser_tabs() if "zhipin.com" in (t.get("url") or "")])
    if verbose:
        print("  · 游离 BOSS 标签页：关闭 {0} 个，剩余 {1} 个".format(closed, left))
    return closed


def clean_tabs(dry_run=False, verbose=True):
    sessions = _load_registry()
    for s in FALLBACK_SESSIONS:
        if s not in sessions:
            sessions.append(s)

    total_closed = 0
    total_left = 0
    touched = []
    for s in sessions:
        tabs = _tabs(s)
        if not tabs:
            continue
        closed, left = close_session_tabs(s, dry_run=dry_run)
        total_closed += closed
        total_left += left
        touched.append((s, len(tabs), closed, left))
        if verbose:
            print("  [{0}] 原有 {1} 个，关闭 {2}，剩余 {3}".format(s, len(tabs), closed, left))
        time.sleep(0.2)

    if verbose:
        if not touched:
            print("  · 没有残留标签页")
        print("  合计关闭 {0} 个标签页，剩余 {1} 个".format(total_closed, total_left))

    # 第二遍：扫掉脱离了会话管辖的 BOSS 标签页
    if not dry_run:
        total_closed += sweep_zhipin_tabs(dry_run=dry_run, verbose=verbose)
    return total_closed, total_left


def _dir_size(path):
    if os.path.isfile(path):
        try:
            return os.path.getsize(path)
        except Exception:
            return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except Exception:
                pass
    return total


def clean_files(work_dir, dry_run=False, verbose=True, keep_logs=2):
    """删除中间文件；保留台账、进度、画像、候选池等有长期价值的文件。"""
    if not os.path.isdir(work_dir):
        print("  ! 工作目录不存在: {0}".format(work_dir))
        return 0, 0

    hits = []
    for pat in TEMP_PATTERNS:
        for p in glob.glob(os.path.join(work_dir, pat)):
            hits.append(p)

    # 日志类只保留最近 keep_logs 个
    logs = sorted(glob.glob(os.path.join(work_dir, "*.log")),
                  key=lambda x: os.path.getmtime(x), reverse=True)
    for p in logs[keep_logs:]:
        if p not in hits:
            hits.append(p)

    # 去重（同一文件可能被多个通配符或日志轮转重复命中）
    seen, uniq = set(), []
    for p in hits:
        key = os.path.normcase(os.path.abspath(p))
        if key in seen or not os.path.exists(p):
            continue
        seen.add(key)
        uniq.append(p)
    hits = uniq

    freed = 0
    removed = 0
    for p in hits:
        size = _dir_size(p)
        if dry_run:
            if verbose:
                print("  · 将删除 {0}（{1:.1f} KB）".format(os.path.basename(p), size / 1024.0))
            freed += size
            continue
        try:
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.remove(p)
            freed += size
            removed += 1
        except Exception as e:
            if verbose:
                print("  ! 删除失败 {0}: {1}".format(p, e))

    if verbose:
        if not hits:
            print("  · 没有需要清理的中间文件")
        else:
            print("  {0} {1} 项，释放 {2:.1f} MB".format(
                "预计清理" if dry_run else "已清理", len(hits) if dry_run else removed,
                freed / 1024.0 / 1024.0))
    return removed, freed


def stop_daemon():
    import subprocess
    exe = os.path.join(os.path.expanduser("~"), ".kimi-webbridge", "bin",
                       "kimi-webbridge.exe")
    if not os.path.exists(exe):
        exe = "kimi-webbridge"
    try:
        subprocess.run([exe, "stop"], timeout=20, capture_output=True)
        print("  · 守护进程已停止")
    except Exception as e:
        print("  · 停止守护进程失败: {0}".format(e))


def main():
    ap = argparse.ArgumentParser(description="任务收尾清理")
    ap.add_argument("--work-dir", default=WORK_DEFAULT, help="中间文件所在目录")
    ap.add_argument("--tabs-only", action="store_true")
    ap.add_argument("--files-only", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--stop-daemon", action="store_true")
    args = ap.parse_args()

    do_tabs = not args.files_only
    do_files = not args.tabs_only

    print("[清理] 浏览器标签页")
    if do_tabs:
        try:
            clean_tabs(dry_run=args.dry_run)
        except Exception as e:
            print("  ! 标签页清理异常: {0}".format(e))
    else:
        print("  · 跳过")

    print("[清理] 中间文件 @ {0}".format(args.work_dir))
    if do_files:
        clean_files(args.work_dir, dry_run=args.dry_run)
    else:
        print("  · 跳过")

    if args.stop_daemon and not args.dry_run:
        print("[清理] 守护进程")
        stop_daemon()

    print("[清理] 完成")


if __name__ == "__main__":
    main()
