# -*- coding: utf-8 -*-
"""把今日投递 + 今日补发简历汇总成一页 HTML。

    python scripts/daily_report.py                                  # 账号1（默认状态目录）
    python scripts/daily_report.py --state-dir ~/.boss_zhipin_deliver/acc2 --account 账号2
"""
import argparse, json, os, re, datetime, collections, html

SD = os.path.expanduser("~/.boss_zhipin_deliver")


def read_jsonl(p):
    out = []
    if not os.path.exists(p):
        return out
    for line in open(p, encoding="utf-8"):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out


def today_only(rows):
    today = datetime.date.today()
    out = []
    for r in rows:
        ts = r.get("ts") or 0
        if ts and datetime.datetime.fromtimestamp(ts).date() == today:
            out.append(r)
    return out


def dedup(rows):
    latest = {}
    for r in rows:
        k = r.get("jobId") or (r.get("nm"), r.get("co"))
        ts = r.get("ts") or 0
        if k not in latest or ts >= (latest[k].get("ts") or 0):
            latest[k] = r
    return list(latest.values())


def main():
    ap = argparse.ArgumentParser(description="今日投递 + 补发简历汇总页")
    ap.add_argument("--state-dir", default=SD, help="状态目录（多账号时指向 acc2）")
    ap.add_argument("--account", default="账号1", help="账号标签，只影响标题和文件名")
    args = ap.parse_args()
    sd = os.path.expanduser(args.state_dir)
    acc = args.account

    d = dedup(today_only(read_jsonl(os.path.join(sd, "deliver_ledger.jsonl"))))
    ok = [r for r in d if r.get("status") == "success"]
    res = dedup(today_only(read_jsonl(os.path.join(sd, "resume_ledger.jsonl"))))
    sent = [r for r in res if r.get("status") == "success"]
    skip = [r for r in res if r.get("status") == "skip"]

    city = collections.Counter((r.get("head") or "").split("|")[0] for r in ok)
    sal = []
    for r in ok:
        m = re.findall(r"(\d+)-(\d+)K", r.get("head") or "")
        if m:
            sal.append((int(m[0][0]) + int(m[0][1])) / 2)
    sal.sort()
    med = sal[len(sal) // 2] if sal else 0

    def rows_html(items, cols):
        out = []
        for r in items:
            h = (r.get("head") or "").split("|")
            h += [""] * (4 - len(h))
            cells = "".join("<td>%s</td>" % html.escape(str(x)) for x in cols(r, h))
            out.append("<tr>%s</tr>" % cells)
        return "\n".join(out)

    deliver_rows = rows_html(
        ok,
        lambda r, h: [h[0], h[1][:44], h[2][:22], h[3][:12], (r.get("detail") or "")[:22]],
    )
    resume_rows = rows_html(
        sent,
        lambda r, h: [r.get("nm", ""), r.get("co", ""), (r.get("detail") or "")[:40],
                      (r.get("reply") or "")[:40]],
    )

    day = datetime.date.today().strftime("%Y-%m-%d")
    html_doc = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>BOSS 日报 %s</title>
<style>
body{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;background:#f6f7f9;color:#1d2129;margin:0;padding:28px}
.wrap{max-width:1080px;margin:0 auto}
h1{font-size:20px;margin:0 0 4px}
.sub{color:#86909c;font-size:13px;margin-bottom:20px}
.cards{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:22px}
.card{background:#fff;border:1px solid #e5e6eb;border-radius:10px;padding:14px 18px;min-width:150px;flex:1}
.card b{display:block;font-size:26px;line-height:1.2;color:#1d2129}
.card span{font-size:12px;color:#86909c}
.card.hi b{color:#c9262c}
h2{font-size:15px;margin:26px 0 10px;padding-left:8px;border-left:3px solid #165dff}
table{width:100%%;border-collapse:collapse;background:#fff;border:1px solid #e5e6eb;border-radius:10px;overflow:hidden;font-size:13px}
th{background:#f2f3f5;text-align:left;padding:9px 10px;font-weight:600;color:#4e5969;white-space:nowrap}
td{padding:8px 10px;border-top:1px solid #f2f3f5;vertical-align:top}
tr:hover td{background:#fafbfc}
.tag{display:inline-block;padding:1px 7px;border-radius:4px;background:#e8f3ff;color:#165dff;font-size:12px;margin:0 4px 4px 0}
</style></head><body><div class="wrap">
<h1>今日执行日报</h1>
<div class="sub">%s · %s</div>
<div class="cards">
  <div class="card hi"><b>%d</b><span>今日投出（去重确认）</span></div>
  <div class="card"><b>%sK</b><span>薪资中位</span></div>
  <div class="card"><b>%d</b><span>补发简历</span></div>
  <div class="card"><b>%d</b><span>简历跳过</span></div>
</div>
<h2>城市分布</h2>
<div>%s</div>
<h2>投递明细（%d 单）</h2>
<table><thead><tr><th>城市</th><th>岗位</th><th>公司</th><th>薪资</th><th>状态</th></tr></thead>
<tbody>%s</tbody></table>
<h2>补发简历（%d 人）</h2>
<table><thead><tr><th>姓名</th><th>公司</th><th>发出的简历</th><th>对方回复</th></tr></thead>
<tbody>%s</tbody></table>
</div></body></html>""" % (
        day, day, acc, len(ok), med, len(sent), len(skip),
        "".join('<span class="tag">%s %d</span>' % (c, n) for c, n in city.most_common(18)),
        len(ok), deliver_rows, len(sent), resume_rows,
    )

    out = os.path.join(sd, "今日汇总-%s-%s.html" % (acc, datetime.datetime.now().strftime("%m%d-%H%M")))
    with open(out, "w", encoding="utf-8") as f:
        f.write(html_doc)
    print("投出 %d｜薪资中位 %sK｜简历发出 %d / 跳过 %d" % (len(ok), med, len(sent), len(skip)))
    print(out)
    return out


if __name__ == "__main__":
    main()
