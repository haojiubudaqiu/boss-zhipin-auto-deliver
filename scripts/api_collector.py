#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BOSS 候选池采集器（接口通道）。

为什么走接口而不是抓 DOM：
  1. 新版搜索页一屏只渲染 15 张卡片，且 page 参数无效、滚动也不触发加载，
     单城单关键词最多只能拿到 15 条，采完 26 个城市也凑不出足够候选；
  2. 搜索接口 /wapi/zpgeek/search/joblist.json 一次返回 30 条，带 resCount
     和 hasMore，可以按需翻页，一城能拿几百条；
  3. 接口还额外给了 skills（技术栈）、proxyJob（是否代招）、bossActiveTimeDesc
     （招聘者活跃度）这些 DOM 上没有或不好解析的字段，选岗判定更准。

接口不需要额外鉴权，只要在已登录 BOSS 的标签页里发请求即可（cookie 自动带上）。
请求间隔留了随机延迟，连续失败会退避，避免触发风控。

用法：
    python scripts/api_collector.py --group tertiary --keywords "C++,Qt" --max-pages 8
    python scripts/api_collector.py --cities "深圳:101280600" --keywords "C++" --max-pages 3
    python scripts/api_collector.py --group core --dry-run      # 只看会采哪些城市
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import card_collector as cc
import selection as sel
import webbridge_client as wb

API = "/wapi/zpgeek/search/joblist.json?scene=1&query={kw}&city={city}&page={page}&pageSize={size}"

# 在页面内发同步 XHR：cookie / Referer 都由浏览器补全，比自己拼请求头稳
FETCH_JS = r"""(function(){
  try{
    var x=new XMLHttpRequest();
    x.open('GET', '%s', false);
    x.setRequestHeader('accept','application/json, text/plain, */*');
    x.send();
    return x.responseText;
  }catch(e){ return 'ERR:'+e.message; }
})()"""


def to_card(it, city_name):
    """接口记录 → 候选池卡片结构（字段名与 card_collector.parse_card 保持一致）。"""
    salary = (it.get("salaryDesc") or "").strip()
    area = (it.get("areaDistrict") or "").strip()
    cname = (it.get("cityName") or city_name or "").strip()
    exp = (it.get("jobExperience") or "").strip()
    if not exp:
        # 实习岗的 jobExperience 常为空，靠 jobLabels 里的「5天/周」这类补
        for t in (it.get("jobLabels") or []):
            if t in cc.EXP_SET:
                exp = t
                break
    return {
        "jobId": it.get("encryptJobId") or it.get("jobId") or "",
        "title": (it.get("jobName") or "").strip(),
        "company": (it.get("brandName") or "").strip(),
        "salary": salary,
        "salary_max_k": cc.salary_max_k(salary),
        "city": cname,
        "area": area,
        "experience": exp,
        "degree": (it.get("jobDegree") or "").strip(),
        "industry": (it.get("brandIndustry") or "").strip(),
        "anon": bool(it.get("anonymous")) or sel.is_anon_company(it.get("brandName") or ""),
        "proxy": bool(it.get("proxyJob")),
        # ↓ 接口独有的增强字段，选岗与详情复核都能用
        "skills": [str(s).lower() for s in (it.get("skills") or [])],
        "boss": (it.get("bossName") or "").strip(),
        "boss_title": (it.get("bossTitle") or "").strip(),
        "active": (it.get("bossActiveTimeDesc") or "").strip(),
        "stage": (it.get("brandStageName") or "").strip(),
        "scale": (it.get("brandScaleName") or "").strip(),
    }


