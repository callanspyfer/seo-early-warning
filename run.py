#!/usr/bin/env python3
"""SEO early warning for a book of accounts.

  python run.py run --as-of 2026-10-13     morning check across every account
  python run.py replay --account fieldstone  day by day, no lookahead
  python run.py scorecard                  replay the whole book and score it against the planted problems
  python run.py gate --account fieldstone --titles topics.txt   check a content plan before it ships
  python run.py crawl --urls urls.txt      live noindex, status and canonical check
  python run.py ack --key "fieldstone|Solutions"
"""
import argparse
import csv
import json
import os
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path
import pandas as pd
from watch import crawl as crawler, data, detect, explain, gate as gatemod, live, report
from watch.state import State

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"


RETRY_WAIT = 1  # seconds, doubled after each failed try
slack_down = False


def post(text):
    """True if Slack took the message. Never raises: one failed message must not stop the run."""
    global slack_down
    url = os.environ.get("SLACK_WEBHOOK_URL")
    if not url:
        return True
    tries = 1 if slack_down else 3  # once a message has failed for good, do not wait on every later one
    for n in range(tries):
        try:
            urllib.request.urlopen(urllib.request.Request(url, json.dumps({"text": text}).encode(),
                                                          {"content-type": "application/json"}), timeout=20).close()
            slack_down = False
            return True
        except Exception as e:
            print(f"Slack did not take a message ({type(e).__name__}), try {n + 1} of {tries}", file=sys.stderr)
            if n < tries - 1:
                time.sleep(RETRY_WAIT * 2 ** n)
    slack_down = True
    return False


def slack(text, unsent=None):
    """Posts to Slack when SLACK_WEBHOOK_URL is set. The message is always saved and printed as well."""
    sent = post(text)
    if not sent and unsent is not None:
        unsent.append(text)
    with open(OUT / "slack_messages.txt", "a") as f:
        f.write(("" if sent else "NOT DELIVERED TO SLACK\n") + text + "\n\n" + "-" * 60 + "\n\n")
    print(text + "\n")
    return sent


def live_crawl(acct, day, state, cfg, allowed):
    if not allowed:
        return live.not_run(f"this run is for {day:%b %-d, %Y}, not today")
    try:
        return live.morning(live.urls_for(ROOT, acct), day, state.crawl.setdefault(acct.id, {}), cfg)
    except Exception as e:
        return live.not_run(f"it failed with {type(e).__name__}: {e}")


def cmd_run(a, cfg):
    day = pd.Timestamp(a.as_of or date.today())
    path = ROOT / "state.json"
    cold = not path.exists()
    state = State(path)
    if cold:
        print("First run: reading back through past days so a drop already under way is not mistaken for normal.\n")
    (OUT / "slack_messages.txt").unlink(missing_ok=True)
    waiting, state.unsent = state.unsent, []
    say = lambda text: slack(text, state.unsent)
    # State is saved inside, after the messages. If the run dies earlier, the old file stands and the alerts go out again.
    return morning_check(a, cfg, day, state, cold, waiting, say)


