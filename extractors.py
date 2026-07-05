"""Per-platform content extraction.

Returns a dict: {title, text, status, audio_path?, meta}
status is one of: captured | needs_transcription | extraction_failed

Reality check (kept deliberately simple): yt-dlp pulls text reliably only when a
post has media. Text-only X threads usually fall back, that's expected — we lean
on X syndication first and yt-dlp after, and don't over-engineer it.
"""
from __future__ import annotations

import math
import os
import re
import socket
import time
from pathlib import Path

import httpx

MAX_AUDIO_SECONDS = 15 * 60  # don't pull audio for videos longer than 15 min
REDDIT_USER_AGENT = "VaultCapture/1.0 (personal knowledge pipeline; +https://github.com)"
REDDIT_REQUEST_DELAY = 2.0
_HTTP_TIMEOUT = 20.0


# --------------------------------------------------------------------------- #
# X / Twitter syndication
# --------------------------------------------------------------------------- #
def _to_base36(n: float) -> str:
    """Mimic JS Number.prototype.toString(36) for a positive float."""
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    int_part = int(n)
    frac = n - int_part
    if int_part == 0:
        s = "0"
    else:
        s, ip = "", int_part
        while ip > 0:
            s = digits[ip % 36] + s
            ip //= 36
    out = s
    if frac > 0:
        out += "."
        for _ in range(20):
            frac *= 36
            d = int(frac)
            out += digits[d]
            frac -= d
            if frac <= 0:
                break
    return out


def syndication_token(tweet_id: str) -> str:
    """Deterministic token X expects on the syndication endpoint.

    ISOLATED ON PURPOSE: X changes this algorithm without notice. If syndication
    starts 404ing, this is the first place to update. Mirrors the known JS:
        ((id / 1e15) * Math.PI).toString(36).replace(/(0+|\\.)/g, '')
    """
    n = (int(tweet_id) / 1e15) * math.pi
    return re.sub(r"(0+|\.)", "", _to_base36(n))


def _draftjs_to_md(content: dict) -> str:
    """X Article body (Draft.js content_state) -> markdown. Best-effort: unknown
    block types degrade to plain paragraphs, atomic (media) blocks are dropped."""
    out = []
    for b in (content or {}).get("blocks") or []:
        txt = (b.get("text") or "").strip()
        btype = b.get("type") or "unstyled"
        if btype == "atomic":
            continue
        if not txt:
            continue
        if btype == "header-one":
            out.append(f"# {txt}")
        elif btype == "header-two":
            out.append(f"## {txt}")
        elif btype == "header-three":
            out.append(f"### {txt}")
        elif btype == "unordered-list-item":
            out.append(f"- {txt}")
        elif btype == "ordered-list-item":
            out.append(f"1. {txt}")
        elif btype == "blockquote":
            out.append(f"> {txt}")
        elif btype == "code-block":
            out.append(f"```\n{txt}\n```")
        else:
            out.append(txt)
    return "\n\n".join(out).strip()


def _x_media_urls(tw: dict) -> list[str]:
    """Image/video-thumbnail URLs from a fxtwitter tweet/article, so the visuals
    survive in the .md (clickable) and can be read on-demand. No API/vision call."""
    urls, seen = [], set()
    def add(u):
        if u and u not in seen:
            seen.add(u); urls.append(u)
    for x in ((tw.get("media") or {}).get("all") or []):
        add(x.get("url"))
    for e in ((tw.get("article") or {}).get("media_entities") or []):
        mi = e.get("media_info") or {}
        add(mi.get("original_img_url") or mi.get("media_url_https"))
    return urls


def _media_section(urls: list[str]) -> str:
    if not urls:
        return ""
    return "\n\n## Imágenes\n" + "\n".join(f"- {u}" for u in urls)


def _fxtweet(tweet_id: str) -> tuple[str, str, dict | None, list[str]]:
    """Full tweet text via FixTweet/vxtwitter (open-source, no login). Unlike the
    syndication endpoint these return the COMPLETE note_tweet body AND the real
    outbound URLs inline (not truncated, not hidden behind t.co) — this is how we
    'sacar toda la info' from long X threads. For X Articles (long-form), the full
    body comes back under article.content (Draft.js) with NO login required.
    Returns (text, author, article, media) — article is {'title','md'} or None,
    media is a list of image/video URLs."""
    for base in ("https://api.fxtwitter.com/i/status/",
                 "https://api.vxtwitter.com/i/status/"):
        try:
            r = httpx.get(base + tweet_id, timeout=_HTTP_TIMEOUT,
                          headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True)
            r.raise_for_status()
            d = r.json()
            tw = d.get("tweet") or d
            text = tw.get("text") or tw.get("full_text") or ""
            author = ((tw.get("author") or {}).get("screen_name")
                      or tw.get("user_screen_name") or "unknown")
            article = None
            art = tw.get("article") or {}
            md = _draftjs_to_md(art.get("content") or {})
            if md:
                article = {"title": (art.get("title") or "").strip(), "md": md}
            if text or article:
                return text, author, article, _x_media_urls(tw)
        except Exception:
            continue
    return "", "", None, []


