"""Remembers open incidents so the team hears about each one once, and again only if it gets worse or sits."""
import json
import pandas as pd

RANK = {"warning": 1, "critical": 2}
CAUSE_RANK = {"unexplained": 0, "leads only": 0, "leads beyond traffic": 0, "sitewide": 0, "page dropped": 1, "self-competition": 1, "noindex": 2}


class State:
    def __init__(self, path=None):
        self.path = path
        raw = json.loads(path.read_text()) if path and path.exists() else {}
        if raw and "open" not in raw:  # file written by the first version, which held only open incidents
            raw = {"open": raw}
        self.open = raw.get("open", {})
        self.crawl = raw.get("crawl", {})    # {account: {url: last live result}}
        self.unsent = raw.get("unsent", [])  # Slack messages that failed, sent first next time

    def frozen(self, acct_id):
        """Open incidents keep their pre-drop baseline, so a long outage never becomes the new normal."""
        return {k.split("|")[1]: pd.Timestamp(v["baseline_end"]) for k, v in self.open.items()
                if k.startswith(acct_id + "|") and v.get("baseline_end")}

    def update(self, acct, incidents, day, cfg, ok_pages=(), partial=False):
        """partial means traffic could not be read, so a missing incident proves nothing and is not counted as clear."""
        day = pd.Timestamp(day)
        events, seen = [], set()
        for k, o in self.open.items():
            if k.startswith(acct.id + "|"):
                o["pages"] = [u for u in o.get("pages", []) if u not in ok_pages]
        for i in incidents:
            k = f"{acct.id}|{i['key']}"
            seen.add(k)
            o = self.open.get(k)
            if o is None:
                self.open[k] = o = dict(first_seen=str(day.date()), severity=i["severity"], cause=i["cause"],
                                        acked=False, escalated=False, clear=0, pages=i["pages"],
                                        baseline_end=str((i["start"] - pd.Timedelta(days=3)).date()))
                events.append(("NEW", i))
                continue
            o["clear"] = 0
            more = set(i["pages"]) - set(o.get("pages", []))
            o["pages"] = sorted(set(o.get("pages", [])) | more)
            if RANK[i["severity"]] > RANK[o["severity"]]:
                o["severity"] = i["severity"]
                o["cause"] = i["cause"] if CAUSE_RANK[i["cause"]] >= CAUSE_RANK[o["cause"]] else o["cause"]
                events.append(("WORSE", i))
            elif CAUSE_RANK[i["cause"]] > CAUSE_RANK[o["cause"]]:
                o["cause"] = i["cause"]
                events.append(("CAUSE FOUND", i))
            elif more:
                events.append(("MORE PAGES NOINDEX", i))
            elif not o["acked"] and not o["escalated"] and (day - pd.Timestamp(o["first_seen"])).days >= cfg["escalate_after_days"]:
                o["escalated"] = True
                events.append(("NOT PICKED UP, TO TEAM LEAD", i))
        for k in [] if partial else [k for k in self.open if k.startswith(acct.id + "|") and k not in seen]:
            self.open[k]["clear"] += 1
            if self.open[k]["clear"] >= cfg["resolve_after_clear_days"]:
                del self.open[k]
        return events

    def ack(self, key):
        if key not in self.open:
            raise SystemExit(f"No open incident {key}. Open: {', '.join(self.open) or 'none'}")
        self.open[key]["acked"] = True

    def save(self):
        if self.path:
            tmp = self.path.with_suffix(".tmp")  # written whole, then swapped in, so a crash cannot leave half a file
            tmp.write_text(json.dumps(dict(open=self.open, crawl=self.crawl, unsent=self.unsent), indent=2))
            tmp.replace(self.path)
