"""Detection is plain arithmetic, on purpose. The AI never decides whether something is wrong."""
import math
import re
import pandas as pd

DAY = pd.Timedelta(days=1)


def poisson_cdf(k, lam):
    return sum(math.exp(-lam + i * math.log(lam) - math.lgamma(i + 1)) for i in range(int(k) + 1))


def norm(url):
    return str(url).rstrip("/")


def section_of(url):
    path = re.sub(r"^https?://[^/]+", "", str(url)).strip("/")
    head = path.split("/")[0]
    return {"": "Homepage", "solutions": "Solutions", "compare": "Compare", "blog": "Blog",
            "pricing": "Pricing"}.get(head, "Other")


def baseline_window(end, cfg, frozen=None):
    hi = frozen if frozen is not None else end - DAY * (cfg["window_days"] - 1 + cfg["baseline_gap_days"])
    return hi - DAY * (cfg["baseline_days"] - 1), hi


def frozen_for(frozen, sec):
    """The pre-drop baseline for a section: its own, or that of a wider incident that covers it."""
    return frozen.get(sec, frozen.get("SITEWIDE", frozen.get("NOINDEX")))


def traffic(view, cfg, frozen):
    """Last 3 days against the same weekdays in the baseline, per site section."""
    out = {}
    end = view["gsc_to"]
    for sec, d in view["gsc"].groupby("Site Section"):
        d = d.set_index("Date").sort_index()
        lo, hi = baseline_window(end, cfg, frozen_for(frozen, sec))
        base = d.loc[lo:hi]
        now = d.loc[end - DAY * (cfg["window_days"] - 1):end]
        if len(base) < cfg["baseline_min_days"] or len(now) < cfg["window_days"]:
            continue
        if base.Clicks.mean() < cfg["min_daily_clicks"]:
            continue
        by_dow = base.Clicks.groupby(base.index.dayofweek).mean()
        resid = base.Clicks / base.index.dayofweek.map(by_dow) - 1
        sd = max(float(resid.std()), 0.03)
        expected = sum(by_dow.get(x, base.Clicks.mean()) for x in now.index.dayofweek)
        change = now.Clicks.sum() / expected - 1
        impr_dow = base.Impressions.groupby(base.index.dayofweek).mean()
        impr_expected = sum(impr_dow.get(x, base.Impressions.mean()) for x in now.index.dayofweek)
        z = change / (sd / math.sqrt(len(now)))
        psd = max(float(base["Avg Position"].std()), 0.1)
        slip = now["Avg Position"].mean() - base["Avg Position"].mean()
        pz = slip / (psd / math.sqrt(len(now)))
        out[sec] = dict(change=change, z=z, clicks=int(now.Clicks.sum()), expected=expected,
                        pos_before=base["Avg Position"].mean(), pos_now=now["Avg Position"].mean(),
                        slip=slip, pz=pz,
                        impr_change=now.Impressions.sum() / impr_expected - 1,
                        clicks_down=change <= -cfg["warn_drop"] and z <= -cfg["z_trigger"],
                        # Rank alone is not enough: new low-ranking pages drag a section's average down
                        # while every old page is fine. Clicks must be slipping too.
                        pos_down=slip >= cfg["position_slip"] and pz >= cfg["z_trigger"] and change <= -cfg["soft_drop"])
    return out


def onset(view, sec, cfg, frozen=None):
    """First day of the current run of bad days: at least 10% under the same-weekday norm or rank visibly worse."""
    d = view["gsc"][view["gsc"]["Site Section"] == sec].set_index("Date").sort_index()
    lo, hi = baseline_window(view["gsc_to"], cfg, frozen)
    base = d.loc[lo:hi]
    by_dow = base.Clicks.groupby(base.index.dayofweek).mean()
    p, psd = base["Avg Position"].mean(), max(base["Avg Position"].std(), 0.1)
    first = view["gsc_to"]
    for day in reversed(d.loc[hi + DAY:].index):
        r = d.loc[day]
        if r.Clicks / by_dow[day.dayofweek] - 1 <= -0.10 or r["Avg Position"] - p > 3 * psd:
            first = day
        else:
            break
    return first