def _syndication(tweet_id: str) -> tuple[str, str]:
    """Reliable fallback: deterministic-token syndication endpoint (truncates long
    note_tweets, but always available). Returns (text, author) or ('','')."""
    token = syndication_token(tweet_id)
    api = f"https://cdn.syndication.twimg.com/tweet-result?id={tweet_id}&token={token}&lang=en"
    try:
        r = httpx.get(api, timeout=_HTTP_TIMEOUT, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        data = r.json()
        text = data.get("text", "")
        if not text:
            return "", ""
        user = data.get("user", {}) or {}
        return text, (user.get("screen_name") or user.get("name") or "unknown")
    except Exception:
        return "", ""


def _extract_x(url: str) -> dict:
    m = re.search(r"/status/(\d+)", url)
    if not m:
        return _extract_with_ytdlp(url)
    tweet_id = m.group(1)

    text, author, article, media = _fxtweet(tweet_id)  # full thread/article + links + media
    source = "fxtweet"
    if not text and not article:
        text, author = _syndication(tweet_id)   # fallback: truncated but reliable
        source = "syndication"
    if not text and not article:
        return _extract_with_ytdlp(url)          # last resort (media tweets)

    if article:                                  # long-form X Article: full body
        body = article["md"]
        body += _link_section(article["md"] + " " + text)
        body += _media_section(media)
        return {
            "title": article["title"] or f"X article by @{author}",
            "text": body,
            "status": "captured",
            "meta": {"author": author, "source": "fxtweet-article"},
        }

    text += _link_section(text)
    text += _media_section(media)
    return {
        "title": f"X post by @{author}",
        "text": text,
        "status": "captured",
        "meta": {"author": author, "source": source},
    }


# --------------------------------------------------------------------------- #
# Outbound link resolution (X)
#
# The signal in most X posts is the LINKED tool/repo, not the tweet text. With
# FixTweet giving the COMPLETE note_tweet body, the real URLs now appear inline
# in the text, so we just scan the text for links (resolving any bare t.co from
# the syndication fallback). Self-referential media links (the tweet's own
# photo/video) are dropped. For GitHub repos we pull the README so the real
# content lands in the vault. All best-effort: any failure yields fewer/no links.
# --------------------------------------------------------------------------- #
_SELF_LINK = re.compile(r"https?://(?:twitter|x)\.com/[^/]+/status/\d+", re.IGNORECASE)
_GITHUB_REPO = re.compile(r"https?://github\.com/([^/\s]+)/([^/\s#?]+)", re.IGNORECASE)


def _resolve_tco(tco: str) -> str:
    try:
        r = httpx.head(tco, follow_redirects=True, timeout=_HTTP_TIMEOUT,
                       headers={"User-Agent": "Mozilla/5.0"})
        return str(r.url)
    except Exception:
        return ""


def _links_from_text(text: str) -> list[str]:
    """External links found in the tweet text. FixTweet inlines real URLs, so most
    need no resolution; bare t.co (from the syndication fallback) are resolved.
    Self-referential media links (the tweet's own photo/video) are dropped."""
    seen, links = set(), []
    for raw in re.findall(r"https?://[^\s)]+", text):
        u = raw.rstrip(".,);]")
        if "t.co/" in u:
            u = _resolve_tco(u)
        if not u or u in seen or "t.co/" in u or _SELF_LINK.match(u):
            continue
        seen.add(u)
        links.append(u)
    return links


def _github_readme(url: str) -> tuple[str, str] | None:
    m = _GITHUB_REPO.match(url)
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    if repo.endswith(".git"):
        repo = repo[:-4]
    slug = f"{owner}/{repo}"
    for branch in ("main", "master"):
        for fname in ("README.md", "readme.md", "README.rst", "README"):
            raw = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{fname}"
            try:
                r = httpx.get(raw, timeout=_HTTP_TIMEOUT, headers={"User-Agent": "Mozilla/5.0"})
                if r.status_code == 200 and r.text.strip():
                    return slug, r.text
            except Exception:
                pass
    return None


def _link_section(text: str) -> str:
    """Build the markdown appended to an X capture: a links list plus, for the
    first GitHub repo found, its README. Returns '' when there is nothing."""
    links = _links_from_text(text)
    if not links:
        return ""
    out = "\n\n## Enlaces\n" + "\n".join(f"- {u}" for u in links)
    for u in links:
        gh = _github_readme(u)
        if gh:
            slug, readme = gh
            out += f"\n\n## Repo: {slug}\n\n{readme[:4000].strip()}"
            break  # one README is plenty of context
    return out


# --------------------------------------------------------------------------- #
# Reddit
# --------------------------------------------------------------------------- #
def _extract_reddit(url: str) -> dict:
    time.sleep(REDDIT_REQUEST_DELAY)
    json_url = url.rstrip("/") + ".json"
    try:
        r = httpx.get(
            json_url, timeout=_HTTP_TIMEOUT,
            headers={"User-Agent": REDDIT_USER_AGENT}, follow_redirects=True,
        )
        r.raise_for_status()
        data = r.json()
        post = data[0]["data"]["children"][0]["data"]
        title = post.get("title", "Reddit post")
        body = post.get("selftext", "") or post.get("url", "")
        return {
            "title": title,
            "text": body,
            "status": "captured",
            "meta": {"subreddit": post.get("subreddit"), "source": "reddit-json"},
        }
    except Exception as e:
        return {"title": "", "text": "", "status": "extraction_failed",
                "meta": {"error": f"reddit: {e}"}}


# --------------------------------------------------------------------------- #
# yt-dlp based (YouTube / Instagram / TikTok / X-with-media fallback)
# --------------------------------------------------------------------------- #
def _cookie_opts() -> dict:
    """Pass a Netscape cookies.txt to yt-dlp when IG_COOKIES_FILE points at one.

    Instagram (and increasingly TikTok) refuse anonymous yt-dlp requests with
    "login required / rate-limit reached". A logged-in session cookies file is
    the fix yt-dlp itself recommends. Optional on purpose: if the env var is
    unset or the file is missing, we behave exactly as before (anonymous), so
    X/YouTube/Reddit are unaffected and nothing breaks when there are no cookies.
    """
    path = os.environ.get("IG_COOKIES_FILE", "")
    if path and Path(path).is_file():
        return {"cookiefile": path}
    return {}


def _proxy_opts() -> dict:
    """Route yt-dlp through a residential SOCKS proxy ONLY while one is live — the
    user brings up an `ssh -R 1080 …` reverse tunnel from a home machine during a
    catch-up sync, so yt-dlp exits via a residential IP that IG/YouTube don't block.
    Tunnel down -> go direct (captions still save, audio just waits). No-op unless
    VAULT_PROXY is set AND the port actually answers, so nothing breaks when it's off."""
    proxy = os.environ.get("VAULT_PROXY", "")
    if not proxy:
        return {}
    host, _, port = proxy.split("://", 1)[-1].partition(":")
    try:
        with socket.create_connection((host or "127.0.0.1", int(port or "1080")), timeout=1):
            return {"proxy": proxy}
    except Exception:
        return {}


def _ydl_info(url: str) -> dict:
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True,
            "noplaylist": True, "extract_flat": False, **_cookie_opts(), **_proxy_opts()}
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)


