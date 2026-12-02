#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""岗位分层（优中选优）：把"投什么"从一刀切改成阶梯式取舍。

三层结构
  1 类  一类·C++应届可投   —— C/C++ 开发岗，经验不限或明确应届；最优先
  2 类  二类·C++有经验门槛 —— C/C++ 或泛开发岗，但有 1-3 年 / 3-5 年门槛；
                              次优先，仍排在兜底档之前
  3 类  三类·编程教学兜底   —— 编程/计算机类讲师、少儿编程老师等；
                              只有一、二类投完还差量时才用，且可设配额
  None  直接排除            —— 销售/客服/行政、匿名与外包、硕博门槛、
                              5 年以上资深岗、与编程无关的学科辅导

为什么不是"硬卡"
  1-3 年经验、编程老师这类岗位不是不能投，而是"排后面"。硬卡会把候选池砍到
  个位数，完全不卡又会把教学岗投在开发岗前面。分层 + 排序 + 配额，能同时满足
  "优先投对口的" 和 "把量投满"。

用法
  from scripts.job_tier import classify, sort_key, summarize
  tier, why = classify(card)          # tier=None 表示排除
  if tier is not None: jobs.append((tier, why, card))
  jobs.sort(key=lambda x: sort_key(x[2], x[0]))

  python scripts/job_tier.py pool.json   # 自测：看一份候选池的分层分布
