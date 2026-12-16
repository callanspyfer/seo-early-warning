"""Plain HTML output: the daily book digest and the Fieldstone style replay chart."""
import html
import pandas as pd

CSS = """body{font:16px/1.5 system-ui,sans-serif;color:#1c2430;background:#fff;max-width:980px;margin:32px auto;padding:0 20px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:28px 0 8px}p{margin:6px 0}.sub{color:#5a6675}
.card{border:1px solid #d7dde5;border-radius:8px;padding:14px 18px;margin:14px 0}
.tag{font-weight:600}.critical{color:#a81e1e}.warning{color:#8a5a00}pre{white-space:pre-wrap;font:inherit;margin:8px 0}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:7px 10px;border-bottom:1px solid #e3e8ee;vertical-align:top}
ul{margin:8px 0;padding-left:20px}svg text{font:13px system-ui,sans-serif}"""
E_ = html.escape


def page(title, body):
    return f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{E_(title)}</title><style>{CSS}</style>{body}</html>'


def digest(day, items, quiet, errors, crawl_notes):
    b = [f"<h1>Morning watch: {pd.Timestamp(day):%B %-d, %Y}</h1>",
         f'<p class="sub">{len(items)} open incidents on {len({a.id for a, *_ in items})} accounts, {len(quiet)} accounts quiet, {len(errors)} could not be read. Sorted by what is most at risk.</p>']
    for e in errors:
        b.append(f'<div class="card"><span class="tag critical">NOT CHECKED</span> {E_(e)}</div>')
    for acct, inc, ev, text, writer in items:
        sim = " (simulated)" if acct.simulated else ""
        b.append(f'<div class="card"><div><span class="tag {inc["severity"]}">{inc["severity"].upper()}</span> '
                 f'<b>{E_(acct.name)}{sim}</b>, {E_(inc["section"])}. Owner: {E_(acct.csm)}</div><pre>{E_(text)}</pre><ul>'
                 + "".join(f"<li>{E_(x)}</li>" for x in ev) + f'</ul><p class="sub">Written by: {E_(writer)}</p></div>')
    b.append('<h2>Quiet accounts</h2><p class="sub">No traffic or demo alert. Read the crawl note before treating one as all clear.</p>')
    b.append("<p>" + E_(", ".join(a.name for a in quiet)) + "</p>")
    b.append("<h2>Live crawl</h2><table>" + "".join(f"<tr><td>{E_(n)}</td><td>{E_(t)}</td></tr>" for n, t in crawl_notes) + "</table>")
    return page("Morning watch", "".join(b))


def replay_page(acct, tabs, timeline):
    g = tabs["GSC_Daily"]
    W, H, L, T = 920, 330, 46, 20
    days = sorted(g.Date.unique())
    x = lambda d: L + (pd.Timestamp(d) - days[0]).days / (days[-1] - days[0]).days * (W - L - 130)
    y = lambda v: T + (1.2 - v) / 1.2 * (H - T - 40)
    svg = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Clicks by section against baseline">']
    for v in (0, .5, 1):
        svg.append(f'<line x1="{L}" x2="{W - 130}" y1="{y(v)}" y2="{y(v)}" stroke="#e3e8ee"/><text x="{L - 8}" y="{y(v) + 4}" text-anchor="end" fill="#5a6675">{v:.0%}</text>')
    ends = []
    for sec, col in (("Blog", "#8b97a6"), ("Solutions", "#a81e1e"), ("Compare", "#1f5fa8")):
        d = g[g["Site Section"] == sec].set_index("Date").Clicks
        s = (d.rolling(7).sum() / (d.iloc[:35].sum() / 5)).dropna()
        svg.append(f'<polyline fill="none" stroke="{col}" stroke-width="2.5" points="' + " ".join(f"{x(k):.1f},{y(v):.1f}" for k, v in s.items()) + '"/>')
        ends.append((y(s.iloc[-1]), sec, col))
    ends.sort()
    for i in range(1, len(ends)):
        if ends[i][0] - ends[i - 1][0] < 16:
            ends[i] = (ends[i - 1][0] + 16, *ends[i][1:])
    for yy, sec, col in ends:
        svg.append(f'<text x="{W - 122}" y="{yy + 4}" fill="{col}" font-weight="600">{sec}</text>')
    for d in pd.date_range(days[0], days[-1], freq="14D"):
        svg.append(f'<text x="{x(d)}" y="{H - 14}" text-anchor="middle" fill="#5a6675">{d:%b %-d}</text>')
    firsts = {}
    for t in timeline:
        if t["event"] == "NEW" and t["section"] not in firsts:
            firsts[t["section"]] = t["day"]
    for sec, d in firsts.items():
        svg.append(f'<line x1="{x(d)}" x2="{x(d)}" y1="{T}" y2="{H - 34}" stroke="#1c2430" stroke-dasharray="4 4"/>'
                   f'<text x="{x(d) - 5}" y="{T + 8}" text-anchor="end" fill="#1c2430">{E_(sec)} alert {d:%b %-d}</text>')
    svg.append("</svg>")
    rows = "".join(f"<tr><td>{t['day']:%b %-d}</td><td>{E_(t['event'])}</td><td>{E_(t['section'])}</td><td>{E_(t['text'])}</td></tr>" for t in timeline)
    return page(f"Replay: {acct.name}", f"<h1>{E_(acct.name)}: what the watcher would have said, and when</h1>"
                '<p class="sub">Trailing 7-day clicks as a share of the Aug 4 to Sep 7 average. Each day only uses data available that morning.</p>'
                + "".join(svg) + f"<table><tr><th>Morning of</th><th>Event</th><th>Section</th><th>Message</th></tr>{rows}</table>")
