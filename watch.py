"""Follows a submission, edit or removal on GitHub, so Mod Manager can say "listed!" (or why not) by itself.

Two signals, both read while the window waits:
- The list's commits feed (github.com/<list>/commits/main.atom). It isn't cached and isn't part of GitHub's
  API limit, so it's read every few seconds. When the bot saves a change it commits "Add Name (Owner/Repo) (#N)"
  (or Update/Remove), and the list is then loaded at exactly that commit, so it's never out of date.
- The issue itself, through GitHub's API, to catch the bot's "Couldn't list this mod: ..." reply. That API
  allows 60 calls an hour per IP without signing in, so it's only asked every 15 seconds, at most 30 times.
"""
import json
import re
import time
import urllib.error

from .index import USER_AGENT
from .submit import INDEX_REPO, parse_repo

API = f"https://api.github.com/repos/{INDEX_REPO}"
FEED = f"https://github.com/{INDEX_REPO}/commits/main.atom"
BOT = "github-actions[bot]"
INTERVAL_MS = 4000
API_EVERY_S = 15
API_MAX = 30
TIMEOUT_S = 15 * 60  # time to fill in the form, plus the bot's run
SLACK_S = 120  # clock difference between this PC and GitHub

WAITING, CHECKING, DONE, REJECTED = "waiting", "checking", "done", "rejected"


def default_get(url, etag=None, accept="application/vnd.github+json"):
    """GET url. Returns (status, etag, bytes); bytes is None for 304 Not Modified."""
    from .modpacks import tls
    headers = {"Accept": accept, "User-Agent": USER_AGENT}
    if etag:
        headers["If-None-Match"] = etag
    try:
        with tls.open_url(url, headers, 15) as r:
            return r.status, r.headers.get("ETag"), r.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return 304, etag, None
        raise


def _iso(text):
    try:
        return time.mktime(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except (TypeError, ValueError):
        return 0


def _issue_repo(body):
    m = re.search(r"### (?:Repository URL|Mod)\s+(\S+)", body or "")
    return parse_repo(m.group(1)) if m else None


def feed_commits(xml):
    """[(sha, message)] from the commits feed, newest first."""
    out = []
    for entry in (xml or "").split("<entry>")[1:]:
        sha = re.search(r"Grit::Commit/([0-9a-f]{40})", entry)
        title = re.search(r"<title>\s*(.*?)\s*</title>", entry, re.S)
        if sha and title:
            out.append((sha.group(1), title.group(1).replace("&amp;", "&").replace("&#39;", "'")
                        .replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">")))
    return out


class Watch:
    """One submission (label "submission") or removal (label "removal") for a repo, started at `since`."""

    def __init__(self, label, repo, since=None, get=None, clock=time.monotonic):
        self.label, self.repo = label, repo.lower()
        self.since = time.time() if since is None else since
        self._get = get or default_get
        self._clock = clock
        self._etags, self._cache = {}, {}
        self.known = None  # commits already in the feed when watching started
        self.sha = None  # the bot's commit, once it's there
        self.issue = None
        self.reason = None
        self.seen_comments = set()
        self.api_calls = 0
        self._last_api = None
        self.state = WAITING

    def _fetch(self, url, accept="application/vnd.github+json"):
        status, etag, data = self._get(url, self._etags.get(url), accept)
        if status != 304:
            self._etags[url] = etag
            self._cache[url] = data
        return self._cache.get(url)

    def _api(self, url):
        self.api_calls += 1
        data = self._fetch(url)
        return json.loads(data.decode("utf-8")) if data else None

    def _feed_done(self):
        """The bot's commit for this repo, if it has appeared since watching started."""
        data = self._fetch(FEED, "application/atom+xml")
        commits = feed_commits(data.decode("utf-8", "replace") if data else "")
        if self.known is None:
            self.known = {sha for sha, _ in commits}
            return None
        tag = f"({self.repo})"
        for sha, message in commits:
            if sha not in self.known and tag in message.lower():
                return sha
        return None

    def poll(self):
        """Returns (state, text). text is the bot's reason the first time a REJECTED reply is seen."""
        try:
            sha = self._feed_done()
        except Exception:
            sha = None  # the feed is only the fast path; the issue check below still runs
        if sha:
            self.sha, self.state = sha, DONE
            return DONE, None
        now = self._clock()
        if self.api_calls >= API_MAX or (self._last_api is not None and now - self._last_api < API_EVERY_S):
            return self.state, None
        self._last_api = now
        state, text = self._issue_state()
        self.state = state
        return state, text

    def _issue_state(self):
        issue = None
        url = f"{API}/issues?state=all&labels={self.label}&sort=created&direction=desc&per_page=10"
        for item in self._api(url) or []:
            if not isinstance(item, dict) or _iso(item.get("created_at")) < self.since - SLACK_S:
                continue
            repo = _issue_repo(item.get("body"))
            if repo and repo.lower() == self.repo:
                issue = item
                break
        if issue is None:
            return WAITING, None
        self.issue = issue
        if issue.get("state") == "closed":
            return DONE, None
        if not issue.get("comments"):
            return CHECKING, None
        for c in reversed(self._api(issue["comments_url"]) or []):
            if (c.get("user") or {}).get("login") != BOT:
                continue
            body = str(c.get("body") or "")
            if body.startswith("Couldn't"):
                if _iso(c.get("created_at")) < _iso(issue.get("updated_at")) - 5:
                    break  # an older reply; the issue was edited since, so the bot is checking again
                self.reason = body.split(": ", 1)[-1].replace(" Edit the issue to try again.", "").strip()
                new = c.get("id") not in self.seen_comments
                self.seen_comments.add(c.get("id"))
                return REJECTED, self.reason if new else None
            break
        return CHECKING, None
