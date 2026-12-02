"""Reports: a Markdown summary for pull requests / job summaries, JSON, and a
self-contained HTML dashboard (no server, no external requests)."""
from __future__ import annotations

import html
import json
from datetime import datetime, timezone

from .analyze import analyze, TestStats, STRIP

ORDER = {"broken": 0, "flaky": 1, "watch": 2, "healthy": 3}


def summary(history: dict, stats: dict[str, TestStats] | None = None) -> dict:
    stats = stats if stats is not None else analyze(history)
    runs = history.get("runs", [])
    flaky = {t for t, s in stats.items() if s.status == "flaky"}
    red = flake_only = retried = 0
    for r in runs:
        res = r.get("results", {})
        finals = [t for t, sts in res.items() if [x for x in sts if x != "skip"][-1:] == ["fail"]]
        if any(len([x for x in sts if x != "skip"]) > 1 and "fail" in sts for sts in res.values()):
            retried += 1
        if finals:
            red += 1
            if all(t in flaky for t in finals):
                flake_only += 1
    counts = {k: sum(1 for s in stats.values() if s.status == k) for k in ORDER}
    return {
        "runs": len(runs),
        "tests": len(stats),
        "counts": counts,
        "red_runs": red,
        "flake_only_red_runs": flake_only,
        "runs_with_retries": retried,
        "first": runs[0]["time"] if runs else "",
        "last": runs[-1]["time"] if runs else "",
    }


def to_json(history: dict) -> str:
    stats = analyze(history)
    rows = sorted((s.to_dict() for s in stats.values() if s.status != "healthy"),
                  key=lambda d: (ORDER[d["status"]], -d["flaky_failures"], d["test"]))
    for r in rows:
        r.pop("strip", None)
    return json.dumps({"summary": summary(history, stats), "tests": rows}, indent=1)


def _short(t: str, n=70) -> str:
    return t if len(t) <= n else "…" + t[-(n - 1):]


def markdown_check(verdicts, blocked: bool, history: dict) -> str:
    stats = analyze(history)
    lines = ["## FlakeGuard", ""]
    if not verdicts:
        lines.append("All tests passed. ✅")
    else:
        new = [v for v in verdicts if v.blocking]
        other = len(verdicts) - len(new)
        lines.append(("❌ **Blocking:** " if blocked else "✅ **Not blocking:** ") +
                     (f"{len(new)} new failure(s)" if new else "every failure is a known flaky test, "
                      "passed on retry, or was already failing before this change") +
                     (f"; {other} other failure(s) are flaky or already failing." if new and other else "."))
        lines += ["", "| Test | Verdict | Why |", "| --- | --- | --- |"]
        label = {"new-failure": "🔴 new failure", "known-flaky": "🟡 known flaky",
                 "passed-on-retry": "🟡 passed on retry", "already-broken": "⚪ already failing"}
        for v in sorted(verdicts, key=lambda v: (not v.blocking, v.test)):
            lines.append(f"| `{_short(v.test)}` | {label.get(v.verdict, v.verdict)} | {v.reason} |")
    s = summary(history, stats)
    if s["runs"]:
        lines += ["", f"History: {s['runs']} runs, {s['counts']['flaky']} flaky test(s), "
                      f"{s['counts']['broken']} currently failing. "
                      f"{s['flake_only_red_runs']} of {s['red_runs']} red builds were caused only by flaky tests."]
    return "\n".join(lines) + "\n"


def markdown_report(history: dict, top: int = 15) -> str:
    stats = analyze(history)
    s = summary(history, stats)
    lines = ["## FlakeGuard report", "",
             f"{s['runs']} CI runs, {s['tests']} tests. **{s['counts']['flaky']} flaky**, "
             f"**{s['counts']['broken']} currently failing**, {s['counts']['watch']} to watch (failed once).",
             f"{s['flake_only_red_runs']} of {s['red_runs']} red builds were caused only by flaky tests.", ""]
    rows = sorted((x for x in stats.values() if x.status in ("broken", "flaky")),
                  key=lambda x: (ORDER[x.status], -x.flaky_failures))[:top]
    if rows:
        lines += ["| Test | Status | Flaky failures | Flake rate | Passed on retry | Same-commit pass+fail |",
                  "| --- | --- | ---: | ---: | ---: | ---: |"]
        for x in rows:
            st = f"failing since `{x.broken_since[:7]}`" if x.status == "broken" else "flaky"
            lines.append(f"| `{_short(x.test)}` | {st} | {x.flaky_failures} | {x.flake_rate:.0%} | "
                         f"{x.retry_passes} | {x.mixed_commits} |")
    return "\n".join(lines) + "\n"


