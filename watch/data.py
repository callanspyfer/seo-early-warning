"""Loads one account workbook and hides anything that would not have been visible on the as-of date."""
import csv
from dataclasses import dataclass
from pathlib import Path
import pandas as pd

TABS = {
    "GSC_Daily": ["Date", "Site Section", "Clicks", "Impressions", "Avg Position"],
    "GSC_Queries": ["Week Starting", "Query", "Ranking URL", "Clicks", "Impressions", "Avg Position"],
    "Crawl_Export": ["URL", "Status Code", "Meta Robots", "Canonical URL", "Title", "Last Modified"],
    "Organic_Leads": ["Date", "Landing Page Section", "Demo Requests"],
    "Change_Log": ["Date", "Team", "Change"],
    "Account_Notes": ["Date", "Author", "Note"],
}


@dataclass
class Account:
    id: str
    name: str
    csm: str
    mrr: float
    renewal: pd.Timestamp
    file: Path
    crawl_date: pd.Timestamp
    simulated: bool


def load_book(root):
    root = Path(root)
    with open(root / "accounts.csv", newline="") as f:
        return [Account(r["id"], r["name"], r["csm"], float(r["mrr"]), pd.Timestamp(r["renewal"]),
                        root / "data/accounts" / r["file"], pd.Timestamp(r["crawl_date"]),
                        r["simulated"] == "yes") for r in csv.DictReader(f)]


def load_tabs(path):
    tabs = pd.read_excel(path, sheet_name=None)
    for tab, cols in TABS.items():
        if tab not in tabs:
            raise ValueError(f"{path.name}: missing tab {tab}")
        missing = set(cols) - set(tabs[tab].columns)
        if missing:
            raise ValueError(f"{path.name}: {tab} is missing columns {sorted(missing)}")
    return tabs


def as_of(tabs, acct, day, cfg):
    """What a person could actually have seen on the morning of `day`. No lookahead."""
    day = pd.Timestamp(day)
    gsc_to = day - pd.Timedelta(days=cfg["gsc_lag_days"])
    leads_to = day - pd.Timedelta(days=cfg["leads_lag_days"])
    q = tabs["GSC_Queries"]
    crawl = tabs["Crawl_Export"]
    # An old crawl says nothing about today: the tag may have been removed, or added, since.
    crawl_usable = 0 <= (day - acct.crawl_date).days <= cfg["crawl_max_age_days"]
    return {
        "gsc": tabs["GSC_Daily"][tabs["GSC_Daily"].Date <= gsc_to],
        "leads": tabs["Organic_Leads"][tabs["Organic_Leads"].Date <= leads_to],
        # a weekly row is only complete once its 7th day is in
        "queries": q[q["Week Starting"] + pd.Timedelta(days=6) <= gsc_to],
        "crawl": crawl if crawl_usable else crawl.iloc[0:0],
        "crawl_date": acct.crawl_date,
        "changes": tabs["Change_Log"][tabs["Change_Log"].Date <= day],
        "notes": tabs["Account_Notes"][tabs["Account_Notes"].Date <= day],
        "day": day, "gsc_to": gsc_to, "leads_to": leads_to,
    }
