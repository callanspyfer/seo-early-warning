"""Full morning runs against a local web server and a local stand-in for Slack. Nothing leaves this machine."""
import argparse
import contextlib
import csv
import dataclasses
import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from watch import data, detect, explain
from watch.state import State
import run

CFG = json.loads((ROOT / "config.json").read_text())
BOOK = {a.id: a for a in data.load_book(ROOT)}
T = pd.Timestamp
GOOD = "index, follow"


def serve(handler):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_port}"


class Morning(unittest.TestCase):
    """sim_03 is a healthy account, sim_01 is healthy and never gets a URL list."""

    def setUp(self):
        self.pages = pages = {"/": GOOD, "/pricing": GOOD, "/solutions/a": GOOD, "/solutions/b": GOOD, "/compare/x": GOOD}
        self.got, self.reject = [], set()
        test = self

        class Site(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                v = pages.get(self.path, 404)
                self.send_response(v if isinstance(v, int) else 200)
                self.end_headers()
                self.wfile.write(f'<title>x</title><meta name="robots" content="{v}">'.encode())
            def log_message(self, *a): pass

        class Slack(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                text = json.loads(self.rfile.read(int(self.headers["content-length"])))["text"]
                bad = any(w in text for w in test.reject)
                if not bad:
                    test.got.append(text)
                self.send_response(500 if bad else 200)
                self.end_headers()
            def log_message(self, *a): pass

        self.site, self.base = serve(Site)
        self.slack, hook = serve(Slack)
        self.root = Path(tempfile.mkdtemp())
        (self.root / "data/accounts").mkdir(parents=True)
        (self.root / "data/urls").mkdir()
        rows = [r for r in csv.DictReader(open(ROOT / "accounts.csv")) if r["id"] in ("sim_01", "sim_03")]
        with open(self.root / "accounts.csv", "w", newline="") as f:
            w = csv.DictWriter(f, rows[0]); w.writeheader(); w.writerows(rows)
        for r in rows:
            shutil.copy(ROOT / "data/accounts" / r["file"], self.root / "data/accounts")
        self.urls = self.root / "data/urls/sim_03.txt"
        self.urls.write_text("# key pages\n" + "\n".join(self.base + p for p in pages))
        (self.root / "out").mkdir()
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        for p in (mock.patch.object(run, "ROOT", self.root), mock.patch.object(run, "OUT", self.root / "out"),
                  mock.patch.object(run, "RETRY_WAIT", 0), mock.patch.object(run, "slack_down", False),
                  mock.patch.dict(os.environ, {**env, "SLACK_WEBHOOK_URL": hook, "no_proxy": "127.0.0.1"}, clear=True)):
            p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        for s in (self.site, self.slack):
            s.shutdown(); s.server_close()
        shutil.rmtree(self.root)

    def go(self, day, force=True):
        self.got.clear()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.code = run.cmd_run(argparse.Namespace(as_of=day, force_crawl=force), CFG)
        return list(self.got)

    def alerts(self, msgs):
        return [m for m in msgs if m.startswith((":red_circle:", ":large_yellow_circle:"))]

    def digest(self):
        return (self.root / "out/digest.html").read_text()

    # --- the live crawl ---
    def test_page_that_flips_overnight_alerts_that_morning_and_only_once(self):
        self.assertEqual(self.alerts(self.go("2026-10-08")), [])
        self.pages["/solutions/a"] = "noindex, follow"
        a = self.alerts(self.go("2026-10-09"))
        self.assertEqual(len(a), 1)
        for text in ("NEW: Cobalt Freight, Solutions", "(proven)", "/solutions/a", "Crawl on Oct 9", "since the Oct 8 check"):
            self.assertIn(text, a[0])
        self.assertNotIn("Flat in the same period", a[0])  # nothing has dropped yet, so there is nothing to compare
        self.assertEqual(self.alerts(self.go("2026-10-10")), [])

    def test_second_page_and_a_tag_that_comes_back_both_alert(self):
        self.go("2026-10-06")
        self.pages["/solutions/a"] = "noindex"
        self.assertEqual(len(self.alerts(self.go("2026-10-07"))), 1)
        self.pages["/solutions/b"] = "noindex"
        self.assertIn("MORE PAGES NOINDEX", self.alerts(self.go("2026-10-08"))[0])
        self.pages["/solutions/a"] = GOOD
        self.assertNotIn("MORE PAGES", "".join(self.go("2026-10-09")))
        self.pages["/solutions/a"] = "noindex"
        self.assertIn("MORE PAGES NOINDEX", "".join(self.alerts(self.go("2026-10-10"))))

    def test_page_that_cannot_be_fetched_is_not_checked_and_not_ok(self):
        self.pages["/pricing"] = 503
        self.pages["/compare/x"] = 403
        with open(self.urls, "a") as f:
            f.write("\nhttp://127.0.0.1:1/down")
        m = "\n".join(self.go("2026-10-09"))
        self.assertIn("PAGES NOT CHECKED: Cobalt Freight, 3 of 6", m)
        self.assertIn("6 key pages, 3 ok, 0 with a problem, 3 not checked", self.digest())
        self.assertNotIn("/pricing: status 503", m.replace("could not fetch: status 503", ""))

    def test_failed_fetch_does_not_heal_a_known_noindex(self):
        self.go("2026-10-06")
        self.pages["/solutions/a"] = "noindex"
        self.go("2026-10-07")
        self.pages["/solutions/a"] = 503
        for d in range(8, 14):
            self.go(f"2026-10-{d:02d}")
        state = json.loads((self.root / "state.json").read_text())
        self.assertEqual(state["open"]["sim_03|Solutions"]["clear"], 0)
        self.assertIn("when last crawled on Oct 7 (strong)", self.digest())

    def test_missing_page_is_reported(self):
        self.go("2026-10-08")
        self.pages["/pricing"] = 404
        self.assertIn("/pricing: status 404", "".join(self.alerts(self.go("2026-10-09"))))

    def test_no_urls_says_live_crawl_not_run(self):
        m = "\n".join(self.go("2026-10-09"))
        self.assertIn("LIVE CRAWL NOT RUN on 1 accounts (no live URLs listed): Alder Payroll", m)
        self.assertIn("<td>Alder Payroll</td><td>Live crawl not run: no live URLs listed", self.digest())

    def test_past_date_does_not_pretend_to_crawl(self):
        self.pages["/pricing"] = "noindex"
        m = "\n".join(self.go("2026-10-09", force=False))
        self.assertIn("LIVE CRAWL NOT RUN on 2 accounts", m)

    def test_noindex_still_alerts_when_the_traffic_export_is_stale(self):
        self.go("2026-10-13")
        self.pages["/pricing"] = "noindex"
        m = self.go("2026-11-20")
        self.assertIn("NEW: Cobalt Freight, Pricing", "".join(self.alerts(m)))
        self.assertIn("NOT CHECKED: Cobalt Freight: data is stale", "".join(m))

    # --- one failed Slack message ---
    def test_one_failed_message_stops_nothing_and_is_sent_next_time(self):
        self.go("2026-10-08")
        self.pages["/solutions/a"] = self.pages["/pricing"] = "noindex"
        self.reject.add("Cobalt Freight, Solutions")
        m = self.go("2026-10-09")
        self.assertIn("Cobalt Freight, Pricing", "".join(m))
        self.assertIn("LIVE CRAWL NOT RUN", m[-1])
        self.assertEqual(self.code, 1)
        self.assertIn("NOT DELIVERED TO SLACK", (self.root / "out/slack_messages.txt").read_text())
        state = json.loads((self.root / "state.json").read_text())
        self.assertEqual(len(state["unsent"]), 1)
        self.assertIn("sim_03|Solutions", state["open"])
        self.reject.clear()
        self.assertIn("Cobalt Freight, Solutions", self.go("2026-10-10")[0])
        self.assertEqual(self.code, 0)
        self.assertNotIn("Delayed", "".join(self.go("2026-10-11")))

    def test_crash_before_sending_does_not_mark_alerts_as_sent(self):
        self.go("2026-10-08")
        before = (self.root / "state.json").read_text()
        self.pages["/pricing"] = "noindex"
        with mock.patch.object(explain, "write", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.go("2026-10-09")
        self.assertEqual((self.root / "state.json").read_text(), before)
        self.assertIn("Cobalt Freight, Pricing", "".join(self.alerts(self.go("2026-10-09"))))


class CrawlFileAge(unittest.TestCase):
    def look(self, age):
        day = T("2026-10-12")
        acct = dataclasses.replace(BOOK["sim_03"], crawl_date=day - pd.Timedelta(days=age))
        tabs = data.load_tabs(acct.file)
        c = tabs["Crawl_Export"]
        c.loc[c.URL.str.contains("/solutions"), "Meta Robots"] = "noindex"
        view = data.as_of(tabs, acct, day, CFG)
        return acct, view, detect.analyze(view, acct, CFG, {})

    def test_only_a_same_day_file_is_proven(self):
        self.assertEqual(self.look(0)[2][0]["confidence"], "proven")
        acct, view, incs = self.look(7)
        self.assertEqual(incs[0]["confidence"], "strong")
        text = explain.template(acct, incs[0])
        self.assertIn("last crawled on Oct 5", text)
        self.assertNotIn("proven", text)

    def test_file_older_than_seven_days_is_ignored(self):
        self.assertEqual(self.look(8)[2], [])


class OwnAlert(unittest.TestCase):
    def tabs(self, i, change=None, secs=None):
        tabs = data.load_tabs(BOOK[i].file)
        if change:
            g = tabs["GSC_Daily"]
            hit = g["Site Section"].isin(secs) if secs else pd.Series(True, g.index)
            g["Clicks"] = [round(c * change(d)) if h else c for c, d, h in zip(g.Clicks, g.Date, hit)]
        return tabs

    def new(self, i, tabs, acct=None):
        return [(str(t["day"].date()), t["inc"]["key"], t["inc"]["cause"]) for t in run.replay(acct or BOOK[i], tabs, CFG)
                if t["event"] == "NEW"]

    def test_broken_form_alerts_even_with_a_blog_warning_open(self):
        got = self.new("sim_05", self.tabs("sim_05", lambda d: .75 if d >= T("2026-09-15") else 1, ["Blog"]))
        self.assertEqual([k for _, k, _ in got], ["Blog", "LEADS"])
        self.assertLessEqual(got[1][0], "2026-09-30")  # the form broke on Sep 24
        self.assertEqual(got[1][2], "leads beyond traffic")

    def test_demo_drop_that_traffic_explains_is_not_called_a_broken_form(self):
        got = [k for _, k, _ in self.new("fieldstone", self.tabs("fieldstone"))]
        self.assertEqual(got, ["Solutions", "Compare"])

    def test_sitewide_noindex_has_its_own_alert_beside_the_sitewide_one(self):
        acct = dataclasses.replace(BOOK["sim_03"], crawl_date=T("2026-09-20"))
        tabs = self.tabs("sim_03", lambda d: .4 if d >= T("2026-09-15") else 1)
        tabs["Crawl_Export"]["Meta Robots"] = "noindex"
        view = data.as_of(tabs, acct, "2026-09-20", CFG)
        incs = {i["key"]: i for i in detect.analyze(view, acct, CFG, {})}
        self.assertEqual(set(incs), {"NOINDEX", "SITEWIDE"})
        self.assertGreater(incs["NOINDEX"]["priority"], incs["SITEWIDE"]["priority"])
        self.assertIn("noindex tag removed", explain.template(acct, incs["NOINDEX"]))
        self.assertIn("Fix the noindex tags first", explain.template(acct, incs["SITEWIDE"]))

    def test_sitewide_noindex_is_caught_before_traffic_moves(self):
        acct = dataclasses.replace(BOOK["sim_03"], crawl_date=T("2026-09-20"))
        tabs = self.tabs("sim_03")
        tabs["Crawl_Export"]["Meta Robots"] = "noindex"
        incs = detect.analyze(data.as_of(tabs, acct, "2026-09-20", CFG), acct, CFG, {})
        self.assertEqual([i["key"] for i in incs], ["NOINDEX"])


class OldState(unittest.TestCase):
    def test_state_file_from_the_first_version_still_loads(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            p.write_text('{"sim_03|Blog": {"first_seen": "2026-10-01", "baseline_end": "2026-09-20"}}')
            self.assertIn("sim_03|Blog", State(p).open)


if __name__ == "__main__":
    unittest.main()
