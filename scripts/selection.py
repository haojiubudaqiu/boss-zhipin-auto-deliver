#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""选岗规则（单一来源）——"投什么、先投谁、什么永不投"都从这里出。

为什么单独抽一个模块
--------------------
这些规则原本散落在 `job_tier.py` 与投递脚本里各写一份：排除哪些公司、哪些
标题不算开发岗、几年经验算资深、城市怎么排优先级。改一处漏一处，别人拿去
用还得在两个文件里同时改自己的方向。

现在只有一份：**通用默认值在本文件**，**个性化写在 `user_profile.json` 的
`selection` 段**，合并后供 `job_tier.py` / `batch_deliver.py` 共用。

profile 里的 `selection` 段可以只写你要改的几项，其余自动继承默认值：

    "selection": {
      "primary_keywords": ["C++", "C语言"],
      "exclude_company_keywords": ["华为", "字节"],
      "exclude_experience_over": 5,
      "city_priority": {"core": ["重庆", "成都"], "secondary": ["武汉"]}
    }

兼容旧字段
----------
`prefer_no_big_company` / `prefer_no_headhunter` / `anon_company_forbidden` /
`c_exclude` / `t_exclude` 这些老字段仍然生效，会被翻译成新规则，不必重写配置。
"""

import json
import os
import re

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILE_FILE = os.path.join(SKILL_DIR, "user_profile.json")

# ---------------------------------------------------------------- 默认规则
# 默认面向"找开发/技术岗"的通用场景；换方向只改 profile，不用改代码。
DEFAULT_RULES = {
    # 一类/二类的判定依据：标题命中其一即视为"本方向"。留空 = 不限定技术栈。
    "primary_keywords": [],

    # 判断"是不是开发岗"的标题词
    "dev_title_keywords": [
        "开发", "研发", "工程师", "程序员", "架构", "软件", "技术", "算法",
        "后端", "服务端", "客户端", "编程", "coding", "developer",
    ],

    # 判断"是不是软件类岗位"的标题词。
    # 光有"工程师/开发/研发"不够——硬件工程师、工艺工程师、地产开发经理都带这些字，
    # 必须再命中一个软件方向词，才算真的对口。
    "software_title_keywords": [
        "软件", "后端", "服务端", "客户端", "嵌入式", "上位机", "单片机",
        "qt", "mfc", "驱动", "底层", "sdk", "音视频", "网络编程", "协议",
        "linux", "windows", "算法", "程序开发",
        # 细分方向补充：这些岗在 BOSS 上几乎只招 C/C++
        "内核", "rtos", "bsp", "固件", "cad", "gis", "图形", "渲染", "引擎",
        "编解码", "流媒体", "几何", "编译器", "虚拟机", "量化",
    ],

    # 强方向词：标题出现这些，即使 skills 为空、标题也没写 C++，也基本可以确定是
    # C/C++ 岗。校招岗的 skills 字段经常是空的（BOSS 只在社招岗上填技术栈），
    # 只靠 skills 判定会把「27届-嵌入式工程师」「内核开发工程师」全漏到二类。
    # 刻意不放「服务端/后端/软件」——这几个方向可能是 Java/Go，必须靠 skills 佐证。
    "strong_cpp_direction_keywords": [
        "嵌入式", "单片机", "固件", "内核", "驱动", "rtos", "bsp", "上位机",
        "qt", "mfc", "音视频", "编解码", "流媒体", "cad", "gis", "图形",
        "渲染", "几何", "编译器", "虚拟机",
    ],

    # 明明写着别的语言/技术栈、又没有目标方向词的岗位——投了也聊不到一起
    "other_lang_keywords": [],

    # 三类兜底档（教学/培训）——留空即关闭该档
    "teach_subject_keywords": [],
    "teach_role_keywords": [
        "讲师", "老师", "教师", "助教", "教学", "培训师", "教练", "答疑", "教研",
    ],
    # 挂着"老师"名头的跑题学科，兜底档也不收
    "off_topic_keywords": [
        "物理", "化学", "数学", "语文", "英语", "日语", "韩语", "法语", "德语",
        "音乐", "美术", "舞蹈", "书法", "政治", "历史", "地理", "生物",
        "雅思", "托福", "考研", "公务员", "驾照", "健身", "钢琴",
    ],

    # 一律排除
    "exclude_title_keywords": [
        "销售", "导购", "营业员", "客服", "主播", "合伙人", "行政", "人事",
        "财务", "会计", "文员", "店员", "实施", "售前", "售后", "美工",
        "设计师", "课程顾问", "运营", "市场",
    ],
    "exclude_company_keywords": [],
    "exclude_degree_keywords": ["硕士", "博士", "研究生", "MBA"],
    "exclude_experience_over": 5,          # 经验下限 >= 5 年视为资深岗，不投

    # 方向偏离（JD 里出现就放弃）
    "skip_direction_keywords": [],

    # 城市优先级：core 最优先，secondary 次之，tertiary（发达城市带）再次，
    # 其余垫底。注意这**只影响同档位内的排序**，不会把外地岗位直接排除；
    # 岗位匹配度（tier）永远比城市重要。
    "city_priority": {"core": [], "secondary": [], "tertiary": []},

    # 三类兜底是否启用
    "teaching_fallback": True,

    # 三类兜底的城市白名单（留空 = 不限）。教学岗只在这些城市投，
    # 避免为了凑量把外地培训机构也投一遍。
    "teach_city_allow": [],

    # 详情页里 JD 写"要求 N 年以上"时的容忍度：一类岗 N>=3 就退，二类岗 N>=5 才退
    "jd_experience_floor": {"tier1": 3, "tier2": 5},
}

# 大厂/外包名单（仅当 profile 里 prefer_no_big_company = true 时启用）
BIG_COMPANY = [
    "华为", "字节", "抖音", "腾讯", "阿里巴巴", "阿里云", "美团", "京东", "百度",
    "快手", "拼多多", "网易", "滴滴", "小米", "蚂蚁", "中兴", "大疆", "商汤",
    "旷视", "科大讯飞", "海康", "大华", "蔚来", "理想汽车", "小鹏", "比亚迪",
    "宁德时代", "金山", "360", "携程", "哔哩哔哩", "联想", "OPPO", "vivo",
    "荣耀", "浪潮", "紫光", "新华三", "中国移动", "中国电信", "中国联通", "国家电网",
]

# 外包/人力派遣（仅当 profile 里 prefer_no_headhunter = true 时启用）
HEADHUNTER = [
    # 人力外包 / 驻场
    "软通", "法本", "中科创达", "诚迈", "华苏", "德科", "中软", "博彦", "文思",
    "纬创", "佰钧成", "易思博", "中电金信", "神州数码", "赛意", "汉得", "东软",
    "中科软", "劳务", "派遣", "外包", "人力资源", "人力服务",
    # 猎头 / 招聘服务
    "猎头", "代招", "万宝盛华", "科锐", "锐仕方达", "任仕达", "米高蒲志",
    "埃摩森", "人瑞", "邦芒", "中智", "外服", "前程无忧", "智联", "猎聘",
]


# ---------------------------------------------------------------- 基础工具
def load_profile(path=None):
    """读画像；缺失返回 {}，由调用方决定要不要提示。"""
    p = path or PROFILE_FILE
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _merge(base, override):
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif v is not None:
            out[k] = v
    return out


def _lower_all(items):
    return [str(x).strip().lower() for x in (items or []) if str(x).strip()]


def get_rules(profile=None, refresh=False):
    """返回合并后的规则字典（带缓存）。

    profile 传 None 时读 skill 目录下的 user_profile.json；
    显式传 {} 可拿到纯默认规则（自测用）。
    """
    global _CACHE
    if profile is None and not refresh and _CACHE is not None:
        return _CACHE

    prof = load_profile() if profile is None else profile
    rules = _merge(DEFAULT_RULES, prof.get("selection") or {})

    # 老字段翻译
    if prof.get("prefer_no_big_company"):
        rules["exclude_company_keywords"] = list(rules.get("exclude_company_keywords") or []) + BIG_COMPANY
    if prof.get("prefer_no_headhunter"):
        rules["exclude_company_keywords"] = list(rules.get("exclude_company_keywords") or []) + HEADHUNTER
    rules["exclude_company_keywords"] += list(prof.get("c_exclude") or [])
    # 注意：老字段 t_exclude 只作用于串行/AI 流程（job_filter），刻意不合并到这里。
    # 它常把「讲师/教学」一并拉黑，而批量投递要把这类岗位留作三类兜底档；
    # 想彻底禁掉教学岗，把 selection.teach_subject_keywords 置空即可。

    # 城市优先级支持两种写法：selection.city_priority，或顶层 cities[{name,priority}]
    cp = rules.get("city_priority") or {}
    if not any(cp.get(k) for k in ("core", "secondary", "tertiary")):
        core, secondary, tertiary = [], [], []
        for c in (prof.get("cities") or []):
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()
            if not name:
                continue
            pr = int(c.get("priority") or 2)
            if pr == 1:
                core.append(name)
            elif pr == 3:
                tertiary.append(name)
            else:
                secondary.append(name)
        if core or secondary or tertiary:
            rules["city_priority"] = {"core": core, "secondary": secondary,
                                      "tertiary": tertiary}

    # 预先把需要大小写不敏感匹配的列表降为小写
    rules["_primary_low"] = _lower_all(rules.get("primary_keywords"))
    rules["_teach_subject_low"] = _lower_all(rules.get("teach_subject_keywords"))
    rules["_skip_low"] = _lower_all(rules.get("skip_direction_keywords"))

    if profile is None:
        _CACHE = rules
    return rules


_CACHE = None


def hits(text, keywords):
    """text 里是否出现 keywords 中任意一个（大小写不敏感）。"""
    t = (text or "").lower()
    return any(str(k).lower() in t for k in (keywords or []) if str(k))


def first_hit(text, keywords):
    t = (text or "").lower()
    for k in (keywords or []):
        if str(k).lower() in t:
            return str(k)
    return ""


def is_anon_company(name):
    """匿名/代招公司：以「某」开头，或含某大型/某知名等模糊指代。"""
    n = (name or "").strip()
    return n.startswith("某") or any(
        k in n for k in ("某大型", "某知名", "某中型", "某小型", "某上市"))


def city_of(raw):
    """城市名归一化：去掉「·高新区」这类后缀。"""
    return re.sub(r"[·\s].*$", "", raw or "").strip()


CITY_RANK_LABEL = {0: "核心区", 1: "次优先", 2: "发达城市带", 3: "其他"}


def city_rank(city, rules=None):
    """城市分四级：0 核心区 / 1 次优先 / 2 发达城市带 / 3 其他。

    这个值只用于**同一档位内部**的排序和轮转，不是硬门槛——
    外地的好岗位照样会投，只是排在本地后面一点。
    """
    r = rules or get_rules()
    c = city or ""
    cp = r.get("city_priority") or {}
    if any(x and x in c for x in (cp.get("core") or [])):
        return 0
    if any(x and x in c for x in (cp.get("secondary") or [])):
        return 1
    if any(x and x in c for x in (cp.get("tertiary") or [])):
        return 2
    return 3


def experience_years(exp):
    """把「3-5年」「5年以上」「1年以内」解析成下限年数；解析不到返回 None。"""
    s = exp or ""
    if not s:
        return None
    if s in ("经验不限", "在校/应届", "应届生", "无经验", "1年以内"):
        return 0
    m = re.search(r"(\d+)\s*-\s*(\d+)\s*年", s)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d+)\s*年以上", s)
    if m:
        return int(m.group(1))
    return None


def jd_lower_bound(text):
    """从 JD 正文里找「要求 N 年以上经验」的最小 N；没有返回 None。"""
    lo = None
    for pat in (r"(\d+)\s*年以上.{0,6}(?:经验|开发|工作)",
                r"(\d+)\s*年.{0,3}及以上.{0,6}经验",
                r"经验.{0,4}?(\d+)\s*年以上"):
        for m in re.finditer(pat, text or ""):
            n = int(m.group(1))
            if lo is None or n < lo:
                lo = n
    return lo


def describe(rules=None):
    """一行摘要，跑任务时打印出来，方便确认"用的到底是不是我的配置"。"""
    r = rules or get_rules()
    cp = r.get("city_priority") or {}
    parts = [
        "方向词=" + ("/".join(r.get("primary_keywords") or []) or "不限"),
        "排除公司={0}个".format(len(r.get("exclude_company_keywords") or [])),
        "资深门槛>={0}年".format(r.get("exclude_experience_over")),
        "城市优先级=" + " > ".join(
            "/".join(cp.get(k) or []) for k in ("core", "secondary", "tertiary")
            if cp.get(k)) if any(cp.get(k) for k in ("core", "secondary", "tertiary")) else "城市优先级=不限",
        "兜底教学=" + ("开" if r.get("teaching_fallback") and r.get("teach_subject_keywords") else "关"),
    ]
    return " | ".join(parts)


if __name__ == "__main__":
    print(describe())
