"""The community mod list: download it, keep a saved copy, and search it."""
import json
import os
import re
from dataclasses import dataclass, field

INDEX_REPO = "Cheeto35/ATTModIndex"
INDEX_URL = f"https://raw.githubusercontent.com/{INDEX_REPO}/main/mods.json"
# raw.githubusercontent keeps each file for up to 5 minutes per server, so "main" can be stale for a while.
# Reading the file at the newest commit never is; that lookup costs 1 of GitHub's 60 API calls/hour per IP.
COMMIT_URL = f"https://api.github.com/repos/{INDEX_REPO}/commits/main"
RAW_AT = "https://raw.githubusercontent.com/" + INDEX_REPO + "/{sha}/mods.json"
# Pictures live in the list's repo under a name that includes their hash, so "main" is never stale for them.
IMAGE_BASE = f"https://raw.githubusercontent.com/{INDEX_REPO}/main/"
USER_AGENT = "CheetosModManager/1.2"
SIDES = ("client", "server", "both")
# The tags everyone picks from (same list as the bot's DEFAULT_TAGS), shown as filters in this order.
DEFAULT_TAGS = ("gameplay", "combat", "crafting", "building", "items", "creatures", "quality of life", "visual",
                "server tools", "library")
SORTS = {"name": "Name", "new": "Newest", "updated": "Recently updated"}
_IMAGE_RE = re.compile(r"images/[a-z0-9-]+\.png")

NOTE_STALE = "Couldn't refresh the mod list; showing the saved copy."
NOTE_NONE = "Couldn't load the mod list. Check your internet connection."


@dataclass
class Mod:
    id: str
    name: str
    repo: str
    author: str = ""
    description: str = ""
    side: str = "both"
    tags: list = field(default_factory=list)
    latest_tag: str | None = None
    assets: list = field(default_factory=list)
    unavailable: bool = False
    submitted_by: str = ""
    added: str = ""
    published: str = ""
    image: str = ""
    warnings: list = field(default_factory=list)  # [{"text", "files"}] from the list's safety check
    notes: list = field(default_factory=list)
    checked: bool = False  # the safety check has looked at this release

    @property
    def image_url(self):
        return image_source(self.image) if self.image else None


def data_dir():
    """The launcher's data folder (where it keeps its own settings)."""
    try:
        from tavern_shared.paths import _tavern_data_dir
        return _tavern_data_dir()
    except Exception:
        return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "TheModdingTavern")


def _parse_one(e):
    if not isinstance(e, dict):
        return None
    try:
        id_, name, repo, side = (e[k] for k in ("id", "name", "repo", "side"))
    except KeyError:
        return None
    if not all(isinstance(v, str) and v for v in (id_, name, repo)) or side not in SIDES:
        return None
    latest = e.get("latest") if isinstance(e.get("latest"), dict) else {}
    assets = [a for a in latest.get("assets") or [] if isinstance(a, dict) and a.get("name") and a.get("url")]
    tags = [str(t).lower() for t in e.get("tags") or [] if isinstance(t, (str, int))]
    scan = e.get("scan") if isinstance(e.get("scan"), dict) else {}
    image = str(e.get("image") or "")
    # Results for an older release don't describe this one, so they're only shown for the release they checked.
    checked = bool(scan) and bool(latest.get("tag")) and scan.get("tag") == latest.get("tag")
    return Mod(id=id_, name=name, repo=repo, author=str(e.get("author") or repo.split("/")[0]),
               description=str(e.get("description") or ""), side=side, tags=tags,
               latest_tag=latest.get("tag") or None, assets=assets, unavailable=bool(e.get("unavailable")),
               submitted_by=str(e.get("submitted_by") or ""), added=str(e.get("added") or ""),
               published=str(latest.get("published") or ""), image=image if _IMAGE_RE.fullmatch(image) else "",
               checked=checked, warnings=_findings(scan.get("warnings")) if checked else [],
               notes=_findings(scan.get("notes")) if checked else [])


def _findings(items):
    out = []
    for x in items or []:
        if isinstance(x, dict) and isinstance(x.get("text"), str):
            files = [str(f) for f in x.get("files") or [] if isinstance(f, str)]
            out.append({"text": x["text"][:200], "files": files[:10]})
    return out[:20]