def week_share(view, cfg, frozen):
    """Last 7 days of clicks as a share of normal, per section. Lined up with the 7-day demo request window."""
    out, end = {}, view["gsc_to"]
    for sec, d in view["gsc"].groupby("Site Section"):
        d = d.set_index("Date").sort_index()
        lo, hi = baseline_window(end, cfg, frozen_for(frozen, sec))
        base = d.Clicks.loc[lo:hi]
        if len(base) >= cfg["baseline_min_days"] and base.mean() > 0:
            out[sec] = min(d.Clicks.loc[end - DAY * 6:end].mean() / base.mean(), 1)
    return out


def leads(view, cfg, frozen=None):
    """7-day demo requests against baseline. Counts are small, so this uses a Poisson test, not a percentage alone.

    `unexplained` asks a second question: are demo requests well below what is left after the traffic drop?
    That is what separates a broken form from an ordinary ranking problem when both could be true.
    """
    d = view["leads"]
    end = view["leads_to"]
    hi = min(frozen.values()) if frozen else end - DAY * 14  # an open incident keeps its pre-drop lead baseline too
    lo = hi - DAY * (cfg["baseline_days"] - 1)
    base = d[(d.Date >= lo) & (d.Date <= hi)]
    n = base.Date.nunique()
    if n < cfg["baseline_min_days"]:
        return None
    now = d[d.Date > end - DAY * 7]
    exp = base["Demo Requests"].sum() / n * 7
    got = int(now["Demo Requests"].sum())
    if exp < cfg["leads_min_expected"]:
        return None
    p = poisson_cdf(got, exp)
    by = (base.groupby("Landing Page Section")["Demo Requests"].sum() / n * 30).to_dict()
    share = week_share(view, cfg, frozen or {})
    after_traffic = sum(v / 30 * 7 * share.get(s, 1) for s, v in by.items())
    low = lambda e: e > 0 and got / e - 1 <= -cfg["leads_drop"] and poisson_cdf(got, e) <= cfg["leads_p"]
    return dict(got=got, expected=exp, change=got / exp - 1, p=p, monthly_by_section=by,
                after_traffic=after_traffic, down=low(exp), unexplained=low(exp) and low(after_traffic))


def url_swaps(view):
    """Queries whose long-standing ranking page was replaced, split by what replaced it."""
    q = view["queries"]
    if q["Week Starting"].nunique() < 4:
        return []
    weeks = sorted(q["Week Starting"].unique())
    out = []
    for query, d in q.groupby("Query"):
        d = d.sort_values("Week Starting")
        home = d["Ranking URL"].iloc[:4].mode()[0]
        if (d["Ranking URL"].iloc[:4] == home).sum() < 4:
            continue
        recent = d[d["Week Starting"] >= weeks[-2]]
        alt = recent[recent["Ranking URL"] != home]
        if alt.empty:
            continue
        last = alt.iloc[-1]
        before = d["Avg Position"].iloc[:4].mean()
        on_topic = topic_overlap(query, last["Ranking URL"].rsplit("/", 1)[-1].replace("-", " ")) >= 1
        out.append(dict(query=query, home=home, section=section_of(home), replacement=last["Ranking URL"],
                        week=last["Week Starting"], pos_before=before, pos_now=last["Avg Position"],
                        kind="self-competition" if on_topic else "page dropped"))
    return out


def crawl_faults(crawl, sections, seen=None):
    """Problems in the crawl file as (section, url, what, date the crawl was taken)."""
    bad = []
    for _, r in crawl.iterrows():
        sec = section_of(r.URL)
        if sec not in sections:
            continue
        robots = str(r["Meta Robots"]).lower()
        if "noindex" in robots:
            bad.append((sec, r.URL, "noindex", seen))
        elif r["Status Code"] != 200:
            bad.append((sec, r.URL, f"status {r['Status Code']}", seen))
        elif isinstance(r["Canonical URL"], str) and r["Canonical URL"].rstrip("/") != r.URL.rstrip("/"):
            bad.append((sec, r.URL, "canonical points elsewhere", seen))
    return bad


# --- topic matching, shared by swap classification and the pre-publish gate ---
STOP = set("a an the and or vs versus for of to in on how what is are which your guide complete best top list "
           "quick comparison compared review reviews better growing teams software tool tools tips 2025 2026".split())


