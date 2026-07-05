"""URL normalization, platform detection and dedup keys."""
from __future__ import annotations

import hashlib
import re
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

# Query params that are pure tracking noise — dropped before dedup/storage.
_TRACKING_PARAMS = re.compile(
    r"^(utm_|fbclid$|gclid$|igshid$|igsh$|si$|ref$|ref_src$|ref_url$|s$|t$|"
    r"spm$|cmpid$|mc_cid$|mc_eid$|_ga$|feature$)",
    re.IGNORECASE,
)

_HOST_ALIASES = {
    "www.x.com": "x.com",
    "twitter.com": "x.com",
    "www.twitter.com": "x.com",
    "mobile.twitter.com": "x.com",
    "m.youtube.com": "youtube.com",
    "www.youtube.com": "youtube.com",
    "youtu.be": "youtube.com",
    "www.reddit.com": "reddit.com",
    "old.reddit.com": "reddit.com",
    "m.reddit.com": "reddit.com",
    "www.instagram.com": "instagram.com",
    "www.tiktok.com": "tiktok.com",
    "vm.tiktok.com": "tiktok.com",
}


def normalize_url(url: str) -> str:
    """Canonical form: lowercase host, alias hosts, drop tracking params + fragment."""
    url = url.strip()
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url
    parts = urlsplit(url)
    host = parts.hostname or ""
    host = _HOST_ALIASES.get(host.lower(), host.lower())

    # youtu.be/<id> -> youtube.com/watch?v=<id>
    path = parts.path
    query_items = [(k, v) for k, v in parse_qsl(parts.query) if not _TRACKING_PARAMS.match(k)]
    if (parts.hostname or "").lower() == "youtu.be":
        vid = parts.path.lstrip("/")
        if vid:
            path = "/watch"
            query_items = [("v", vid)] + [(k, v) for k, v in query_items if k != "v"]

    path = path.rstrip("/") or "/"
    query = urlencode(sorted(query_items))
    return urlunsplit((parts.scheme.lower(), host, path, query, ""))


def detect_platform(url: str) -> str:
    host = (urlsplit(normalize_url(url)).hostname or "").lower()
    if host == "x.com":
        return "x"
    if host == "reddit.com":
        return "reddit"
    if host == "youtube.com":
        return "youtube"
    if host == "instagram.com":
        return "instagram"
    if host == "tiktok.com":
        return "tiktok"
    return "web"


def dedup_key(url: str) -> str:
    """Stable short key for dedup, derived from the normalized URL."""
    return hashlib.sha1(normalize_url(url).encode()).hexdigest()[:12]