def image_source(path):
    """Where a listed picture comes from: the list's repo, or next to a local list file (for testing)."""
    src = os.environ.get("MOD_MANAGER_INDEX")
    if src and not src.lower().startswith(("http://", "https://")):
        return os.path.join(os.path.dirname(os.path.abspath(src)), *path.split("/"))
    return IMAGE_BASE + path


def tag_label(tag):
    return tag[:1].upper() + tag[1:]


def tags_in_use(mods):
    """Filter chips: every default tag, then other tags people used, most used first."""
    counts = {}
    for m in mods:
        for t in m.tags:
            counts[t] = counts.get(t, 0) + 1
    extra = sorted((t for t in counts if t not in DEFAULT_TAGS), key=lambda t: (-counts[t], t))
    return list(DEFAULT_TAGS) + extra, counts


def parse_index(data):
    if not isinstance(data, list):
        return []
    return [m for m in map(_parse_one, data) if m is not None]


def search(mods, text="", side="all", tags=(), sort="name"):
    """Mods matching every word (in the name, description, author, repo or tags), the side, and every chosen tag.
    "tag:combat" in the text works as a tag filter too."""
    words, wanted = [], [t.lower() for t in tags]
    for w in text.lower().split():
        if w.startswith("tag:") and len(w) > 4:
            wanted.append(w[4:].replace("_", " "))
        else:
            words.append(w)
    out = []
    for m in mods:
        if side in ("client", "server") and m.side not in (side, "both"):
            continue
        if any(t not in m.tags for t in wanted):
            continue
        hay = " ".join([m.name, m.description, m.author, m.repo] + m.tags).lower()
        if all(w in hay for w in words):
            out.append(m)
    out.sort(key=lambda m: m.name.lower())
    if sort == "new":
        out.sort(key=lambda m: m.added, reverse=True)
    elif sort == "updated":
        out.sort(key=lambda m: m.published, reverse=True)
    return out


def _default_fetch():
    src = os.environ.get("MOD_MANAGER_INDEX") or INDEX_URL
    if not src.lower().startswith(("http://", "https://")):
        with open(src, "r", encoding="utf-8") as f:
            return f.read()
    from .modpacks import tls
    headers = {"User-Agent": USER_AGENT, "Cache-Control": "no-cache"}
    if src == INDEX_URL:
        sha = _newest_commit(tls)
        if sha:
            try:
                return tls.fetch(RAW_AT.format(sha=sha), 8 * 1024 * 1024, headers, 15)[1].decode("utf-8")
            except Exception:
                pass
    _, data = tls.fetch(src, 8 * 1024 * 1024, headers, 15)
    return data.decode("utf-8")


def load_at(sha, cache_path=None):
    """The list as of one commit (the bot's, right after it saved a change), so it's never a stale copy.
    Falls back to the normal load when testing against a local list."""
    if os.environ.get("MOD_MANAGER_INDEX") or not re.fullmatch(r"[0-9a-f]{40}", sha or ""):
        return load_index(cache_path=cache_path)

    def fetch():
        from .modpacks import tls
        headers = {"User-Agent": USER_AGENT}
        return tls.fetch(RAW_AT.format(sha=sha), 8 * 1024 * 1024, headers, 15)[1].decode("utf-8")
    return load_index(fetch=fetch, cache_path=cache_path)


def _newest_commit(tls):
    try:
        _, data = tls.fetch(COMMIT_URL, 4096, {"User-Agent": USER_AGENT, "Accept": "application/vnd.github.sha"}, 10)
    except Exception:
        return None
    sha = data.decode("ascii", "replace").strip()
    return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else None


def default_cache_path():
    return os.path.join(data_dir(), "mod_manager_index_cache.json")


def _read_cache(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    return data if isinstance(data, list) else None


def _write_cache(path, data):
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        pass


def load_index(fetch=None, cache_path=None):
    """Returns (mods, note). note is None when the fresh list loaded."""
    fetch = fetch or _default_fetch
    cache_path = cache_path or default_cache_path()
    try:
        data = json.loads(fetch())
        if not isinstance(data, list):
            raise ValueError("index is not a list")
    except Exception:
        cached = _read_cache(cache_path)
        if cached is None:
            return [], NOTE_NONE
        return parse_index(cached), NOTE_STALE
    _write_cache(cache_path, data)
    return parse_index(data), None