def fetch_page(session, kw, city_code, page, size, retries=3):
    """取一页，返回 (jobList, resCount, hasMore)。失败返回 (None, 0, False)。"""
    from urllib.parse import quote
    url = API.format(kw=quote(kw), city=city_code, page=page, size=size)
    for attempt in range(retries):
        raw = wb.evaluate(FETCH_JS % url, session=session) or ""
        if raw.startswith("ERR:"):
            time.sleep(1.2 + attempt)
            continue
        try:
            j = json.loads(raw)
        except Exception:
            time.sleep(1.2 + attempt)
            continue
        code = j.get("code")
        if code != 0:
            # 37 = 环境异常（风控）。这类不是"这一页坏了"，而是整个会话被限速，
            # 必须重建页面环境（换新的 __zp_stoken__）再等一会儿，硬重试只会更糟。
            if code in (37, 429):
                return None, 0, False, "RISK"
            return None, 0, False, "code={0} {1}".format(code, j.get("message"))
        data = j.get("zpData") or {}
        return (data.get("jobList") or []), int(data.get("resCount") or 0), \
            bool(data.get("hasMore")), ""
    return None, 0, False, "重试仍失败"


def refresh_session(session, kw, city_code):
    """重新打开一次搜索页，让扩展拿到新的 __zp_stoken__。"""
    from urllib.parse import quote
    try:
        wb.navigate("https://www.zhipin.com/web/geek/jobs?query=%s&city=%s" % (quote(kw), city_code),
                    session=session)
        time.sleep(random.uniform(2.0, 3.0))
    except Exception:
        pass


def collect(cities, keywords, max_pages, size, session, state_dir, per_city_stop=0):
    pool_path = os.path.join(state_dir, "cand_pool.json")
    pool = {c["jobId"]: c for c in (cc.load_json(pool_path, []) or []) if c.get("jobId")}
    base = len(pool)
    rules = sel.get_rules()
    stat = []
    risk_hit = False

    for city, code in cities:
        if risk_hit:
            break
        total_new = 0
        for kw in keywords:
            for page in range(1, max_pages + 1):
                items, res_count, has_more, err = fetch_page(session, kw, code, page, size)
                if err == "RISK":
                    # 被限速：重建页面环境（刷新 stoken）后长休息再试，同一页最多救两次
                    saved = False
                    for wait_s in (25, 60):
                        print("  [~] 风控暂停 {0}s，重建会话后重试 {1}/p{2}".format(
                            wait_s, city, page), flush=True)
                        time.sleep(wait_s)
                        refresh_session(session, kw, code)
                        items, res_count, has_more, err = fetch_page(
                            session, kw, code, page, size, retries=1)
                        if items is not None:
                            saved = True
                            break
                    if not saved:
                        print("  [!] 风控未解除，整体停止（已采集的数据已落盘）", flush=True)
                        risk_hit = True
                        break
                if items is None:
                    print("  [!] {0}/{1}/p{2} 失败：{3}".format(city, kw, page, err), flush=True)
                    break
                added = 0
                for it in items:
                    c = to_card(it, city)
                    jid = c["jobId"]
                    if not jid:
                        continue
                    if jid in pool:
                        old = pool[jid]
                        for k, v in c.items():
                            if v not in (None, "", 0, [], False) and not old.get(k):
                                old[k] = v
                        continue
                    c["rank"] = sel.city_rank(c["city"], rules)
                    c["kw"] = kw
                    c["collected_at"] = int(time.time())
                    c["src"] = "api"
                    pool[jid] = c
                    added += 1
                total_new += added
                print("  [{0}/{1}/p{2}] {3} 条，新增 {4}，本城 {5}，总 {6}（该词共 {7} 条）".format(
                    city, kw, page, len(items), added, total_new, len(pool), res_count), flush=True)
                if not has_more or len(items) < size:
                    break
                # 接口比 DOM 快太多，太快会直接吃 37；1.6-2.6s 一页约 12 条/秒，
                # 仍是 DOM 的十倍，但不会被判环境异常
                time.sleep(random.uniform(1.6, 2.6))
            if risk_hit or (per_city_stop and total_new >= per_city_stop):
                break
        stat.append((city, total_new))
        time.sleep(random.uniform(3.0, 5.0))
        # 每城结束落盘，中途断了也不白跑
        with open(pool_path, "w", encoding="utf-8") as f:
            json.dump(sorted(pool.values(), key=lambda x: x.get("collected_at") or 0), f,
                      ensure_ascii=False)
    return base, len(pool), stat