def html_dashboard(history: dict, title: str = "FlakeGuard", repo: str = "", note: str = "") -> str:
    stats = analyze(history)
    s = summary(history, stats)
    runs = history.get("runs", [])
    recent = runs[-STRIP:]
    meta = [[r.get("run_id", ""), (r.get("commit") or "")[:7], r.get("time", ""), r.get("runner", "")] for r in recent]
    rows = [d for d in (x.to_dict() for x in stats.values()) if d["status"] != "healthy"]
    rows.sort(key=lambda d: (ORDER[d["status"]], -d["flaky_failures"], d["test"]))
    data = json.dumps({"summary": s, "rows": rows, "meta": meta,
                       "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")})
    data = data.replace("</", "<\\/")
    return (_TEMPLATE.replace("__TITLE__", html.escape(title))
            .replace("__REPO__", html.escape(repo))
            .replace("__NOTE__", note)
            .replace("__DATA__", data))


_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#f7f6f2;--card:#fff;--ink:#1c2233;--muted:#5d6475;--line:#e4e2dc;--brand:#1f5f5b;--brand2:#e8f1ef;
--pass:#9cc9a8;--fail:#c8433a;--retry:#e3a33b;--none:#eceae4}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 Inter,system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{background:var(--card);border-bottom:1px solid var(--line)}
.wrap{max-width:1180px;margin:0 auto;padding:0 24px}
.top{display:flex;align-items:center;gap:12px;height:60px}
.logo{width:28px;height:28px;border-radius:7px;background:var(--brand);display:grid;place-items:center;color:#fff;font-weight:800}
.top b{font-size:17px}.top .repo{color:var(--muted);font-size:14px}
.top a{margin-left:auto;color:var(--brand);font-weight:600;text-decoration:none;font-size:14px}
.note{background:var(--brand2);border:1px solid #cfe2de;border-radius:10px;padding:10px 14px;margin:22px 0 0;font-size:14px}
h1{font-size:30px;line-height:1.2;margin:22px 0 4px;letter-spacing:-.01em}
.sub{color:var(--muted);margin:0 0 20px}
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:12px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.kpi .l{font-size:13px;color:var(--muted)}.kpi .v{font-size:28px;font-weight:700;margin-top:2px}
.kpi .s{font-size:12.5px;color:var(--muted)}
.panel{background:var(--card);border:1px solid var(--line);border-radius:12px;margin:18px 0;overflow:hidden}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line)}
.tab{border:1px solid var(--line);background:#fff;border-radius:999px;padding:5px 12px;font:inherit;font-size:13.5px;cursor:pointer;color:var(--ink)}
.tab[aria-pressed=true]{background:var(--brand);border-color:var(--brand);color:#fff}
.bar input{margin-left:auto;border:1px solid var(--line);border-radius:8px;padding:6px 10px;font:inherit;font-size:14px;min-width:240px}
table{width:100%;border-collapse:collapse}td.t{min-width:300px}td:last-child,th:last-child{padding-right:18px}th,td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:middle;font-size:14px}
th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);font-weight:600;background:#fbfaf7}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.t{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:13px;word-break:break-all}
.badge{display:inline-flex;align-items:center;gap:5px;font-size:12.5px;font-weight:600;padding:2px 9px;border-radius:999px;white-space:nowrap}
.b-flaky{background:#fbefd9;color:#8a5a0b}.b-broken{background:#f8dedb;color:#9b2c24}.b-watch{background:#eceae4;color:#4c5262}
.strip{display:flex;gap:1px}.strip i{width:5px;height:18px;border-radius:1.5px;background:var(--none);display:block;flex:none}
.strip i.P{background:var(--pass)}.strip i.F{background:var(--fail)}.strip i.R{background:var(--retry)}
.legend{display:flex;gap:14px;font-size:12.5px;color:var(--muted);padding:10px 16px}
.legend span{display:inline-flex;align-items:center;gap:5px}.legend i{width:9px;height:14px;border-radius:2px;display:inline-block}
.empty{padding:28px;text-align:center;color:var(--muted)}
#tip{position:fixed;pointer-events:none;background:#1c2233;color:#fff;font-size:12.5px;padding:6px 9px;border-radius:6px;display:none;z-index:9;white-space:nowrap}
footer{color:var(--muted);font-size:13px;padding:10px 0 40px}
@media(max-width:900px){.top .repo{display:none}td.t{min-width:0}.kpis{grid-template-columns:repeat(2,1fr)}.hide-sm{display:none}.bar input{min-width:0;width:100%;margin-left:0}}
</style></head><body>
<header><div class="wrap top"><div class="logo">F</div><b>FlakeGuard</b><span class="repo">__REPO__</span>
<a href="https://github.com/Harigovindbn/flakeguard">GitHub →</a></div></header>
<main class="wrap">
__NOTE__
<h1 id="headline"></h1><p class="sub" id="sub"></p>
<div class="kpis" id="kpis"></div>
<div class="panel">
 <div class="bar" role="toolbar" aria-label="Filter tests">
  <button class="tab" data-f="problem" aria-pressed="true">Flaky + failing</button>
  <button class="tab" data-f="flaky" aria-pressed="false">Flaky</button>
  <button class="tab" data-f="broken" aria-pressed="false">Currently failing</button>
  <button class="tab" data-f="watch" aria-pressed="false">Watch (failed once)</button>
  <input id="q" type="search" placeholder="Filter by test name" aria-label="Filter by test name">
 </div>
 <table><thead><tr><th>Test</th><th>Status</th><th class="num">Flaky failures</th><th class="num">Flake rate</th>
 <th class="num hide-sm">Retry passes</th><th class="num hide-sm">Same-commit pass+fail</th><th class="hide-sm">Last 60 runs, oldest → newest</th></tr></thead>
 <tbody id="rows"></tbody></table>
 <div class="legend"><span><i style="background:var(--pass)"></i>passed</span><span><i style="background:var(--fail)"></i>failed</span>
 <span><i style="background:var(--retry)"></i>failed, then passed on retry</span><span><i style="background:var(--none)"></i>not run</span></div>
</div>
<footer id="foot"></footer>
</main><div id="tip" role="tooltip"></div>
<script id="data" type="application/json">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('data').textContent),S=D.summary;
const pct=x=>(x*100).toFixed(x<0.1&&x>0?1:0)+'%';
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
document.getElementById('headline').textContent=S.red_runs?`${S.flake_only_red_runs} of ${S.red_runs} red builds were caused only by flaky tests`:'No red builds in this history';
document.getElementById('sub').textContent=`${S.runs} CI runs · ${S.tests} tests · ${S.first.slice(0,10)} to ${S.last.slice(0,10)}`;
const k=[['Flaky tests',S.counts.flaky,'pass and fail on the same code'],['Currently failing',S.counts.broken,'fail on every recent run'],
['Red builds from flakes',S.red_runs?pct(S.flake_only_red_runs/S.red_runs):'0%',`${S.flake_only_red_runs} of ${S.red_runs} failed builds`],
['Runs that needed retries',S.runs_with_retries,`of ${S.runs} runs`],['To watch',S.counts.watch,'failed once, not yet flaky']];
document.getElementById('kpis').innerHTML=k.map(([l,v,s])=>`<div class="kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="s">${s}</div></div>`).join('');
let F='problem',Q='';
const lab={flaky:'Flaky',broken:'Failing',watch:'Watch'};
function render(){const rows=D.rows.filter(r=>(F==='problem'?r.status!=='watch':r.status===F)&&r.test.toLowerCase().includes(Q));
const tb=document.getElementById('rows');
if(!rows.length){tb.innerHTML='<tr><td colspan="7" class="empty">No tests in this view.</td></tr>';return}
tb.innerHTML=rows.map(r=>{const st=r.status==='broken'?`<span class="badge b-broken">✕ Failing since ${esc(r.broken_since.slice(0,7))}</span>`:`<span class="badge b-${r.status}">${r.status==='flaky'?'⚠':'•'} ${lab[r.status]}</span>`;
return `<tr><td class="t">${esc(r.test)}</td><td>${st}</td><td class="num">${r.status==='broken'?'–':r.flaky_failures}</td><td class="num">${r.status==='broken'?'–':pct(r.flake_rate)}</td><td class="num hide-sm">${r.retry_passes}</td><td class="num hide-sm">${r.mixed_commits}</td><td class="hide-sm"><div class="strip">${r.strip.map((c,i)=>`<i class="${c}" data-i="${i}" data-c="${c}"></i>`).join('')}</div></td></tr>`}).join('')}
document.querySelectorAll('.tab').forEach(b=>b.onclick=()=>{F=b.dataset.f;document.querySelectorAll('.tab').forEach(x=>x.setAttribute('aria-pressed',x===b));render()});
document.getElementById('q').oninput=e=>{Q=e.target.value.toLowerCase();render()};
const tip=document.getElementById('tip'),word={P:'passed',F:'failed',R:'failed, then passed on retry','':'not run'};
document.getElementById('rows').addEventListener('mousemove',e=>{const t=e.target;if(t.tagName!=='I'){tip.style.display='none';return}
const m=D.meta[+t.dataset.i]||[];tip.textContent=`Run ${m[0]} · commit ${m[1]} · ${String(m[2]).slice(0,16).replace('T',' ')}${m[3]?' · runner '+m[3]:''} · ${word[t.dataset.c]}`;
tip.style.display='block';tip.style.left=Math.min(e.clientX+12,innerWidth-tip.offsetWidth-8)+'px';tip.style.top=(e.clientY+14)+'px'});
document.getElementById('rows').addEventListener('mouseleave',()=>tip.style.display='none');
document.getElementById('foot').textContent=`Generated by FlakeGuard on ${D.generated}.`;
render();
</script></body></html>
"""