def tokens(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {re.sub(r"(ies|s)$", lambda m: "y" if m.group() == "ies" else "", w) for w in words if w not in STOP}


def topic_overlap(query, title):
    q = tokens(query)
    return len(q & tokens(title)) / len(q) if q else 0


# --- turn signals into incidents ---
def likely_change(view, sec, start, cfg):
    """Most relevant logged change in the two weeks before the drop began."""
    c = view["changes"]
    c = c[(c.Date <= start) & (c.Date >= start - DAY * cfg["change_lookback_days"])]
    best = None
    for _, r in c.iterrows():
        text = r.Change.lower()
        s = (3 if sec.lower() in text else 0) + (2 if any(w in text for w in cfg["risky_change_words"]) else 0) \
            + (2 if any(w in text for w in cfg["bulk_content_words"]) else 0)
        if s and (best is None or s >= best[0]):
            best = (s, r)
    return None if best is None else dict(date=best[1].Date, team=best[1].Team, text=best[1].Change)


def incident(**kw):
    return {**dict(confidence="hunch", severity="warning", metrics=None, change=None, swaps=[], faults=[], flat=[],
                   down=[], leads_at_risk=None, flips={}, dropped=True, leads=None, as_of=None), **kw}


def all_faults(view, cfg, live):
    """Live results beat the crawl file for any page the live crawl managed to read."""
    file = crawl_faults(view["crawl"], cfg["commercial_sections"] + ["Homepage"], view["crawl_date"])
    if not live:
        return file
    known = set(live["ok"]) | {norm(f[1]) for f in live["faults"]}
    return live["faults"] + [f for f in file if norm(f[1]) not in known]


def noindex_confidence(faults, day):
    """Only a page read today is proven. Anything older was true then and needs a fresh look."""
    return "proven" if any(f[2] == "noindex" and f[3] == day for f in faults) else "strong"


def analyze(view, acct, cfg, frozen=None, live=None):
    frozen = frozen or {}
    day = view["day"]
    t = traffic(view, cfg, frozen)
    ld = leads(view, cfg, frozen)
    swaps = url_swaps(view)
    faults = all_faults(view, cfg, live)
    flips = live["flips"] if live else {}
    down = [s for s, r in t.items() if r["clicks_down"] or r["pos_down"]]
    tagged = [f for f in faults if f[2] == "noindex"]
    tagged_secs = sorted({f[0] for f in tagged})
    flat = [s for s, r in t.items() if s not in down and abs(r["change"]) < cfg["warn_drop"]]
    risk = lambda s: max((ld["monthly_by_section"].get(s, 0) if ld else 0) * (-t[s]["change"] if s in t else 1), 0)
    incidents = []

    sitewide = len(t) >= 3 and len(down) / len(t) >= cfg["sitewide_share"]
    # Noindex across the site is its own alert. It must never be filed under "maybe it was Google".
    grouped = bool(tagged) and (sitewide or len(tagged_secs) >= cfg["noindex_group_sections"])
    if grouped:
        hit = [s for s in tagged_secs if s in down]
        incidents.append(incident(key="NOINDEX", section="Noindex on key pages", cause="noindex", severity="critical",
                                  confidence=noindex_confidence(tagged, day), faults=tagged, flips=flips, down=hit,
                                  dropped=bool(hit), leads_at_risk=sum(risk(s) for s in tagged_secs),
                                  start=min([onset(view, s, cfg, frozen_for(frozen, s)) for s in hit] or [view["gsc_to"]])))
    if sitewide:
        avg = sum(t[s]["change"] for s in down) / len(down)
        incidents.append(incident(key="SITEWIDE", section="Whole site", cause="sitewide",
                                  severity="critical" if avg <= -cfg["critical_drop"] else "warning",
                                  start=min(onset(view, s, cfg, frozen_for(frozen, s)) for s in down),
                                  faults=faults, flat=flat, down=down, avg_change=avg))
    else:
        for sec in down + [s for s in tagged_secs if s not in down]:
            if grouped and sec in tagged_secs:
                continue  # already covered by the NOINDEX alert
            r = t.get(sec)
            start = onset(view, sec, cfg, frozen_for(frozen, sec)) if r else view["gsc_to"]
            sw = [s for s in swaps if s["section"] == sec and s["pos_now"] - s["pos_before"] >= 2]
            fx = [f for f in faults if f[0] == sec]
            comp = [s for s in sw if s["kind"] == "self-competition"]
            gone = [s for s in sw if s["kind"] == "page dropped"]
            if any(f[2] == "noindex" for f in fx):
                cause, conf = "noindex", noindex_confidence(fx, day)
            elif len(comp) > len(gone):
                cause, conf = "self-competition", "strong"
            elif gone:
                cause, conf = "page dropped", "strong"
            else:
                cause, conf = "unexplained", "hunch"
            drop = -r["change"] if r else 1
            commercial = sec in cfg["commercial_sections"]
            sev = "critical" if cause == "noindex" or (drop >= cfg["critical_drop"] and commercial) else "warning"
            incidents.append(incident(key=sec, section=sec, cause=cause, confidence=conf, severity=sev, metrics=r,
                                      start=start, change=likely_change(view, sec, start, cfg), swaps=sw, faults=fx,
                                      flat=flat, down=down, dropped=sec in down, leads_at_risk=risk(sec),
                                      flips={u: d for u, d in flips.items() if section_of(u) == sec}))

    # A broken form gets its own alert even when a ranking problem is already open.
    if ld and (ld["unexplained"] if incidents else ld["down"]):
        left = ld["after_traffic"] if incidents else ld["expected"]
        incidents.append(incident(key="LEADS", section="Demo requests", confidence="strong", severity="critical",
                                  cause="leads beyond traffic" if incidents else "leads only",
                                  start=frozen["LEADS"] + DAY * 3 if "LEADS" in frozen else view["leads_to"] - DAY * 6,
                                  flat=flat, leads_at_risk=(left - ld["got"]) / 7 * 30))
    return finish(incidents, acct, day, ld)


def crawl_only(acct, day, live, cfg):
    """When the traffic export is missing or stale, a noindex tag must still be reported."""
    day = pd.Timestamp(day)
    tagged = [f for f in live["faults"] if f[2] == "noindex"]
    secs = sorted({f[0] for f in tagged})
    if len(secs) >= cfg["noindex_group_sections"]:
        groups = [("NOINDEX", "Noindex on key pages", tagged)]
    else:
        groups = [(s, s, [f for f in tagged if f[0] == s]) for s in secs]
    return finish([incident(key=k, section=s, cause="noindex", confidence=noindex_confidence(fx, day), severity="critical",
                            start=day - DAY * 2, faults=fx, dropped=False,
                            flips={f[1]: live["flips"][f[1]] for f in fx if f[1] in live["flips"]}) for k, s, fx in groups],
                  acct, day, None)


def finish(incidents, acct, day, ld):
    # Priority: revenue on the account, scaled by how close renewal is and how many leads are exposed.
    days = max((acct.renewal - day).days, 1)
    for i in incidents:
        i["leads"] = ld
        i["as_of"] = day
        i["pages"] = sorted({norm(f[1]) for f in i["faults"] if f[2] == "noindex"})
        i["days_to_renewal"] = days
        i["priority"] = round(acct.mrr / 1000 * (2 if i["severity"] == "critical" else 1) *
                              (1.5 if days <= 90 else 1) * (1 + (i["leads_at_risk"] or 0) / 100), 1)
    return incidents


def pages_seen_ok(view, live):
    """Pages read and found indexable, so a tag that comes back later counts as a new problem."""
    c = view["crawl"]
    ok = {norm(u) for u in c[~c["Meta Robots"].astype(str).str.lower().str.contains("noindex")].URL}
    if live:
        ok = (ok - {norm(f[1]) for f in live["faults"]}) | set(live["ok"])
    return ok


def release_checks(view, day, cfg):
    """Fires the morning after a risky change or a bulk publish, before any traffic moves."""
    c = view["changes"]
    c = c[c.Date == pd.Timestamp(day) - DAY]
    out = []
    for _, r in c.iterrows():
        text = r.Change.lower()
        if any(w in text for w in cfg["risky_change_words"]):
            out.append(("release", r.Team, r.Change))
        elif any(w in text for w in cfg["bulk_content_words"]):
            out.append(("bulk content", r.Team, r.Change))
    return out
