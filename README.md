# SEO early warning

Checks a book of 20 client accounts every morning, works out which section of which site is in trouble, says what most likely caused it, and messages the CSM who owns it. If nobody picks it up in 2 days, it goes to the team lead.

**On the Fieldstone data:** Solutions alert on the morning of Sep 14, Compare alert on Sep 27. Dana flagged the drop on Oct 6. The pre-publish check blocks 9 of the 38 blog topics before they go live.

## Known limit: this is not connected to live data

**Out of the box this is a demo on saved data, not live monitoring.**

- There is no Search Console connection. Clicks, rankings and demo requests come from the Excel files in `data/accounts/`, which someone has to replace.
- The scheduled job is fixed to **Oct 13, 2026**. Left as it is, it rechecks that same day every morning. **A green run does not mean the accounts are healthy today.**
- The live crawl does not run on a fixed past date, and no real URLs are supplied. Every account therefore reports "live crawl not run" until you do both steps in "Turn on the live crawl".

Connecting Search Console needs Google access for each client and has not been built or tested.

## Run it

```
pip install -r requirements.txt
python run.py replay                      # Fieldstone day by day, about 5 seconds
rm -f state.json                          # forget alerts already sent, so the next command shows them all
python run.py run --as-of 2026-10-13      # full morning check across 20 accounts, first run about 30 seconds
python run.py gate --account fieldstone --titles data/fieldstone_sprint_topics.txt --before 2026-09-22
python run.py scorecard                   # every account, alert vs truth, about 30 seconds
python run.py crawl --urls my_urls.txt    # one-off live check of any list of URLs
python -m unittest discover -s tests      # 30 tests, about a minute
```

`my_urls.txt` is an example with one safe public page, https://example.com/. Replace it with the client's own pages, one full URL per line.

Delete `state.json` to start again from a clean first run. Output lands in `out/`: `digest.html`, `replay_fieldstone.html`, `slack_messages.txt`, `gate.csv`.

To run on its own, push this to GitHub. `.github/workflows/daily.yml` runs it every morning. Add these repository secrets:

| Secret | What it does | Without it |
|---|---|---|
| `SLACK_WEBHOOK_URL` | Sends alerts to Slack | Alerts are saved to `out/slack_messages.txt` |
| `ANTHROPIC_API_KEY` | Claude writes the brief and client message | A fixed template is used |

## Turn on the live crawl

1. Add `data/urls/<account id>.txt` with one key page per line. See `data/urls/README.md`.
2. Let the job use today's date: in `.github/workflows/daily.yml`, replace the date with empty quotes in both places: `default: "2026-10-13"` and `|| '2026-10-13'`. Traffic will then report "NOT CHECKED: data is stale" until you also supply fresh exports, but the crawl works without them.

Each morning it then reads every listed page and compares it with the last check:

| What it finds | What it does |
|---|---|
| A page is now noindex | Alerts that morning, before traffic moves. Another page, or a tag that comes back, alerts again |
| A page is missing, redirected or canonicalized elsewhere | Alerts once |
| A page cannot be fetched (timeout, 401, 403, 429, 5xx) | Reports "not checked" every morning. Never counted as healthy, and never clears a known noindex |
| An account has no URL list | Reports "live crawl not run" every morning |

`--force-crawl` runs the crawl with a past `--as-of` date. It is for demos and tests only.

## How it decides

1. **Is something wrong?** Last 3 days per site section against an earlier 4-week baseline. Clicks are compared with the same weekdays. Rank is compared with the average of the whole 4-week baseline. Demo requests use 7 days and a test built for small counts.
2. **Is it us or Google?** If most sections fall together, it says so. If one section falls and the rest are flat, it says that argues against a Google update.
3. **What caused it?** It checks four things: noindex, status and canonical in the live crawl or a crawl file no more than 7 days old; whether the ranking page was swapped for another page; whether that page covers the same topic; and what was logged as changed in the 14 days before the drop.
   Noindex is called "proven" only when the page was read that same day. Anything older shows its date and asks for a fresh look.
4. **Can one problem hide another?** Noindex across several sections gets its own alert next to any sitewide one. Demo requests get their own alert when they fall much further than the traffic drop explains.
5. **Who hears about it?** One message when it opens, one if it gets worse, one if the cause is found, one to the team lead if it sits for 2 days. Sorted by account value, renewal date and leads at risk.

## Where AI is used, and where it is not

Detection is plain arithmetic, so the same data always gives the same alert. Claude reads the evidence plus the change log and account notes, and writes the brief. Every number in its draft is checked against the evidence. If it uses one that is not there, or the draft is cut off, the draft is thrown out and the template is sent. If the AI is down, the alert still goes out. If Slack rejects a message, the run carries on, the message is kept in `state.json`, and it goes out first next time.

## What to know before trusting it

- **Only Fieldstone is supplied data.** The other 19 accounts are simulated by `tools/make_book.py`, 13 healthy and 6 with a planted problem. The thresholds were tuned while looking at Fieldstone, so treat the results as a working test, not proof of real-world accuracy.
- **Across 5 random versions of the simulated book,** (seeds 1 to 5) there were 3 false alerts in 65 healthy-account runs.
- **The replay does not cheat with the crawl.** The only crawl supplied is from Oct 12, so the Sep 14 alert says "cause not confirmed" and points to the Sep 8 redesign. It does not claim to have seen the noindex tag. All 14 pages were last modified on Sep 8, so a crawl on Sep 9 would have alerted five days earlier if the tags went live with the redesign.
- **Search Console data runs late.** The replay assumes 2 days.
- **The crawl reads the HTML the server sends.** It does not see a noindex added by JavaScript, or pages blocked in robots.txt.
- **Holiday weeks will raise false alarms.** A 35% drop across every section for one week set off a sitewide alert on all 19 simulated accounts.
- **Very slow declines can be missed.** About 0.25% a day (13% over 8 weeks) raised no alert in testing.
- **Claude's messages have been tested live, once fixed.** On the first real run the number check wrongly rejected 5 of 8 drafts, because it read "2." in a numbered list as a made-up figure, and both Fieldstone messages were cut off. After the fix, 7 of 8 were sent and 1 was rejected. `sample_output/digest.html` is that run. The check only covers numbers written as digits, so a CSM should read every client message before sending it.
- **Not tested:** real Slack and crawling real client sites. Both were tested on local servers. The GitHub schedule has run.