def _has_audio(info: dict) -> bool:
    """True if the source exposes any real audio stream. Guards against IG/login
    fallbacks that serve a thumbnail/storyboard with no audio, which would make
    ffprobe fail on extraction ('unable to obtain file audio codec')."""
    if (info.get("acodec") or "none") != "none":
        return True
    return any((f.get("acodec") or "none") != "none"
               for f in (info.get("formats") or []))


def _download_audio(url: str, media_dir: Path, key: str) -> str:
    import yt_dlp
    out = str(media_dir / f"{key}.%(ext)s")
    opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "format": "bestaudio/best", "outtmpl": out,
        # Re-encode to mp3 (libmp3lame) instead of copying to m4a: the copy path
        # fails on non-AAC sources, the re-encode always yields a clean,
        # Whisper-friendly file.
        "postprocessors": [{"key": "FFmpegExtractAudio",
                            "preferredcodec": "mp3", "preferredquality": "5"}],
        **_cookie_opts(), **_proxy_opts(),
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    produced = sorted(media_dir.glob(f"{key}.*"),
                      key=lambda p: 0 if p.suffix == ".mp3" else 1)
    return str(produced[0]) if produced else ""


def _extract_with_ytdlp(url: str, media_dir: Path | None = None, key: str = "") -> dict:
    try:
        info = _ydl_info(url)
    except Exception as e:
        return {"title": "", "text": "", "status": "extraction_failed",
                "meta": {"error": f"ytdlp: {e}"}}

    title = info.get("title") or info.get("fulltitle") or "Untitled"
    description = info.get("description") or ""
    duration = info.get("duration") or 0

    # Prefer existing subtitles/captions as text.
    subs_text = _grab_subtitles(info)
    if subs_text:
        return {"title": title, "text": subs_text, "status": "captured",
                "meta": {"source": "ytdlp-subs", "duration": duration}}

    # No captions: try audio for transcription (short videos with a real audio track).
    audio_err = ""
    if media_dir is not None and 0 < duration <= MAX_AUDIO_SECONDS and _has_audio(info):
        try:
            audio = _download_audio(url, media_dir, key)
            if audio:
                return {"title": title, "text": description, "status": "needs_transcription",
                        "audio_path": audio, "meta": {"source": "ytdlp-audio", "duration": duration}}
        except Exception as e:
            audio_err = str(e)  # login wall / no audio / codec — keep the caption below

    # Audio unavailable or failed: NEVER throw away the caption. Only fail when there
    # is genuinely no text to keep.
    if not description and (not title or title == "Untitled"):
        return {"title": "", "text": "", "status": "extraction_failed",
                "meta": {"error": f"audio: {audio_err}" if audio_err else "no text/audio/captions",
                         "duration": duration}}
    text = description or f"(media, {duration}s, no captions)"
    meta = {"source": "ytdlp-meta", "duration": duration}
    if audio_err:
        meta["audio_error"] = audio_err[:200]
    return {"title": title, "text": text, "status": "captured", "meta": meta}


