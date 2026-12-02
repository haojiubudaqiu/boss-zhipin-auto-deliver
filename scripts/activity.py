# -*- coding: utf-8 -*-
"""BOSS 活跃度解析与过滤（本地版新增功能）。

BOSS 直聘在职位详情页的招聘者信息区会展示活跃度文案，常见形态：
    在线 / 刚刚活跃 / 今日活跃 / 3日内活跃 / 本周活跃 /
    2周内活跃 / 本月活跃 / 2月内活跃 / 3月内活跃 / 半年前活跃

本模块把文案归一化成「最近活跃天数」，供 read 阶段按阈值过滤，
避免把简历投给长期不上线的招聘者。解析失败一律放行，交给语义层判断，
不会因为读不到活跃度而误杀岗位。
"""

import re

# 顺序重要：越精确、越短的规则放前面
_ACTIVITY_RULES = [
    (r"刚刚活跃|今日活跃|今天活跃|当前在线|在线", 0, "在线/今日活跃"),
    (r"三日内活跃|3日内活跃", 3, "3日内活跃"),
    (r"一周内活跃|本周活跃|7日内活跃", 7, "本周活跃"),
    (r"两周内活跃|2周内活跃|14日内活跃", 14, "2周内活跃"),
    (r"一个月内活跃|本月活跃|30日内活跃", 30, "本月活跃"),
    (r"两个月内活跃|2月内活跃|60日内活跃", 60, "2月内活跃"),
    (r"三个月内活跃|3月内活跃|90日内活跃", 90, "3月内活跃"),
    (r"半年前活跃|半年内活跃|180日内活跃", 180, "半年前活跃"),
    (r"一年前活跃|一年内活跃", 365, "一年内活跃"),
]

_ACTIVITY_HINT = ("活跃", "在线")


def parse_activity(text):
    """从 JD 面板文本中解析招聘者活跃度。

    返回 {"days": int|None, "label": str, "raw": str}。
    只扫描较短的、含「活跃/在线」的片段，避免在整篇 JD 正文里误命中。
    """
    if not text:
        return {"days": None, "label": "", "raw": ""}
    candidates = []
    for line in re.split(r"[\n\r]+", str(text)):
        line = line.strip()
        if not line or len(line) > 40:
            continue
        if any(h in line for h in _ACTIVITY_HINT):
            candidates.append(line)
    hay = " ".join(candidates) if candidates else str(text)[:2000]
    for pattern, days, label in _ACTIVITY_RULES:
        m = re.search(pattern, hay)
        if m:
            return {"days": days, "label": label, "raw": m.group(0)}
    return {"days": None, "label": "", "raw": ""}


def activity_verdict(activity, cfg):
    """按配置判断是否需要拦截。

    cfg 形如：
        {"enabled": true, "max_inactive_days": 7, "hard_filter": false}

    返回 (blocked: bool, reason: str)。
    - enabled=false 或解析不到活跃度：一律放行
    - 超过阈值但 hard_filter=false：放行，仅由上层打印提示，交给 AI 参考
    - 超过阈值且 hard_filter=true：拦截
    """
    if not cfg or not cfg.get("enabled"):
        return False, ""
    days = (activity or {}).get("days")
    if days is None:
        return False, ""
    max_days = cfg.get("max_inactive_days")
    if max_days in (None, ""):
        return False, ""
    try:
        max_days = int(max_days)
    except (TypeError, ValueError):
        return False, ""
    if days > max_days and cfg.get("hard_filter"):
        label = (activity or {}).get("label") or f"{days}天"
        return True, f"BOSS 活跃度 {label}，超过 {max_days} 天阈值"
    return False, ""


if __name__ == "__main__":
    import sys

    text = " ".join(sys.argv[1:]) or "3日内活跃"
    act = parse_activity(text)
    cfg = {"enabled": True, "max_inactive_days": 7, "hard_filter": True}
    print(f"输入  : {text}")
    print(f"解析  : {act}")
    print(f"7天阈值(硬过滤): {activity_verdict(act, cfg)}")