def morning_check(a, cfg, day, state, cold, waiting, say):
    for text in waiting:
        say(text if text.startswith("(Delayed") else "(Delayed: Slack did not take this last time)\n" + text)
    items, quiet, errors, crawls = [], [], [], []
    allowed = a.force_crawl or day.date() == date.today()
    for acct in data.load_book(ROOT):
        seen = live_crawl(acct, day, state, cfg, allowed)
        crawls.append((acct, seen))
        partial = False
        try:
            tabs = data.load_tabs(acct.file)
            view = data.as_of(tabs, acct, day, cfg)
            newest = view["gsc"].Date.max()
            if pd.isna(newest) or (view["gsc_to"] - newest).days > 2:
                raise ValueError(f"data is stale, newest day is {newest}")
            if cold:
                past = State()
                replay(acct, tabs, cfg, end=day - pd.Timedelta(days=1), state=past)
                state.open.update(past.open)
            before = {k for k in state.open if k.startswith(acct.id + "|")}
            incs = detect.analyze(view, acct, cfg, state.frozen(acct.id), seen)
            ok_pages = detect.pages_seen_ok(view, seen)
        except Exception as e:  # one bad file must not silence the other 19, and must not look like "all clear"
            errors.append(f"{acct.name}: {e}")
            partial, ok_pages = True, seen["ok"]
            before = {k for k in state.open if k.startswith(acct.id + "|")}
            incs = detect.crawl_only(acct, day, seen, cfg)
            view = dict(changes=pd.DataFrame(columns=data.TABS["Change_Log"]), notes=pd.DataFrame(columns=data.TABS["Account_Notes"]),
                        day=day)
        if not partial:
            for kind, team, text in detect.release_checks(view, day, cfg):
                do = ("Crawl the money pages this morning." if kind == "release" else "Run the topic gate on what was published.")
                say(f":mag: {acct.name}: {kind} logged yesterday by {team}: {text}\n{do} Owner: {acct.csm}")
        if seen["new_problems"]:
            say(f":large_yellow_circle: {acct.name}: key pages with a problem this morning (owner: {acct.csm})\n"
                + "\n".join(f"- {u}: {p}" for u, p in seen["new_problems"]))
        events = {i["key"]: ev for ev, i in state.update(acct, incs, day, cfg, ok_pages, partial)}
        for i in incs:
            k = f"{acct.id}|{i['key']}"
            i["first_seen"] = since = pd.Timestamp(state.open[k]["first_seen"])
            if cold and k in before and i["key"] not in events:
                events[i["key"]] = f"OPEN SINCE {since:%b %-d}".upper()
        if not incs and not partial:
            quiet.append(acct)
        for i in incs:
            ev, text, writer = explain.write(acct, i, view)
            ev = ev + [live.note(seen), live.file_note(acct, day, cfg)]
            items.append((acct, i, ev, text, writer))
            if i["key"] in events:
                i["event"] = events[i["key"]]
    items.sort(key=lambda t: -t[1]["priority"])
    for acct, i, ev, text, _ in items:
        if "event" in i:
            who = f"{acct.csm}, team lead" if "LEAD" in i["event"] else acct.csm
            icon = ":red_circle:" if i["severity"] == "critical" else ":large_yellow_circle:"
            say(f"{icon} {i['event']}: {acct.name}, {i['section']} (owner: {who})\n{text}\n" + "\n".join(f"- {x}" for x in ev))
    for e in errors:
        say(f":warning: NOT CHECKED: {e}")
    for acct, c in crawls:
        if c["unknown"]:
            say(f":warning: PAGES NOT CHECKED: {acct.name}, {len(c['unknown'])} of {c['total']} key pages (owner: {acct.csm})\n"
                + "\n".join(f"- {u}: {why}" for u, why in c["unknown"]))
    skipped = {}
    for acct, c in crawls:
        if not c["ran"]:
            skipped.setdefault(c["why"], []).append(acct.name)
    for why, names in skipped.items():
        say(f":information_source: LIVE CRAWL NOT RUN on {len(names)} accounts ({why}): {', '.join(names)}\n"
            "A quiet account in this list is not an all clear for noindex.")
    state.save()
    notes = [(x.name, f"{live.note(c)}. {live.file_note(x, day, cfg)}") for x, c in crawls]
    (OUT / "digest.html").write_text(report.digest(day, items, quiet, errors, notes))
    print(f"{len(items)} open incidents on {len({a.id for a, *_ in items})} accounts, {len(quiet)} quiet, {len(errors)} errors. "
          f"Live crawl ran on {sum(c['ran'] for _, c in crawls)} of {len(crawls)} accounts, "
          f"{sum(len(c['unknown']) for _, c in crawls)} pages not checked. Digest: out/digest.html")
    if state.unsent:
        print(f"{len(state.unsent)} messages did not reach Slack. They are saved and go out first next time.")
    return 1 if errors or state.unsent else 0


