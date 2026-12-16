"""Live indexability check for money pages. Standard library only. Run daily and right after any release."""
import concurrent.futures as cf
import urllib.error
import urllib.request
from html.parser import HTMLParser


class Head(HTMLParser):
    def __init__(self):
        super().__init__()
        self.robots, self.canonical, self.title, self._t = [], None, "", False

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "meta" and a.get("name", "").lower() in ("robots", "googlebot"):
            self.robots.append(a.get("content", "").lower())
        if tag == "link" and "canonical" in a.get("rel", "").lower().split():
            self.canonical = a.get("href")
        self._t = tag == "title"

    def handle_data(self, data):
        if self._t:
            self.title += data
            self._t = False


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def check(url):
    """One retry, because a single dropped connection should not leave a page unchecked."""
    r = fetch(url)
    return r if r["checked"] else fetch(url)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "SEO-Early-Warning/1.0"})
    try:
        r = urllib.request.build_opener(NoRedirect).open(req, timeout=20)
        status, headers, body = r.status, r.headers, r.read(500_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status, headers, body = e.code, e.headers, ""
    except Exception as e:
        # A failed fetch is reported as unknown. It is never treated as "page is fine".
        return dict(url=url, status=None, checked=False, robots="(unknown)", problem=f"could not fetch: {type(e).__name__}")
    if status in (401, 403, 429) or status >= 500:
        # The server refused us or broke. We did not see the page, so we know nothing about it.
        return dict(url=url, status=status, checked=False, robots="(unknown)", problem=f"could not fetch: status {status}")
    h = Head()
    h.feed(body)
    robots = ", ".join(h.robots + [v.lower() for v in headers.get_all("X-Robots-Tag", [])])
    problem = None
    if status != 200:
        problem = f"status {status}"
    elif "noindex" in robots or "none" in [x.strip() for x in robots.split(",")]:
        problem = "noindex"
    elif h.canonical and h.canonical.rstrip("/") != url.rstrip("/"):
        problem = f"canonical points to {h.canonical}"
    return dict(url=url, status=status, checked=True, robots=robots or "(none)", canonical=h.canonical, problem=problem)


def check_all(urls, workers=5):
    with cf.ThreadPoolExecutor(workers) as ex:
        return list(ex.map(check, urls))
