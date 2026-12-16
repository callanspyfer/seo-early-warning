"""Builds 19 SIMULATED accounts so the watcher can be tested on a book of 20. Fieldstone is the only supplied dataset.

13 are healthy. 6 have a planted problem. The detector never reads the 'planted' column in simulated_key.csv.
"""
import csv
import sys
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DAYS = pd.date_range("2026-08-04", "2026-10-12")
SECS = {"Homepage": (.22, 1.4, .33), "Solutions": (.2, 4.8, .07), "Compare": (.09, 3.6, .09),
        "Blog": (.42, 11.8, .024), "Pricing": (.04, 3.2, .11), "Other": (.03, 14.0, .02)}
LEADSHARE = {"Solutions": .5, "Compare": .26, "Blog": .15, "Homepage": .04, "Pricing": .05}
NAMES = ["Alder Payroll", "Brightwell Clinics", "Cobalt Freight", "Dunmore Legal", "Eastlake Dental", "Ferrous Metals",
         "Greyfin Analytics", "Harbor Lending", "Inkwell Print", "Juniper Security", "Kestrel Travel", "Lumen Learning",
         "Marlow Interiors", "Northgate Storage", "Oakline Insurance", "Pinebrook Software", "Quarry Supplies",
         "Redwing Logistics", "Saltmarsh Hotels"]
PLANT = {2: "noindex on Compare, from Sep 2", 5: "demo form broken, from Sep 24", 8: "whole site down 30%, from Sep 16",
         11: "own posts compete with Compare, from Sep 18", 14: "slow Blog decline, from Sep 10", 17: "Pricing redirected away, from Sep 28"}


