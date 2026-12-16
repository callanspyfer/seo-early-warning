"""Pre-publish gate: does a planned topic target something one of our pages already ranks for?"""
import pandas as pd
from .detect import tokens, topic_overlap, section_of


def owned_queries(queries, before=None, max_position=10):
    q = queries if before is None else queries[queries["Week Starting"] + pd.Timedelta(days=6) < pd.Timestamp(before)]
    q = q[q["Week Starting"] >= q["Week Starting"].max() - pd.Timedelta(days=21)]
    g = q.groupby(["Query", "Ranking URL"]).agg(pos=("Avg Position", "mean"), clicks=("Clicks", "mean")).reset_index()
    g = g[g.pos <= max_position].sort_values("clicks", ascending=False).drop_duplicates("Query")
    return g


def gate(titles, owned):
    rows = []
    for t in titles:
        best = max(owned.itertuples(), key=lambda o: (topic_overlap(o.Query, t), len(tokens(o.Query)), o.clicks))
        score = topic_overlap(best.Query, t)
        if score >= 1:
            verdict = "BLOCK"
        elif score >= 0.66:
            verdict = "REVIEW"
        else:
            verdict = "OK"
        rows.append(dict(title=t, verdict=verdict, query=best.Query if score >= .66 else "", page=best[2] if score >= .66 else "",
                         section=section_of(best[2]) if score >= .66 else "", position=round(best.pos, 1) if score >= .66 else None,
                         weekly_clicks=round(best.clicks) if score >= .66 else None))
    return pd.DataFrame(rows)
