# -*- coding: utf-8 -*-
"""通用日报生成器：读本地台账，出一份单账号当日报告 HTML。

用法：
  python make_daily_report.py --label 账号2 --state-dir ~/.boss_zhipin_deliver/acc2 \
      --unread "72 条未读|3 条精读|0 需处理|2 值得跟进" \
      --collect "18069 → 18466（+397）" --notes notes.json

所有数据都从磁盘读，不联网、不改台账。
"""
import json, os, re, argparse, collections, statistics, datetime, html, base64


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def esc(s):
    return html.escape(str(s or ""))


def salary_hi(sal):
    m = re.findall(r"(\d+)-(\d+)K", sal or "")
    return int(m[0][1]) if m else 0


CSS = """
:root{--bg:#f7f8fa;--card:#fff;--ink:#1a1d21;--muted:#6b7280;--line:#e6e8ec;
--accent:#2563eb;--ok:#16a34a;--warn:#d97706;--bad:#dc2626}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.65 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:980px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:26px;margin:0 0 6px;letter-spacing:-.3px}
.sub{color:var(--muted);font-size:13px;margin-bottom:26px}
h2{font-size:17px;margin:34px 0 12px;padding-left:11px;border-left:3px solid var(--accent)}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.kpi-l{font-size:12px;color:var(--muted)}
.kpi-v{font-size:28px;font-weight:700;letter-spacing:-.5px;margin-top:2px}
.kpi-u{font-size:13px;font-weight:500;color:var(--muted);margin-left:3px}
.kpi-s{font-size:11.5px;color:var(--muted);margin-top:2px}
.box{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th{text-align:left;color:var(--muted);font-weight:500;font-size:12px;
border-bottom:1px solid var(--line);padding:7px 8px}
td{padding:8px;border-bottom:1px solid #f2f3f5;vertical-align:top}
tr:last-child td{border-bottom:none}
.t{max-width:340px}.muted{color:var(--muted)}
.bar-row{display:flex;align-items:center;gap:10px;margin:7px 0}
.bar-c{width:52px;font-size:13px;color:#374151;flex:none}
.bar-w{flex:1;background:#eef1f6;border-radius:5px;height:9px;overflow:hidden}
.bar{height:100%;background:linear-gradient(90deg,#3b82f6,#60a5fa);border-radius:5px}
.bar-n{width:34px;text-align:right;font-size:12.5px;color:var(--muted)}
.tag{display:inline-block;font-size:11.5px;padding:2px 8px;border-radius:20px;white-space:nowrap}
.t-skip{background:#f1f3f7;color:#4b5563}.t-fail{background:#fdecea;color:var(--bad)}
.t-hot{background:#fff1e6;color:#c2410c}.t-med{background:#eef4ff;color:#1d4ed8}
.ok{color:var(--ok);font-weight:600}
.bd{border:1px solid var(--line);border-left:3px solid var(--warn);border-radius:8px;
padding:11px 14px;margin:10px 0;background:#fffdf8}
.bd-h{font-size:13.5px}.bd-t{color:var(--muted);font-size:12px;margin-left:6px}
.bd-m{color:#374151;font-size:13px;margin:5px 0}
.bd-j{font-size:12.5px;color:#8a5a00}
.notes{font-size:13.5px;color:#374151}.notes li{margin:7px 0}
.hl{background:#fffbe8;border:1px solid #f2e6bf;border-radius:10px;padding:14px 16px;font-size:13.5px}
.foot{margin-top:40px;font-size:12px;color:var(--muted);border-top:1px solid var(--line);padding-top:14px}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="账号")
    ap.add_argument("--state-dir", default=os.path.expanduser("~/.boss_zhipin_deliver"))
    ap.add_argument("--out", default="")
    ap.add_argument("--notes", default="", help="JSON 文件：写人工结论/边界项/建议")
    a = ap.parse_args()

    base = os.path.expanduser(a.state_dir)
    t0 = datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    led = load_jsonl(os.path.join(base, "deliver_ledger.jsonl"))
    today = [r for r in led if (r.get("ts") or 0) >= t0]
    succ = {}
    for r in today:
        if r.get("status") == "success" and r.get("jobId"):
            succ.setdefault(r["jobId"], r)
    rows = []
    for r in succ.values():
        p = (r.get("head") or "").split("|")
        if len(p) < 4:
            continue
        rows.append({"city": p[0], "title": p[1], "co": p[2], "sal": p[3],
                     "hi": salary_hi(p[3]), "tier": r.get("tier")})

    city = collections.Counter(x["city"] for x in rows)
    sals = [x["hi"] for x in rows if x["hi"]]
    med = statistics.median(sals) if sals else 0
    local = sum(city[c] for c in ["武汉", "鄂州", "黄冈", "黄石", "孝感", "十堰", "宜昌", "襄阳"])
    cy = sum(city[c] for c in ["成都", "重庆"])
    tier1 = sum(1 for x in rows if x.get("tier") == 1)
    school = [x for x in rows if re.search(r"校招|秋招|2027|27届|应届|实习|春招", x["title"])]

    res = [r for r in load_jsonl(os.path.join(base, "resume_ledger.jsonl")) if (r.get("ts") or 0) >= t0]
    res_ok = [r for r in res if r.get("status") == "success"]
    res_skip = [r for r in res if r.get("status") == "skip"]

    notes = {}
    if a.notes and os.path.exists(a.notes):
        notes = json.load(open(a.notes, encoding="utf-8"))

    skip = [r for r in today if r.get("status") == "skip"]
    fail = [r for r in today if r.get("status") == "failed"]
    st = collections.Counter(r.get("status") for r in today)

    def card(label, value, unit, sub=""):
        return f'''<div class="kpi"><div class="kpi-l">{esc(label)}</div>
        <div class="kpi-v">{esc(value)}<span class="kpi-u">{esc(unit)}</span></div>
        <div class="kpi-s">{esc(sub)}</div></div>'''

    maxc = max(city.values()) if city else 1
    city_bars = "".join(
        f'''<div class="bar-row"><div class="bar-c">{esc(c)}</div>
        <div class="bar-w"><div class="bar" style="width:{v / maxc * 100:.0f}%"></div></div>
        <div class="bar-n">{v}</div></div>''' for c, v in city.most_common(16))

    top_rows = "".join(
        f'''<tr><td><b>{esc(x['sal'])}</b></td><td>{esc(x['city'])}</td>
        <td class="t">{esc(x['title'])}</td><td>{esc(x['co'])}</td></tr>'''
        for x in sorted(rows, key=lambda y: -y["hi"])[:12])

    school_rows = "".join(
        f'''<tr><td>{esc(x['city'])}</td><td class="t">{esc(x['title'])}</td>
        <td>{esc(x['co'])}</td><td><b>{esc(x['sal'])}</b></td></tr>''' for x in school)

    res_rows = "".join(
        f'''<tr><td>{esc(r.get('nm'))}</td><td>{esc(r.get('co'))}</td>
        <td class="ok">已发出</td><td class="t">{esc((r.get('reply') or '')[:38])}</td></tr>'''
        for r in res_ok) + "".join(
        f'''<tr><td>{esc(r.get('nm'))}</td><td>{esc(r.get('co'))}</td>
        <td class="muted">已有简历</td><td class="t">{esc((r.get('reply') or '')[:38])}</td></tr>'''
        for r in res_skip)

    detail_rows = "".join(
        f'''<tr><td class="tag t-skip">已沟通过</td><td class="t">{esc((r.get('head') or '').replace('|',' · '))}</td></tr>'''
        for r in skip) + "".join(
        f'''<tr><td class="tag t-fail">失效/打不开</td><td class="t">{esc((r.get('head') or '').replace('|',' · '))}</td></tr>'''
        for r in fail)

    unread = notes.get("unread") or {}
    unread_rows = "".join(
        f'''<tr><td class="tag t-{esc(i.get('grade','med')).lower()}">{esc(i.get('grade'))}</td>
        <td>{esc(i.get('nm'))}</td><td>{esc(i.get('co'))}</td>
        <td class="t">{esc((i.get('msg') or '')[:70])}</td>
        <td class="t">{esc(i.get('todo') or '')}</td></tr>''' for i in unread.get("items") or [])

    border_rows = "".join(
        f'''<div class="bd"><div class="bd-h"><b>{esc(b.get('nm'))}</b> · {esc(b.get('co'))}
        <span class="bd-t">{esc(b.get('t'))}</span></div>
        <div class="bd-m">「{esc(b.get('msg'))}」</div><div class="bd-j">{esc(b.get('judge'))}</div></div>'''
        for b in notes.get("border") or [])

    steps = "".join(f"<li>{n}</li>" for n in notes.get("steps") or [])
    nexts = "".join(f"<li>{n}</li>" for n in notes.get("next") or [])

    H = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{esc(a.label)} 日报 · {datetime.date.today()}</title><style>{CSS}</style></head>
<body><div class="wrap">
<h1>{esc(a.label)} 今日任务完成报告</h1>
<div class="sub">{datetime.date.today()}（{['周一','周二','周三','周四','周五','周六','周日'][datetime.date.today().weekday()]}）·
{esc(notes.get('flow') or '未读巡检 → 补采 → 投递 → 补发简历')} · 数据全部取自本地台账</div>

<div class="kpis">
{card("今日发出", len(rows), "单", notes.get("quota_note") or "")}
{card("一类·最匹配", tier1, "单", f"占 {tier1 / len(rows) * 100:.0f}%" if rows else "")}
{card("本地岗", local, "单", f"占 {local / len(rows) * 100:.0f}%" if rows else "")}
{card("川渝", cy, "单", f"占 {cy / len(rows) * 100:.0f}%" if rows else "")}
{card("薪资上限中位", f"{med:.1f}", "K", f"{len(sals)} 条有明确薪资")}
{card("补发简历", len(res_ok), "份", f"另有 {len(res_skip)} 个会话已有简历")}
</div>

<h2>今天做了什么</h2>
<div class="box notes"><ul>{steps}</ul></div>

<h2>城市分布</h2>
<div class="box">{city_bars}</div>

<h2>薪资最高的 12 个岗位</h2>
<div class="box"><table><tr><th>薪资</th><th>城市</th><th>岗位</th><th>公司</th></tr>{top_rows}</table></div>

<h2>校招 / 应届 / 实习岗（{len(school)} 个）</h2>
<div class="box"><table><tr><th>城市</th><th>岗位</th><th>公司</th><th>薪资</th></tr>{school_rows}</table></div>

<h2>未读巡检：{esc(unread.get('summary') or '')}</h2>
<div class="box"><table><tr><th>等级</th><th>联系人</th><th>公司</th><th>最后一条</th><th>建议</th></tr>{unread_rows}</table></div>

<h2>规则剔掉、但值得你亲眼看一眼</h2>
<div class="box">{border_rows or '<div class="muted">无</div>'}</div>

<h2>没投出去的单子（{len(skip) + len(fail)} 条，不占额度）</h2>
<div class="box"><table><tr><th>结果</th><th>岗位</th></tr>{detail_rows}</table></div>

<h2>补发简历明细（{len(res_ok)} 发 / {len(res_skip)} 跳过）</h2>
<div class="box"><table><tr><th>联系人</th><th>公司</th><th>结果</th><th>对方最后一句</th></tr>{res_rows}</table></div>

<h2>核验与下一步</h2>
<div class="hl">{notes.get('verify') or ''}<ul>{nexts}</ul></div>

<div class="foot">{esc(a.label)} · 台账累计 {len(led)} 条 ·
由 boss-zhipin-deliver-local 生成</div>
</div></body></html>"""

    out = a.out or os.path.join(base, f"日报-{a.label}-{datetime.datetime.now():%m%d}.html")
    open(out, "w", encoding="utf-8").write(H)
    print("写出", out, os.path.getsize(out) // 1024, "KB")


if __name__ == "__main__":
    main()