def build(i, name, rng):
    total = rng.uniform(900, 5500)
    site = f"https://www.{name.split()[0].lower()}.example.com"
    plant = PLANT.get(i, "")
    g, l = [], []
    monthly = rng.uniform(90, 380)
    for d in DAYS:
        dow = .68 if d.dayofweek >= 5 else 1.12
        for s, (share, pos, ctr) in SECS.items():
            f, slip = 1.0, 0.0
            if i == 2 and s == "Compare" and d >= pd.Timestamp("2026-09-02"):
                k = min((d - pd.Timestamp("2026-09-02")).days / 10, 1); f, slip = 1 - .95 * k, 3.5 * k
            if i == 8 and d >= pd.Timestamp("2026-09-16"):
                k = min((d - pd.Timestamp("2026-09-16")).days / 5, 1); f, slip = 1 - .3 * k, 1.6 * k
            if i == 11 and s == "Compare" and d >= pd.Timestamp("2026-09-18"):
                k = min((d - pd.Timestamp("2026-09-18")).days / 7, 1); f, slip = 1 - .7 * k, 5.5 * k
            if i == 14 and s == "Blog" and d >= pd.Timestamp("2026-09-10"):
                k = min((d - pd.Timestamp("2026-09-10")).days / 30, 1); f, slip = 1 - .45 * k, 3 * k
            if i == 17 and s == "Pricing" and d >= pd.Timestamp("2026-09-28"):
                k = min((d - pd.Timestamp("2026-09-28")).days / 4, 1); f, slip = 1 - .9 * k, 6 * k
            c = max(int(total * share * dow * f * rng.normal(1, .05)), 0)
            g.append([d, s, c, int(c / ctr * rng.normal(1, .06)), round(max(pos + slip + rng.normal(0, .03 * pos), 1), 1)])
            if s in LEADSHARE:
                form = 0 if i == 5 and d >= pd.Timestamp("2026-09-24") else 1
                l.append([d, s, rng.poisson(monthly / 30 * LEADSHARE[s] * dow * f * form)])
    words = ["scheduling", "reporting", "billing", "intake", "planning", "tracking"]
    q, crawl = [], []
    pages = [(f"{w} {name.split()[1].lower()}", f"{site}/solutions/{w}", 4.6, 150) for w in words]
    rivals = ["acme", "zenith", "orbit"]
    pages += [(f"{r} alternatives", f"{site}/compare/vs-{r}", 3.4, 90) for r in rivals]
    pages += [(f"how to plan {w}", f"{site}/blog/how-to-plan-{w}", 7, 120) for w in words]
    for w in pd.date_range("2026-08-04", "2026-10-06", freq="7D"):
        for query, url, pos, clicks in pages:
            u, p, c = url, pos, clicks
            if i == 11 and "/compare/" in url and w >= pd.Timestamp("2026-09-22"):
                r = query.split()[0]; p, c = 9.5, 25
                u = f"{site}/blog/{r}-alternatives-list" if rng.random() < .6 else url
            if i == 2 and "/compare/" in url and w >= pd.Timestamp("2026-09-15"):
                u, p, c = f"{site}/blog/how-to-plan-intake", 32, 1
            q.append([w, query, u, int(c * rng.normal(1, .15)), int(c * 12 * rng.normal(1, .15)), round(p * rng.normal(1, .08), 1)])
    for _, url, *_ in pages + [("", f"{site}/", 0, 0), ("", f"{site}/pricing", 0, 0)]:
        robots = "noindex, follow" if i == 2 and "/compare/" in url else "index, follow"
        status = 301 if i == 17 and url.endswith("/pricing") else 200
        crawl.append([url, status, robots, url, "Page", 1200, 40, pd.Timestamp("2026-06-01")])
    log = [[pd.Timestamp("2026-08-18"), "Agency", "Updated title tags on 4 blog posts"],
           [pd.Timestamp("2026-09-03"), "Client", "Edited homepage copy"]]
    if i == 2: log.append([pd.Timestamp("2026-09-01"), "Client", "Launched new Compare page template"])
    if i == 11: log.append([pd.Timestamp("2026-09-17"), "Agency", "12 new blog posts published"])
    if i == 5: log.append([pd.Timestamp("2026-09-23"), "Client", "Replaced demo form vendor"])
    if i == 17: log.append([pd.Timestamp("2026-09-27"), "Client", "Changed Pricing redirect rules"])
    if i in (6, 12): log.append([pd.Timestamp("2026-09-15"), "Client", "Launched new footer template"])
    log.sort()
    tabs = {"GSC_Daily": (g, ["Date", "Site Section", "Clicks", "Impressions", "Avg Position"]),
            "GSC_Queries": (q, ["Week Starting", "Query", "Ranking URL", "Clicks", "Impressions", "Avg Position"]),
            "Crawl_Export": (crawl, ["URL", "Status Code", "Meta Robots", "Canonical URL", "Title", "Word Count", "Inlinks", "Last Modified"]),
            "Organic_Leads": (l, ["Date", "Landing Page Section", "Demo Requests"]),
            "Change_Log": (log, ["Date", "Team", "Change"]),
            "Account_Notes": ([[pd.Timestamp("2026-09-01"), "CSM", "Monthly call. No concerns raised."]], ["Date", "Author", "Note"])}
    path = ROOT / "data/accounts" / f"sim_{i:02d}.xlsx"
    with pd.ExcelWriter(path) as w:
        for t, (rows, cols) in tabs.items():
            pd.DataFrame(rows, columns=cols).to_excel(w, sheet_name=t, index=False)
    return plant


def main():
    rng = np.random.default_rng(int(sys.argv[1]) if len(sys.argv) > 1 else 20261013)
    rows = [["fieldstone", "Fieldstone", "Jordan", 14000, "2026-12-12", "fieldstone.xlsx", "2026-10-12", "no"]]
    key = []
    for i, n in enumerate(NAMES, 1):
        plant = build(i, n, rng)
        key.append([f"sim_{i:02d}", n, plant or "healthy"])
        rows.append([f"sim_{i:02d}", n, ["Jordan", "CSM 2", "CSM 3", "CSM 4"][i % 4], int(rng.integers(3, 17)) * 1000,
                     str((pd.Timestamp("2026-10-13") + pd.Timedelta(days=int(rng.integers(40, 330)))).date()),
                     f"sim_{i:02d}.xlsx", "2026-10-12", "yes"])
    with open(ROOT / "accounts.csv", "w", newline="") as f:
        csv.writer(f).writerows([["id", "name", "csm", "mrr", "renewal", "file", "crawl_date", "simulated"]] + rows)
    with open(ROOT / "data/simulated_key.csv", "w", newline="") as f:
        csv.writer(f).writerows([["id", "name", "planted"]] + key)


if __name__ == "__main__":
    main()
