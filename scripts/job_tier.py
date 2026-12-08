#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""岗位分层（优中选优）：把"投什么"从一刀切改成阶梯式取舍。

三档结构
--------
  1 类  一类·最匹配   —— 目标方向 + 经验不限/应届；最优先
  2 类  二类·可投     —— 目标方向或泛开发岗，但有 1-3 年 / 3-5 年门槛；
                          次优先，仍排在兜底档之前
  3 类  三类·兜底     —— 教学/培训类（默认要求"编程/计算机"相关）；
                          只有一、二类投完还差量时才用，可设配额
  None  直接排除      —— 销售客服行政、匿名与外包、硕博门槛、
                          超年限资深岗、与方向无关的学科辅导

为什么不是"硬卡"
----------------
1-3 年经验、"编程老师"这类岗位不是不能投，而是"排后面"。硬卡会把候选池砍到
个位数，完全不卡又会把教学岗投在开发岗前面。分层 + 排序 + 配额，能同时满足
"优先投对口的"和"把量投满"。

规则来源
--------
所有关键词都从 `scripts/selection.py` 取（默认值 + user_profile.json 的
`selection` 段）。换行业只改配置，不动这里的代码。

用法
----
  from scripts.job_tier import classify, sort_key, summarize
  tier, why = classify(card)          # tier=None 表示排除
  if tier is not None: jobs.append((tier, why, card))
  jobs.sort(key=lambda x: sort_key(x[2], x[0]))

  python scripts/job_tier.py pool.json            # 自测：看候选池的分层分布
  python scripts/job_tier.py pool.json --json     # 机器可读输出
