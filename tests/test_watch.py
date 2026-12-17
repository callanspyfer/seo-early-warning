import http.server
import io
import json
import threading
import unittest
from unittest import mock
from pathlib import Path
import sys
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from watch import crawl, data, detect, explain, gate
import run

CFG = json.loads((ROOT / "config.json").read_text())
ACCT = next(a for a in data.load_book(ROOT) if a.id == "fieldstone")
TABS = data.load_tabs(ACCT.file)


class Fieldstone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tl = run.replay(ACCT, TABS, CFG)
        cls.new = {t["section"]: t["day"] for t in cls.tl if t["event"] == "NEW"}

    def test_catches_both_before_dana(self):
        dana = pd.Timestamp("2026-10-06")
        self.assertEqual(set(self.new), {"Solutions", "Compare"})
        self.assertTrue(all(d < dana for d in self.new.values()))

    def test_solutions_alert_comes_before_core_update(self):
        self.assertLess(self.new["Solutions"], pd.Timestamp("2026-09-15"))

    def test_solutions_blamed_on_redesign_every_time(self):
        for t in self.tl:
            if t["section"] == "Solutions":
                self.assertIn("redesign", t["inc"]["change"]["text"])

    def test_no_lookahead(self):
        v = data.as_of(TABS, ACCT, "2026-09-14", CFG)
        self.assertTrue(v["crawl"].empty)  # the only crawl we were given is from Oct 12
        self.assertLessEqual(v["gsc"].Date.max(), pd.Timestamp("2026-09-12"))
        self.assertLessEqual((v["queries"]["Week Starting"] + pd.Timedelta(days=6)).max(), pd.Timestamp("2026-09-12"))

    def test_impressions_use_the_same_weekdays(self):
        # Sep 27 compares Wed to Fri. Against every day, quiet weekends included, flat demand looked like +12%.
        r = detect.traffic(data.as_of(TABS, ACCT, "2026-09-27", CFG), CFG, {})["Compare"]
        self.assertAlmostEqual(r["impr_change"], 16183 / 16091 - 1, places=4)

    def test_gate_blocks_the_nine_and_only_the_nine(self):
        titles = (ROOT / "data/fieldstone_sprint_topics.txt").read_text().splitlines()
        r = gate.gate(titles, gate.owned_queries(TABS["GSC_Queries"], "2026-09-22"))
        self.assertEqual(len(r), 38)
        self.assertEqual((r.verdict == "BLOCK").sum(), 9)
        self.assertTrue((r[r.verdict == "BLOCK"].section == "Compare").all())


class AiGuard(unittest.TestCase):
    def setUp(self):
        self.view = data.as_of(TABS, ACCT, "2026-10-13", CFG)
        self.inc = detect.analyze(self.view, ACCT, CFG, {"Solutions": pd.Timestamp("2026-09-07")})[0]

    def test_invented_number_is_rejected(self):
        _, _, writer = explain.write(ACCT, self.inc, self.view, caller=lambda p: "You lost 98765 demos.")
        self.assertIn("rejected", writer)

    def test_clean_draft_is_used(self):
        _, text, writer = explain.write(ACCT, self.inc, self.view, caller=lambda p: "What we know: pages are blocked.")
        self.assertEqual(writer, "AI, number-checked")

    def test_list_numbers_are_not_treated_as_data(self):
        _, text, writer = explain.write(ACCT, self.inc, self.view,
                                        caller=lambda p: "Check first\n1. The tag.\n2. The template.\n5) The sitemap.")
        self.assertEqual(writer, "AI, number-checked")
        self.assertIn("2. The template.", text)

    def test_invented_number_inside_a_list_is_still_rejected(self):
        _, _, writer = explain.write(ACCT, self.inc, self.view, caller=lambda p: "1. You lost 98765 demos.")
        self.assertIn("rejected", writer)

    def test_cut_off_draft_is_not_sent(self):
        reply = json.dumps({"stop_reason": "max_tokens", "content": [{"type": "text", "text": "Half a sen"}]}).encode()
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test"}), \
                mock.patch("urllib.request.urlopen", return_value=io.BytesIO(reply)):
            _, text, writer = explain.write(ACCT, self.inc, self.view)
        self.assertIn("DraftCutOff", writer)
        self.assertNotIn("Half a sen", text)

    def test_ai_outage_does_not_block_the_alert(self):
        def boom(p): raise TimeoutError
        _, text, writer = explain.write(ACCT, self.inc, self.view, caller=boom)
        self.assertIn("AI call failed", writer)
        self.assertTrue(text)


class LiveCrawl(unittest.TestCase):
    def test_finds_meta_header_and_status_problems(self):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                code = {"/gone": 404, "/moved": 301}.get(self.path, 200)
                self.send_response(code)
                if self.path == "/header": self.send_header("X-Robots-Tag", "noindex")
                if self.path == "/moved": self.send_header("Location", "/ok")
                self.end_headers()
                self.wfile.write(b'<meta name="robots" content="noindex, follow">' if self.path == "/meta" else b"<title>x</title>")
            def log_message(self, *a): pass
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{s.server_port}"
        r = {x["url"].replace(base, ""): x["problem"] for x in crawl.check_all([base + p for p in ("/ok", "/meta", "/header", "/gone", "/moved")])}
        s.shutdown()
        self.assertEqual(r, {"/ok": None, "/meta": "noindex", "/header": "noindex", "/gone": "status 404", "/moved": "status 301"})


if __name__ == "__main__":
    unittest.main()
