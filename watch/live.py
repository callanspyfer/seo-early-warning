"""The morning live crawl: fetch each account's key pages, compare with the last check, never guess."""
import pandas as pd
from . import crawl
from .detect import norm, section_of


def urls_for(root, acct):
    path = root / "data/urls" / f"{acct.id}.txt"
    if not path.exists():
        return []
    lines = [x.strip() for x in path.read_text().splitlines()]
    return list(dict.fromkeys(x for x in lines if x and not x.startswith("#")))


def not_run(why):
    return dict(ran=False, why=why, total=0, ok=[], faults=[], unknown=[], flips={}, new_problems=[])


def morning(urls, day, memory, cfg, fetch=crawl.check_all):
    """memory is {url: {result, seen, last_ok}} from earlier mornings. It is updated in place."""
    if not urls:
        return not_run("no live URLs listed")
    day = pd.Timestamp(day)
    today = str(day.date())
    r = dict(not_run(""), ran=True, total=len(urls))
    for page in fetch(urls):
        url, was = page["url"], memory.get(page["url"], {})
        if not page["checked"]:
            r["unknown"].append((url, page["problem"]))
            # A page last seen as noindex is not healed by a failed fetch. Keep the finding, with its real date.
            if was.get("result") == "noindex" and (day - pd.Timestamp(was["seen"])).days <= cfg["crawl_max_age_days"]:
                r["faults"].append((section_of(url), url, "noindex", pd.Timestamp(was["seen"])))
            continue
        result = page["problem"] or "ok"
        if result == "ok":
            r["ok"].append(url)
        else:
            r["faults"].append((section_of(url), url, result, day))
            if result == "noindex" and was.get("last_ok"):
                r["flips"][url] = pd.Timestamp(was["last_ok"])
            if result != "noindex" and was.get("result") != result:
                r["new_problems"].append((url, result))
        memory[url] = dict(result=result, seen=today, last_ok=today if result == "ok" else was.get("last_ok"))
    for url in [u for u in memory if u not in urls]:
        del memory[url]
    r["ok"] = [norm(u) for u in r["ok"]]
    return r


def note(r):
    """One plain line for the digest. Says what was not looked at."""
    if not r["ran"]:
        return f"Live crawl not run: {r['why']}"
    bad = {f[1] for f in r["faults"]} - {u for u, _ in r["unknown"]}
    text = f"Live crawl: {r['total']} key pages, {len(r['ok'])} ok, {len(bad)} with a problem, {len(r['unknown'])} not checked"
    return text + "".join(f"; NOT CHECKED {u} ({why})" for u, why in r["unknown"])


def file_note(acct, day, cfg):
    """The exported crawl file is always named with its date, and says so when it is too old to count."""
    if pd.isna(acct.crawl_date):
        return "No crawl file"
    age = (pd.Timestamp(day) - acct.crawl_date).days
    when = f"{acct.crawl_date:%b %-d, %Y}"
    if age < 0:
        return f"Crawl file from {when} ignored, it is dated after this run"
    if age > cfg["crawl_max_age_days"]:
        return f"Crawl file from {when} ignored, {age} days old"
    return f"Crawl file from {when} used, {age} day{'' if age == 1 else 's'} old"