def main():
    ap = argparse.ArgumentParser(description="BOSS 候选池采集（接口通道，30 条/页）")
    ap.add_argument("--cities", default="", help='城市，逗号分隔，可带城市码 "深圳:101280600"')
    ap.add_argument("--group", default="", help="按画像 priority 取城市：core/secondary/tertiary，可逗号多选")
    ap.add_argument("--keywords", default="", help="搜索词，逗号分隔（默认取画像 search_keywords）")
    ap.add_argument("--max-pages", type=int, default=6, help="每个城市×关键词最多翻几页（默认 6，即 180 条）")
    ap.add_argument("--page-size", type=int, default=30, help="每页条数（接口上限 30）")
    ap.add_argument("--per-city-stop", type=int, default=0, help="某城新增够多少条就换下一个关键词（0=不限）")
    ap.add_argument("--max-activity-days", type=int, default=0, help="采集时就丢掉活跃度超过 N 天的（0=不过滤）")
    ap.add_argument("--state-dir", default="",
                    help="状态目录（默认 ~/.boss_zhipin_deliver）")
    ap.add_argument("--dry-run", action="store_true", help="只打印将要采集什么，不发请求")
    args = ap.parse_args()

    state_dir = args.state_dir or os.path.join(os.path.expanduser("~"), ".boss_zhipin_deliver")
    os.makedirs(state_dir, exist_ok=True)

    cities, missing = cc.resolve_cities(args.cities, state_dir, args.group)
    if not cities:
        print("[×] 没有可用城市。用 --cities 或 --group 指定。")
        return 2
    if missing:
        print("[!] 缺城市码：" + "、".join(missing))

    kws = [k.strip() for k in (args.keywords or "").split(",") if k.strip()]
    if not kws:
        kws = cc.default_keywords()[:3]
    if not kws:
        print("[×] 没有搜索词。用 --keywords 指定，或填画像 search_keywords。")
        return 2

    print("[采集] {0} 城 × {1} 词，每词最多 {2} 页（{3} 条/页）".format(
        len(cities), len(kws), args.max_pages, args.page_size))
    print("       城市：" + "、".join(c[0] for c in cities))
    print("       关键词：" + "、".join(kws))
    if args.dry_run:
        return 0

    profile = sel.load_profile()
    session = (profile.get("session_name") or wb.SESSION) + "-api"
    from urllib.parse import quote
    wb.navigate("https://www.zhipin.com/web/geek/jobs?query=%s&city=%s"
                % (quote(kws[0]), cities[0][1]),
                session=session, new_tab=True, group_title="BOSS采集")
    # 新版列表页首屏要 4-8 秒（骨架屏先出、卡片后塞），固定 sleep 2.5 会把正常页
    # 误判成「未登录」直接退出（实测过两次，一次 10 秒就退了）。改成轮询到出卡片为止；
    # 同时做 focus emulation，后台标签页会被浏览器降频，卡片迟迟不渲染。
    cards = 0
    deadline = time.time() + 18
    while time.time() < deadline:
        time.sleep(1.0)
        try:
            if wb.evaluate("document.hidden", session=session):
                wb.api("cdp", {"method": "Page.bringToFront"}, session=session)
        except Exception:
            pass
        try:
            cards = wb.evaluate(
                "document.querySelectorAll('li.job-card-wrapper,.job-card-box').length",
                session=session) or 0
        except Exception:
            cards = 0
        if cards:
            break
    if not cards:
        body = wb.evaluate("(document.body?document.body.innerText:'').slice(0,120)", session=session) or ""
        print("[×] 页面没出岗位，可能未登录或需要验证：" + body.replace("\n", " ")[:80])
        return 3

    t0 = time.time()
    try:
        base, now, stat = collect(cities, kws, args.max_pages, args.page_size,
                                  session, state_dir, args.per_city_stop)
    finally:
        try:
            wb.api("close_session", {"mode": "explicit"}, session=session)
        except Exception:
            pass

    print("")
    print("[候选池] {0} -> {1}（新增 {2}）  用时 {3:.0f}s".format(
        base, now, now - base, time.time() - t0))
    top = sorted(stat, key=lambda x: -x[1])[:10]
    print("[本城新增] " + " ".join("{0}:{1}".format(k, v) for k, v in top if v))
    print("[路径] " + os.path.join(state_dir, "cand_pool.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