"""

import json
import re
import sys

# ---------- 城市优先级（按用户画像：川渝 > 湖北 > 全国）----------
CORE_CITY = ["重庆", "成都", "绵阳", "德阳", "宜宾", "泸州", "南充", "达州", "自贡",
             "内江", "乐山", "眉山", "遂宁", "广安", "雅安", "广元", "巴中", "资阳",
             "攀枝花", "西昌"]
TIER2_CITY = ["武汉", "黄冈", "宜昌", "襄阳", "孝感", "荆州", "黄石", "十堰", "鄂州",
              "荆门", "咸宁", "随州", "恩施", "仙桃", "潜江", "天门"]

# ---------- 一律排除 ----------
BIG_COMPANY = ["华为", "字节", "抖音", "腾讯", "阿里巴巴", "阿里云", "美团", "京东",
               "百度", "快手", "拼多多", "网易", "滴滴", "小米", "蚂蚁", "中兴",
               "大疆", "商汤", "旷视", "科大讯飞", "海康", "大华", "蔚来", "理想汽车",
               "小鹏", "比亚迪", "宁德时代", "金山", "360", "携程", "哔哩哔哩",
               "联想", "OPPO", "vivo", "荣耀", "浪潮", "紫光", "新华三",
               "中国移动", "中国电信", "中国联通", "国家电网",
               "软通", "法本", "中科创达", "诚迈", "华苏", "德科", "中软", "博彦",
               "文思", "纬创", "佰钧成", "易思博", "中电金信", "神州数码", "赛意",
               "汉得", "东软", "中科软", "劳务", "派遣", "外包", "人力资源", "人力服务"]

NON_DEV_TITLE = ["销售", "导购", "营业员", "客服", "主播", "合伙人", "行政", "人事",
                 "财务", "会计", "文员", "店员", "实施", "售前", "售后", "美工",
                 "设计师", "课程顾问", "运营", "市场"]

BAD_DEGREE = ["硕士", "博士", "研究生", "MBA"]

SKIP_DIRECTION = ["ros2", "slam", "芯片验证", "验证工程师", "大模型推理", "深度学习框架",
                  "算法研究员", "fpga", "ic验证", "数字前端", "版图", "测试开发"]

# ---------- 三类：编程教学 ----------
TEACH_SUBJECT = ["编程", "计算机", "软件", "python", "java", "c++", "信奥", "信息学",
                 "少儿编程", "机器人编程", "代码", "it培训", "开发讲师", "技术讲师"]
TEACH_ROLE = ["讲师", "老师", "教师", "助教", "教学", "培训师", "教练", "答疑", "教研"]
OFF_TOPIC = ["物理", "化学", "数学", "语文", "英语", "日语", "韩语", "法语", "德语",
             "音乐", "美术", "舞蹈", "书法", "政治", "历史", "地理", "生物", "雅思",
             "托福", "考研", "公务员", "驾照", "健身", "钢琴"]

CPP_KW = ["c++", "c＋＋", "c/c++", "cc++", "c语言", "cpp"]
DEV_KW = ["开发", "研发", "工程师", "程序员", "架构", "软件", "技术", "算法",
          "后端", "服务端", "客户端", "编程", "coding", "developer"]
FRESH_EXP = ("经验不限", "1年以内", "在校/应届", "应届生", "无经验")


def city_of(raw):
    return re.sub(r"[·\s].*$", "", raw or "").strip()


def city_rank(city):
    c = city or ""
    if any(x in c for x in CORE_CITY):
        return 0
    if any(x in c for x in TIER2_CITY):
        return 1
    return 2


def classify(card):
    """返回 (tier, 原因)。tier ∈ {1,2,3,None}"""
    if card.get("anon") or card.get("proxy"):
        return None, "匿名/代招"
    comp = card.get("company") or ""
    if comp.startswith("某") or "某大型" in comp or "某知名" in comp:
        return None, "匿名公司"
    for b in BIG_COMPANY:
        if b in comp:
            return None, f"排除机构「{b}」"

    title = card.get("title") or ""
    low = title.lower()
    for b in NON_DEV_TITLE:
        if b in title:
            return None, f"非开发岗「{b}」"

    deg = card.get("degree") or ""
    if any(d in deg for d in BAD_DEGREE):
        return None, f"学历{deg}"

    exp = card.get("experience") or ""
    if any(d in exp for d in ("5-10年", "10年以上", "5年以上")):
        return None, f"经验{exp}"

    is_cpp = any(k in low for k in CPP_KW)
    is_dev = any(k in title for k in DEV_KW)
    teach_role = any(k in title for k in TEACH_ROLE)
    teach_subject = any(k in low for k in TEACH_SUBJECT)

    if teach_role and any(k in title for k in OFF_TOPIC) and not is_cpp:
        return None, "非编程类教学"
    if teach_role and teach_subject:
        return 3, "编程教学（兜底）"
    if teach_role:
        return None, "非编程类教学"
    if not is_cpp and not is_dev:
        return None, "非开发岗"

    if is_cpp and (not exp or exp in FRESH_EXP):
        return 1, "C++/经验不限"
    if is_cpp:
        return 2, f"C++/{exp}"
    return 2, f"泛开发/{exp or '经验未标'}"


def sort_key(card, tier=None):
    """排序键：分层 → 城市优先级 → 薪资倒序"""
    t = tier if tier is not None else (classify(card)[0] or 9)
    return (t, city_rank(city_of(card.get("city"))),
            -float(card.get("salary_max_k") or 0))


def summarize(cards):
    """统计分层分布，返回 (Counter-like dict, 排除原因 dict)"""
    from collections import Counter
    tiers, reasons = Counter(), Counter()
    for c in cards:
        t, why = classify(c)
        if t is None:
            reasons[why.split("「")[0]] += 1
        else:
            tiers[t] += 1
    return tiers, reasons


TIER_LABEL = {1: "一类·C++应届可投", 2: "二类·C++有经验门槛", 3: "三类·编程教学兜底"}


def _selftest(path):
    with open(path, encoding="utf-8") as f:
        cards = json.load(f)
    tiers, reasons = summarize(cards)
    print(f"候选 {len(cards)} 条")
    for t in sorted(tiers):
        print(f"  {TIER_LABEL[t]}: {tiers[t]}")
    print("  排除:", reasons.most_common(8))
    print("\n按分层排序前 8 条：")
    ranked = sorted(cards, key=lambda c: sort_key(c))
    for c in ranked[:8]:
        print("  ", classify(c)[0], "|", city_of(c.get("city")), "|",
              c.get("title"), "|", c.get("experience"))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)
    _selftest(sys.argv[1])
