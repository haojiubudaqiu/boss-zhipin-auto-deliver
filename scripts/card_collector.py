#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""卡片采集器：按「城市 × 关键词」翻搜索结果页，把岗位卡片存成候选池。

为什么要有它
------------
投递器需要一份"待投清单"。BOSS 的列表接口 `/wapi/zpgeek/search/joblist.json`
带签名风控（常见返回 code 37「环境异常」），批量调用必挂。所以这里走页面通道：
打开搜索页，从 DOM 里读卡片，每页 15 条，稳定、无签名问题，慢一点但够用。

输出
----
`<state-dir>/cand_pool.json`，每条字段与投递器共用：
    jobId / title / company / salary / salary_max_k / city / area /
    experience / degree / industry / anon / proxy / rank / kw

用法
----
    # 城市从 user_profile.json 的 cities 段取
    python scripts/card_collector.py --pages 2

    # 临时指定城市（可带城市码，不带就去内置表 / city_codes.json 里查）
    python scripts/card_collector.py --cities "重庆,成都" --keywords "C++,C++开发"

    # 只采一个城市一个词，看看通道通不通
    python scripts/card_collector.py --cities "重庆:101040100" --keywords "C++" --pages 1

城市码怎么来：打开 https://www.zhipin.com/ ，顶部切到目标城市，地址栏
`...?city=101040100` 里的数字就是。内置表只覆盖常见城市，缺的写进
`<state-dir>/city_codes.json`（形如 {"城市名": "城市码"}）即可。
"""

import argparse
import json
import os
import re
import sys
import time
from urllib.parse import quote

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import selection as sel          # noqa: E402
from scripts import webbridge_client as wb   # noqa: E402

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_STATE_DIR = os.environ.get("BOSS_STATE_DIR") or os.path.expanduser("~/.boss_zhipin_deliver")

EXTRACT_JS = r"""
(function(){
  var out = [];
  var cards = document.querySelectorAll('.job-card-box, li.job-card-wrapper');
  for (var i = 0; i < cards.length; i++) {
    var c = cards[i];
    var a = c.querySelector('a[href*="/job_detail/"]');
    var href = a ? a.getAttribute('href') : '';
    var m = href.match(/job_detail\/([A-Za-z0-9_-]+)\.html/);
    if (!m) continue;
    function g(s){var e=c.querySelector(s);return e?(e.innerText||'').trim():'';}
    var tags = [];
    c.querySelectorAll('.tag-list li, .job-card-left .tag-list li').forEach(function(x){
      var t=(x.innerText||'').trim(); if(t) tags.push(t);
    });
    var txt = (c.innerText||'').replace(/\s+\n/g,'\n').trim();
    out.push({jobId:m[1], name:g('.job-name'), salary:g('.job-salary'), area:g('.job-area'),
              comp:g('.company-name'), tags:tags.join('|'), txt:txt});
  }
  return JSON.stringify(out);
})()
"""

EXP_SET = {"经验不限", "1年以内", "1-3年", "3-5年", "5-10年", "10年以上", "在校/应届", "应届生"}
DEG_SET = {"初中及以下", "中专/中技", "高中", "大专", "本科", "硕士", "博士", "学历不限"}


def _clean(s):
    """清洗 BOSS 的私有区字符。

    BOSS 会把薪资里的数字用私有区码位（0xE031-0xE03A）替代，
    直接删掉会得到「-K·13薪」这种残废字符串；先用 webbridge_client 的解码表
    还原成数字，再删掉剩余的图标字符。
    """
    text = s or ""
    try:
        text = wb.decrypt_salary(text)
    except Exception:
        pass
    return re.sub(r"[\ue000-\uf8ff]", "", text).strip()


def salary_max_k(s):
    """「10-15K·13薪」→ 15.0；「200-300元/天」按 22 天折算。"""
    text = s or ""
    m = re.findall(r"([\d.]+)\s*[Kk千]", text)
    if m:
        return max(float(x) for x in m)
    m = re.findall(r"([\d.]+)\s*元/天", text)
    if m:
        return max(float(x) for x in m) / 1000 * 22
    # 「15000-40000元/月」这类不带 K 的写法，直接按元换算
    m = re.findall(r"([\d.]+)\s*元/月", text)
    if m:
        return max(float(x) for x in m) / 1000
    return 0.0


def parse_card(it):
    """把 DOM 抓到的原始卡片转成候选池字段。"""
    txt = _clean(it.get("txt") or "")
    lines = [x.strip() for x in txt.split("\n") if x.strip()]
    exp = deg = ind = city = ""
    tags = [_clean(t) for t in (it.get("tags") or "").split("|") if _clean(t)]
    for t in tags:
        if t in EXP_SET and not exp:
            exp = t
        elif t in DEG_SET and not deg:
            deg = t
        elif not ind:
            ind = t
    # 「重庆·高新区」→ 重庆
    for ln in lines:
        m = re.match(r"^([\u4e00-\u9fa5]{2,8})·", ln)
        if m:
            city = m.group(1)
            break
    comp = _clean(it.get("comp") or "")
    if not comp and len(lines) >= 2:
        comp = lines[-2]
    title = _clean(it.get("name") or "") or (lines[0] if lines else "")
    salary = _clean(it.get("salary") or "")
    return {
        "jobId": it.get("jobId"),
        "title": title,
        "company": comp,
        "salary": salary,
        "salary_max_k": salary_max_k(salary),
        "city": city,
        "area": _clean(it.get("area") or ""),
        "experience": exp,
        "degree": deg,
        "industry": ind,
        "anon": sel.is_anon_company(comp),
        "proxy": False,
    }


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def city_code_map(state_dir):
    """城市码来源：内置表 → 用户补充表 → profile。"""
    m = {}
    for p in (os.path.join(SKILL_DIR, "scripts", "city_codes.json"),
              os.path.join(state_dir, "city_codes.json")):
        m.update({str(k): str(v) for k, v in (load_json(p, {}) or {}).items()})
    for c in (sel.load_profile().get("cities") or []):
        if isinstance(c, dict) and c.get("name") and c.get("code"):
            m[str(c["name"])] = str(c["code"])
    prof = sel.load_profile()
    if prof.get("target_city") and prof.get("city_code"):
        m.setdefault(str(prof["target_city"]), str(prof["city_code"]))
    return m


GROUP_PRIORITY = {"core": {1}, "secondary": {2}, "tertiary": {3}}


def resolve_cities(spec, state_dir, group=""):
    """解析 --cities：支持 "重庆,成都" 或 "重庆:101040100"；空则用 profile。

    group 可按画像里的 priority 过滤：core(1) / secondary(2) / tertiary(3)，
    逗号可多选，留空或 all 表示全选。
    """
    cmap = city_code_map(state_dir)
    if not spec:
        prof = sel.load_profile()
        items = [c for c in (prof.get("cities") or []) if isinstance(c, dict)]
        if group and group.strip().lower() not in ("", "all"):
            want = set()
            for g in group.split(","):
                want |= GROUP_PRIORITY.get(g.strip().lower(), set())
            items = [c for c in items if int(c.get("priority") or 2) in want]
        names = [c.get("name") for c in items]
        if not names and prof.get("target_city"):
            names = [prof["target_city"]]
        spec = ",".join([n for n in names if n])
    out, missing = [], []
    for item in [x.strip() for x in (spec or "").split(",") if x.strip()]:
        if ":" in item:
            name, code = item.split(":", 1)
            out.append((name.strip(), code.strip()))
            continue
        code = cmap.get(item)
        if code:
            out.append((item, code))
        else:
            missing.append(item)
    return out, missing


def default_keywords():
    prof = sel.load_profile()
    kws = [k for k in (prof.get("search_keywords") or []) if k]
    return kws[:3] or ["开发"]


def collect(cities, keywords, pages, session, wait, state_dir, limit=0):
    pool_path = os.path.join(state_dir, "cand_pool.json")
    gathered = {c["jobId"]: c for c in (load_json(pool_path, []) or []) if c.get("jobId")}
    base = len(gathered)
    rules = sel.get_rules()

    for city, code in cities:
        for kw in keywords:
            for page in range(1, pages + 1):
                url = ("https://www.zhipin.com/web/geek/jobs?query=%s&city=%s&page=%d"
                       % (quote(kw), code, page))
                try:
                    wb.navigate(url, wait_range=(wait, wait + 0.8), session=session)
                except Exception as e:
                    print("  [!] 打开失败 {0}/{1}/p{2}: {3!r}".format(city, kw, page, e), flush=True)
                    continue

                raw = wb.evaluate(EXTRACT_JS, session=session) or "[]"
                try:
                    items = json.loads(raw)
                except Exception:
                    items = []
                if not items:
                    body = wb.evaluate("(document.body?document.body.innerText:'').slice(0,300)",
                                       session=session) or ""
                    if any(k in body for k in ("验证", "登录", "异常")):
                        print("  [!] 页面可能是登录页/验证页，先确认浏览器状态：{0}".format(
                            body.replace("\n", " ")[:60]), flush=True)
                    break

                added = 0
                for it in items:
                    c = parse_card(it)
                    jid = c.get("jobId")
                    if not jid:
                        continue
                    # 部分卡片正文没有「城市·区」行，用本次查询的城市兜底，
                    # 否则城市为空会被排到最后一档，排序就失真了
                    if not c.get("city"):
                        c["city"] = city
                    if jid in gathered:
                        # 已存在就只补空字段，不覆盖更完整的历史记录
                        old = gathered[jid]
                        for k, v in c.items():
                            if v not in (None, "", 0) and not old.get(k):
                                old[k] = v
                        continue
                    c["rank"] = sel.city_rank(c["city"], rules)
                    c["kw"] = kw
                    c["collected_at"] = int(time.time())
                    gathered[jid] = c
                    added += 1

                print("  [{0}/{1}/p{2}] 抓到 {3} 条，新增 {4}，累计 {5}".format(
                    city, kw, page, len(items), added, len(gathered)), flush=True)

                with open(pool_path, "w", encoding="utf-8") as f:
                    json.dump(sorted(gathered.values(),
                                     key=lambda x: (x.get("rank", 2),
                                                    -float(x.get("salary_max_k") or 0))),
                              f, ensure_ascii=False, indent=1)
                if len(items) < 8 or (limit and len(gathered) >= limit):
                    break
            if limit and len(gathered) >= limit:
                break

    print("\n[候选池] {0} -> {1}（新增 {2}）  {3}".format(
        base, len(gathered), len(gathered) - base, pool_path), flush=True)
    return len(gathered)


def main():
    ap = argparse.ArgumentParser(
        description="BOSS直聘卡片采集器（DOM 通道，避开列表接口风控）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    ap.add_argument("--cities", default="", help='城市，逗号分隔；可带城市码如 "重庆:101040100"')
    ap.add_argument("--group", default="",
                    help="按画像 cities 的 priority 取城市：core / secondary / tertiary，"
                         "可逗号多选，如 core,tertiary；不填则全选")
    ap.add_argument("--keywords", "--kw", dest="keywords", default="",
                    help="搜索关键词，逗号分隔；默认取 profile 的 search_keywords 前 3 个")
    ap.add_argument("--pages", type=int, default=1, help="每个关键词翻几页（每页约 15 条）")
    ap.add_argument("--session", default="", help="浏览器会话名，默认 <session_name>-collect")
    ap.add_argument("--wait", type=float, default=3.6, help="每次翻页后的等待秒数")
    ap.add_argument("--state-dir", default=DEFAULT_STATE_DIR, help="候选池/台账目录")
    ap.add_argument("--limit", type=int, default=0, help="候选池达到多少条就停")
    args = ap.parse_args()

    os.makedirs(args.state_dir, exist_ok=True)
    cities, missing = resolve_cities(args.cities, args.state_dir, args.group)
    if missing:
        print("[!] 这些城市没有城市码，已跳过：{0}".format("、".join(missing)))
        print("    补法：打开 zhipin.com 切到该城市，地址栏 ?city= 后面的数字，写进 "
              "{0}/city_codes.json，或写成 \"城市:城市码\"。".format(args.state_dir))
    if not cities:
        print("[×] 没有可用城市。用 --cities 指定，或在 user_profile.json 的 cities 段填好。")
        sys.exit(2)

    keywords = [k.strip() for k in (args.keywords or "").split(",") if k.strip()] or default_keywords()
    session = args.session or (wb.SESSION + "-collect")

    from scripts import cleanup
    cleanup.register_session(session)

    if not wb.health_check():
        print("[×] 连不上浏览器扩展（127.0.0.1:10086）。先启动 Kimi WebBridge 并确认浏览器已登录 BOSS。")
        sys.exit(3)

    print("[采集] 城市 {0} × 关键词 {1} × {2} 页".format(
        "/".join([c[0] for c in cities]), "/".join(keywords), args.pages))
    try:
        collect(cities, keywords, args.pages, session, args.wait, args.state_dir, args.limit)
    finally:
        # 采完就关页，别把标签页留在浏览器里
        try:
            cleanup.close_session_tabs(session)
            print("[采集] 已关闭采集用的标签页")
        except Exception as e:
            print("[采集] 关标签页失败（可稍后跑 cleanup.py）：{0}".format(e))


if __name__ == "__main__":
    main()