"""

import json
import os
import sys
from collections import Counter

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import selection as sel  # noqa: E402

TIER_LABEL = {1: "一类·最匹配", 2: "二类·可投", 3: "三类·兜底"}

# 兼容旧名
TIER_NAMES = TIER_LABEL

FRESH_EXP = ("", "经验不限", "1年以内", "在校/应届", "应届生", "无经验")


def classify(card, rules=None):
    """返回 (tier, 原因)。tier ∈ {1, 2, 3, None}"""
    r = rules or sel.get_rules()

    if card.get("anon") or card.get("proxy"):
        return None, "匿名/代招"
    comp = card.get("company") or ""
    if sel.is_anon_company(comp):
        return None, "匿名公司"
    hit = sel.first_hit(comp, r.get("exclude_company_keywords"))
    if hit:
        return None, "排除机构「{0}」".format(hit)

    title = card.get("title") or ""
    low = title.lower()
    hit = sel.first_hit(title, r.get("exclude_title_keywords"))
    if hit:
        return None, "非目标岗「{0}」".format(hit)

    deg = card.get("degree") or ""
    hit = sel.first_hit(deg, r.get("exclude_degree_keywords"))
    if hit:
        return None, "学历{0}".format(deg)

    exp = card.get("experience") or ""
    years = sel.experience_years(exp)
    over = r.get("exclude_experience_over")
    if years is not None and over and years >= int(over):
        return None, "经验{0}".format(exp)

    # 方向偏离在标题就能看出来的，不必开详情页浪费配额
    hit = sel.first_hit(title, r.get("skip_direction_keywords"))
    if hit:
        return None, "方向偏离（{0}）".format(hit)

    # 接口通道会带 skills（岗位技术栈），比标题可靠得多：标题写「后端开发」
    # 看不出语言，skills 里却常常直接列着 c++。有 skills 就以它为准。
    skill_txt = " ".join([str(x).lower() for x in (card.get("skills") or [])])
    skill_primary = bool(skill_txt) and bool(sel.hits(skill_txt, r.get("_primary_low") or []))

    # 标题自己写没写 C/C++：一类最硬的凭据。
    title_primary = bool(r.get("_primary_low")) and sel.hits(low, r["_primary_low"])

    # 标题没写 C++、但本身是 C++ 的典型方向（嵌入式/上位机/Qt/客户端…）时，
    # skills 里明确列了 c++ 也算对口。这里刻意剔掉「算法」：
    # NLP算法、视觉算法这类岗的 skills 几乎都带 c++，但它们不是 C++ 开发岗，
    # 混进一类会把真正对口的岗挤出名额。
    cpp_dir_kw = [k for k in (r.get("software_title_keywords") or []) if k != "算法"]
    cpp_direction = bool(skill_primary) and sel.hits(title, cpp_dir_kw)

    # 强方向词：嵌入式/内核/驱动/RTOS/BSP/Qt/CAD… 这些方向 BOSS 上几乎只招 C/C++，
    # 校招岗又常常不填 skills，所以不看 skills 也认。不放「服务端/后端/软件」——
    # 那几个方向可能是 Java/Go，仍要 skills 佐证。
    cpp_strong = sel.hits(title, r.get("strong_cpp_direction_keywords"))

    primary = skill_primary or title_primary
    soft = sel.hits(title, r.get("software_title_keywords"))
    is_dev = primary or (soft and sel.hits(title, r.get("dev_title_keywords")))
    teach_role = sel.hits(title, r.get("teach_role_keywords"))
    teach_subject = bool(r.get("_teach_subject_low")) and sel.hits(low, r["_teach_subject_low"])

    # 教学岗：先排除跑题学科，再决定能不能进兜底档
    if teach_role:
        if sel.hits(title, r.get("off_topic_keywords")) and not primary:
            return None, "非目标教学（跑题学科）"
        if r.get("teaching_fallback") and teach_subject:
            allow = r.get("teach_city_allow") or []
            city = sel.city_of(card.get("city"))
            if allow and city not in allow:
                return None, "教学岗地区不符（{0}）".format(city or "未知")
            return 3, "教学岗（兜底）"
        return None, "非目标岗（教学）"

    if not is_dev:
        return None, "非目标岗"

    # 只写 Java/Python/前端，且完全没有目标方向词——不是我们要的岗
    other = sel.first_hit(title, r.get("other_lang_keywords"))
    if other and not primary:
        return None, "其它语言方向（{0}）".format(other)

    # skills 明确列了别的语言、又完全没有 C/C++——投了也聊不到一起
    if skill_txt and not primary:
        other = sel.first_hit(skill_txt, r.get("other_lang_keywords"))
        if other:
            return None, "技术栈不符（{0}）".format(other)

    # 一类只给「标题直接写了 C++/C」的应届/经验不限岗。
    # 光靠「经验不限」就进一类的话，网络工程师、软件推广、金蝶实施这些
    # 泛开发岗会挤在队首，把真正对口的 C++ 岗推到后面。
    # 同理，只靠 skills 命中也不给一类：标题写「NLP算法工程师」的岗，skills 里
    # 往往也列着 c++，但那不是 C++ 岗。这类留在二类，排在真正对口岗之后。
    if not exp or exp in FRESH_EXP or years == 0:
        if title_primary or cpp_direction or cpp_strong:
            return 1, "C++应届/经验不限"
        return 2, "泛开发应届（待 JD 校验）"
    if primary:
        return 2, "方向匹配/{0}".format(exp)
    return 2, "泛开发/{0}".format(exp)


def sort_key(card, tier=None, rules=None):
    """排序键：分层 → 城市优先级 → 薪资倒序"""
    t = tier if tier is not None else (classify(card, rules)[0] or 9)
    return (t, sel.city_rank(sel.city_of(card.get("city")), rules),
            -float(card.get("salary_max_k") or 0))


def summarize(cards, rules=None):
    """统计分层分布，返回 (tiers Counter, 排除原因 Counter)"""
    tiers, reasons = Counter(), Counter()
    for c in cards:
        t, why = classify(c, rules)
        if t is None:
            reasons[why.split("「")[0].split("（")[0]] += 1
        else:
            tiers[t] += 1
    return tiers, reasons


def _selftest(path, as_json=False):
    with open(path, encoding="utf-8") as f:
        cards = json.load(f)
    if isinstance(cards, dict):
        cards = cards.get("cards") or cards.get("jobs") or []
    rules = sel.get_rules()
    tiers, reasons = summarize(cards, rules)

    if as_json:
        out = {
            "total": len(cards),
            "rules": sel.describe(rules),
            "tiers": {TIER_LABEL[t]: tiers[t] for t in sorted(tiers)},
            "reasons": dict(reasons.most_common(20)),
            "ranked": [
                {"tier": classify(c, rules)[0], "why": classify(c, rules)[1],
                 "city": sel.city_of(c.get("city")), "title": c.get("title"),
                 "company": c.get("company"), "experience": c.get("experience")}
                for c in sorted(cards, key=lambda x: sort_key(x, rules=rules))[:20]
            ],
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return

    print("候选 {0} 条".format(len(cards)))
    print("规则: " + sel.describe(rules))
    for t in sorted(tiers):
        print("  {0}: {1}".format(TIER_LABEL[t], tiers[t]))
    if not tiers:
        print("  （没有任何候选通过卡片筛选，检查 selection 规则或候选池）")
    print("  排除:", reasons.most_common(8))
    print("\n按分层排序前 8 条：")
    for c in sorted(cards, key=lambda x: sort_key(x, rules=rules))[:8]:
        t, why = classify(c, rules)
        print("   {0} | {1} | {2} | {3} | {4}".format(
            t, sel.city_of(c.get("city")), c.get("title"),
            c.get("experience") or "-", why))


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        sys.exit(0)
    _selftest(args[0], as_json="--json" in sys.argv)