def _grab_subtitles(info: dict) -> str:
    subs = info.get("subtitles") or {}
    autos = info.get("automatic_captions") or {}
    track = None
    langs = ("en", "en-US", "en-GB", "es", "es-ES", "es-419", "es-US")
    for pool in (subs, autos):           # manual subs win over auto-captions
        for lang in langs:
            if lang in pool:
                track = pool[lang]
                break
        if track:
            break
    if not track:                        # fallback: any track we can get
        for pool in (subs, autos):
            if pool:
                track = next(iter(pool.values()))
                break
    if not track:
        return ""
    url = None
    for fmt in track:
        if fmt.get("ext") in ("vtt", "srv1", "json3", "ttml"):
            url = fmt.get("url")
            if url:
                break
    if not url:
        return ""
    try:
        r = httpx.get(url, timeout=_HTTP_TIMEOUT)
        r.raise_for_status()
        return _strip_vtt(r.text)
    except Exception:
        return ""


def _strip_vtt(raw: str) -> str:
    lines = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s == "WEBVTT" or "-->" in s or s.isdigit():
            continue
        s = re.sub(r"<[^>]+>", "", s)
        if s and (not lines or lines[-1] != s):
            lines.append(s)
    return " ".join(lines)


# --------------------------------------------------------------------------- #
# Generic web
# --------------------------------------------------------------------------- #
def _extract_web(url: str) -> dict:
    try:
        import trafilatura
        downloaded = trafilatura.fetch_url(url)
        if not downloaded:
            return {"title": "", "text": "", "status": "extraction_failed",
                    "meta": {"error": "web: fetch returned nothing"}}
        text = trafilatura.extract(downloaded, include_comments=False, include_tables=False)
        if not text:
            return {"title": "", "text": "", "status": "extraction_failed",
                    "meta": {"error": "web: extraction empty"}}
        meta = trafilatura.extract_metadata(downloaded)
        title = (meta.title if meta else None) or url
        return {"title": title, "text": text, "status": "captured",
                "meta": {"source": "trafilatura"}}
    except Exception as e:
        return {"title": "", "text": "", "status": "extraction_failed",
                "meta": {"error": f"web: {e}"}}


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #
def extract(url: str, platform: str, media_dir: Path, key: str) -> dict:
    if platform == "x":
        return _extract_x(url)
    if platform == "reddit":
        return _extract_reddit(url)
    if platform in ("youtube", "instagram", "tiktok"):
        return _extract_with_ytdlp(url, media_dir=media_dir, key=key)
    return _extract_web(url)