def replay(acct, tabs, cfg, start="2026-08-28", end="2026-10-13", state=None):
    state, timeline = state or State(), []
    for day in pd.date_range(start, end):
        view = data.as_of(tabs, acct, day, cfg)
        for kind, team, text in detect.release_checks(view, day, cfg):
            timeline.append(dict(day=day, event="CHECK", section=kind, text=f"{team}: {text}", inc=None))
        for ev, i in state.update(acct, detect.analyze(view, acct, cfg, state.frozen(acct.id)), day, cfg,
                                  detect.pages_seen_ok(view, None)):
            m = i["metrics"]
            t = explain.CAUSE[i["cause"]] + "."
            if m:
                t += f" Clicks {explain.pct(m['change'])}, position {m['pos_before']:.1f} to {m['pos_now']:.1f}."
            if i["change"]:
                t += f" Before it: {i['change']['date']:%b %-d}, {i['change']['text']}."
            timeline.append(dict(day=day, event=ev, section=i["section"], text=t, inc=i))
    return timeline


def cmd_replay(a, cfg):
    acct = next(x for x in data.load_book(ROOT) if x.id == a.account)
    tabs = data.load_tabs(acct.file)
    tl = replay(acct, tabs, cfg)
    for t in tl:
        print(f"{t['day']:%b %d}  {t['event']:<27} {t['section']:<13} {t['text']}")
    (OUT / f"replay_{acct.id}.html").write_text(report.replay_page(acct, tabs, tl))
    print(f"\nChart: out/replay_{acct.id}.html")


def cmd_scorecard(a, cfg):
    key = {r["id"]: r["planted"] for r in csv.DictReader(open(ROOT / "data/simulated_key.csv"))}
    print(f"{'Account':<22}{'Truth':<48}First alert")
    false = 0
    for acct in data.load_book(ROOT):
        tl = [t for t in replay(acct, data.load_tabs(acct.file), cfg) if t["event"] == "NEW"]
        truth = key.get(acct.id, "SUPPLIED DATA")
        first = "; ".join(f"{t['day']:%b %-d} {t['section']} ({t['inc']['cause']})" for t in tl) or "none"
        if truth == "healthy":
            false += len(tl)
        print(f"{acct.name:<22}{truth:<48}{first}")
    print(f"\nFalse alerts on healthy simulated accounts: {false}")


def cmd_gate(a, cfg):
    acct = next(x for x in data.load_book(ROOT) if x.id == a.account)
    tabs = data.load_tabs(acct.file)
    titles = [t.strip() for t in open(a.titles) if t.strip()]
    r = gatemod.gate(titles, gatemod.owned_queries(tabs["GSC_Queries"], a.before))
    r.to_csv(OUT / "gate.csv", index=False)
    print(r[r.verdict != "OK"].to_string(index=False))
    print("\n" + ", ".join(f"{k}: {v}" for k, v in r.verdict.value_counts().items()))


def cmd_crawl(a, cfg):
    res = crawler.check_all([u.strip() for u in open(a.urls) if u.strip()])
    for r in res:
        print(f"{'ok' if not r['problem'] else 'PROBLEM' if r['checked'] else 'NOT CHECKED':<12}{r['url']}  {r['problem'] or r['robots']}")
    bad = [r for r in res if r["problem"]]
    if bad:
        slack(":red_circle: Live crawl found problems on money pages:\n" + "\n".join(f"- {r['url']}: {r['problem']}" for r in bad))
    return 1 if bad else 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    r = s.add_parser("run"); r.add_argument("--as-of")
    r.add_argument("--force-crawl", action="store_true", help="crawl even when --as-of is not today (demos and tests)")
    s.add_parser("replay").add_argument("--account", default="fieldstone")
    s.add_parser("scorecard")
    g = s.add_parser("gate"); g.add_argument("--account", required=True); g.add_argument("--titles", required=True); g.add_argument("--before")
    s.add_parser("crawl").add_argument("--urls", required=True)
    s.add_parser("ack").add_argument("--key", required=True)
    a = p.parse_args()
    cfg = json.loads((ROOT / "config.json").read_text())
    OUT.mkdir(exist_ok=True)
    if a.cmd == "ack":
        st = State(ROOT / "state.json"); st.ack(a.key); st.save(); print("Acknowledged", a.key); return 0
    return globals()["cmd_" + a.cmd](a, cfg) or 0


if __name__ == "__main__":
    sys.exit(main())
