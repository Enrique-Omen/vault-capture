"""Share-to-Vault capture service.

Security model (Correction 1): behind Tailscale Funnel, TLS terminates at
127.0.0.1, so we never see real client IPs — every request looks local.
Therefore the bearer token is the ONLY real protection, and rate limiting is
GLOBAL, not per-IP.
"""
from __future__ import annotations

import os
import re
import secrets
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException
from pydantic import BaseModel
from slugify import slugify

import extractors
from url_utils import dedup_key, detect_platform, normalize_url

VAULT_DIR = Path(os.environ.get("VAULT_DIR", "/opt/vault"))
INBOX = VAULT_DIR / "inbox"
PROCESSED = VAULT_DIR / "processed"
MEDIA_DIR = Path(os.environ.get("MEDIA_DIR", "/opt/vault-capture/media/audio"))
SECRET = os.environ.get("CAPTURE_SECRET", "")

RATE_LIMIT_PER_MIN = 10          # GLOBAL, not per-IP (Correction 1)
ZOMBIE_AGE_SECONDS = 600         # capturing > 10 min == crashed mid-extraction
STALE_AUDIO_SECONDS = 48 * 3600


# --------------------------------------------------------------------------- #
# Lifespan: clean stale temp audio on startup (Correction 4: lifespan handler)
# --------------------------------------------------------------------------- #
@asynccontextmanager
async def lifespan(app: FastAPI):
    cutoff = time.time() - STALE_AUDIO_SECONDS
    if MEDIA_DIR.exists():
        for f in MEDIA_DIR.glob("*"):
            try:
                if f.is_file() and f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass
    yield


app = FastAPI(lifespan=lifespan)


# --------------------------------------------------------------------------- #
# Global rate limiter (fixed 1-minute window)
# --------------------------------------------------------------------------- #
_rl_lock = threading.Lock()
_rl_window = -1
_rl_count = 0


def _allow_request() -> bool:
    global _rl_window, _rl_count
    now = int(time.time() // 60)
    with _rl_lock:
        if now != _rl_window:
            _rl_window, _rl_count = now, 0
        if _rl_count >= RATE_LIMIT_PER_MIN:
            return False
        _rl_count += 1
        return True


def _check_auth(authorization: str | None) -> None:
    if not SECRET:
        raise HTTPException(500, "service misconfigured: no CAPTURE_SECRET")
    expected = f"Bearer {SECRET}"
    if not authorization or not secrets.compare_digest(authorization, expected):
        raise HTTPException(401, "unauthorized")


# --------------------------------------------------------------------------- #
# Frontmatter + git helpers
# --------------------------------------------------------------------------- #
def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _git_commit(message: str) -> None:
    """Commit the vault repo as `vault`. Identity passed inline so it never
    depends on $HOME being set (Correction 3)."""
    subprocess.run(["git", "-C", str(VAULT_DIR), "add", "-A"], check=False)
    subprocess.run(
        ["git", "-C", str(VAULT_DIR),
         "-c", "user.name=Vault Capture", "-c", "user.email=vault@asuka-vps.local",
         "commit", "-q", "-m", message],
        check=False,
    )


def _write_md(path: Path, meta: dict, body: str) -> None:
    lines = ["---"]
    for k, v in meta.items():
        if v is None:
            continue
        s = str(v).replace("\n", " ")
        lines.append(f"{k}: {s}")
    lines.append("---")
    lines.append("")
    lines.append(body or "")
    path.write_text("\n".join(lines), encoding="utf-8")


def _parse_frontmatter(path: Path) -> dict:
    meta: dict = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return meta
    m = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
    if not m:
        return meta
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta


def _find_existing(key: str) -> Path | None:
    for folder in (INBOX, PROCESSED):
        for f in folder.glob("*.md"):
            if _parse_frontmatter(f).get("key") == key:
                return f
    return None


# --------------------------------------------------------------------------- #
# Background extraction
# --------------------------------------------------------------------------- #
def _run_extraction(path: Path) -> None:
    meta = _parse_frontmatter(path)
    url, platform, key = meta.get("url", ""), meta.get("platform", "web"), meta.get("key", "")
    try:
        result = extractors.extract(url, platform, MEDIA_DIR, key)
    except Exception as e:
        result = {"title": meta.get("title", ""), "text": "",
                  "status": "extraction_failed", "meta": {"error": f"unhandled: {e}"}}

    meta["status"] = result["status"]
    if result.get("title"):
        meta["title"] = result["title"]
    if result.get("audio_path"):
        meta["audio_path"] = result["audio_path"]
    if result.get("meta", {}).get("error"):
        meta["error"] = result["meta"]["error"]
    if result.get("meta", {}).get("source"):
        meta["source"] = result["meta"]["source"]
    meta["extracted_at"] = _now_iso()

    _write_md(path, meta, result.get("text", ""))
    _git_commit(f"{result['status']}: {path.name}")


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #
class CaptureIn(BaseModel):
    url: str
    note: str | None = None


@app.get("/health")
def health():
    return {"ok": True, "vault": str(VAULT_DIR)}


@app.post("/capture")
def capture(body: CaptureIn, background: BackgroundTasks, authorization: str | None = Header(None)):
    _check_auth(authorization)
    if not _allow_request():
        raise HTTPException(429, "rate limit (global)")

    raw = body.url.strip()
    if not raw:
        raise HTTPException(400, "missing url")
    norm = normalize_url(raw)
    key = dedup_key(raw)
    platform = detect_platform(raw)

    existing = _find_existing(key)
    if existing:
        return {"status": "duplicate", "file": existing.name}

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    slug = slugify(norm.split("//", 1)[-1])[:60] or "capture"
    fname = f"{ts}-{slug}-{key}.md"
    path = INBOX / fname

    meta = {
        "url": raw, "normalized_url": norm, "key": key, "platform": platform,
        "status": "capturing", "captured_at": _now_iso(),
    }
    if body.note:
        meta["note"] = body.note
    _write_md(path, meta, "")
    _git_commit(f"capturing: {fname}")

    background.add_task(_run_extraction, path)
    return {"status": "capturing", "file": fname, "platform": platform}


@app.post("/retry")
def retry(authorization: str | None = Header(None)):
    _check_auth(authorization)
    retried = []
    now = time.time()
    for f in INBOX.glob("*.md"):
        meta = _parse_frontmatter(f)
        status = meta.get("status")
        if status == "extraction_failed" or (
            status == "capturing" and (now - f.stat().st_mtime) > ZOMBIE_AGE_SECONDS
        ):
            _run_extraction(f)
            retried.append(f.name)
    return {"retried": retried}
