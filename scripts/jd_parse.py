#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""岗位详情页解析：把 `document.body.innerText` 拆成结构化字段。

详情页没有稳定的 JSON 接口（`/wapi/...` 有签名风控），但正文的排版很规矩：
招聘者活跃度、地点/经验/学历三连、职位描述段落。用正则在纯文本上解析，
比抓 DOM 更抗改版——改版后通常只是顺序或标签变化，正文关键词还在。

`parse_detail()` 返回：
    {
      "activity": "今日活跃", "activity_days": 0,
      "city": "重庆", "exp": "1-3年", "degree": "本科",
      "company": "某某科技", "title": "C++开发工程师", "salary": "10-15K",
      "jd": "职位描述正文……"
    }

用法：
    from scripts.jd_parse import parse_detail
    d = parse_detail(text)

单独跑一页做校对（把详情页正文存成 txt 后）：
    python scripts/jd_parse.py page.txt
"""

import json
import re
import sys

# 招聘者活跃度 → 最近活跃天数
_ACTIVITY_RE = re.compile(
    r"(刚刚|今日|本周|今日内|\d+\s*日内|\d+\s*周内|\d+\s*月内|\d+\s*个月前|半年前|"
    r"\d+\s*天前|\d+\s*小时前|\d+\s*分钟前|昨天|前天)活跃")

# 「重庆 1-3年 本科」/「重庆 经验不限 学历不限」
_LOCATION_RE = re.compile(
    r"([\u4e00-\u9fa5]{2,6})\s+(经验不限|在校/应届|应届生|应届|\d+\s*年以内|"
    r"\d+\s*-\s*\d+\s*年|\d+\s*年以上|经验\d.*?年)\s+"
    r"(初中及以下|中专/中技|高中|大专|本科|硕士|博士|学历不限)")

_COMPANY_RE = re.compile(r"公司基本信息\s*\n\s*([^\n]{2,40})")
_JD_RE = re.compile(r"职位描述\s*\n(.*?)(BOSS\s*安全提示|竞争力分析|公司介绍|工商信息)", re.S)
_TITLE_SALARY_RE = re.compile(
    r"招聘中\s*\n\s*([^\n]{2,50})\s+([\d.]+\s*-\s*[\d.]+\s*[Kk千元天]+\S*)")


def activity_to_days(label):
    """把活跃度文案换算成天数，便于统一阈值比较。"""
    if not label:
        return None
    if label in ("刚刚", "今日", "今日内", "昨天", "前天") or \
            any(k in label for k in ("天前", "小时前", "分钟前")):
        return 0
    if "日内" in label:
        return int(re.sub(r"\D", "", label) or 0)
    if "周内" in label:
        return int(re.sub(r"\D", "", label) or 1) * 7
    if "月内" in label or "个月前" in label:
        return int(re.sub(r"\D", "", label) or 1) * 30
    if label == "本周":
        return 3
    if label == "半年前":
        return 180
    return None


def parse_detail(text):
    """从详情页 innerText 提取关键信息；解析不到的字段留空，不猜。"""
    t = text or ""
    out = {"activity": "", "activity_days": None, "jd": "", "city": "",
           "exp": "", "degree": "", "company": "", "title": "", "salary": ""}

    m = _ACTIVITY_RE.search(t)
    if m:
        out["activity"] = m.group(0)
        out["activity_days"] = activity_to_days(m.group(1))

    m = _LOCATION_RE.search(t)
    if m:
        out["city"], out["exp"], out["degree"] = m.group(1), m.group(2), m.group(3)
    else:
        m2 = re.search(r"([\u4e00-\u9fa5]{2,6})\s+经验不限\s+学历不限", t)
        if m2:
            out["city"] = m2.group(1)

    m = _COMPANY_RE.search(t)
    if m:
        out["company"] = m.group(1).strip()

    m = _JD_RE.search(t)
    if m:
        out["jd"] = m.group(1).strip()

    m = _TITLE_SALARY_RE.search(t)
    if m:
        out["title"], out["salary"] = m.group(1).strip(), m.group(2).strip()

    return out


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)
    with open(sys.argv[1], encoding="utf-8") as f:
        body = f.read()
    print(json.dumps(parse_detail(body), ensure_ascii=False, indent=2))
