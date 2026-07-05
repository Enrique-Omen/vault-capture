# Vault Capture

**Share a link from your phone. Get clean Markdown in your knowledge vault.**

Vault Capture is the ingestion side of a personal knowledge pipeline: an iOS Share
Sheet shortcut posts a URL to a small FastAPI service on your own server, which
detects the platform, pulls the real content (text, caption, or audio for later
transcription), and writes a normalized Markdown file into a git-backed vault —
ready for a downstream enrichment pipeline to pick up.

## What it does

- Accepts a URL via a bearer-token-protected HTTP endpoint, built for an iOS Share
  Sheet shortcut as the front door.
- Normalizes the URL — canonical host (`x.com`, `youtube.com`, `reddit.com`,
  `instagram.com`, `tiktok.com`, ...), stripped tracking params, dedup key — so the
  same link shared twice doesn't create two captures.
- Detects the platform and routes to the right extraction strategy: X/Twitter
  syndication endpoint first, `trafilatura` for articles, `yt-dlp` for anything
  with media, falling back gracefully when a platform blocks text-only scraping.
- Downloads audio for video/voice content (capped at 15 minutes) so a downstream
  pipeline can transcribe it, and cleans up stale temp audio on startup.
- Writes each capture as a Markdown file with frontmatter (`platform`, `status`,
  `captured_at`, ...) into `vault/inbox/`, ready for triage.
- Runs behind a Tailscale Funnel, where TLS terminates before the app and every
  request looks local — so the bearer token, not IP-based rate limiting, is the
  real access boundary (rate limiting here is global, by design).

## Architecture

```
iOS Share Sheet
      |
      v  HTTPS (Tailscale Funnel)
FastAPI endpoint (app.py)
      |
      v
url_utils.py  -->  normalize + detect platform + dedup key
      |
      v
extractors.py -->  X syndication / trafilatura / yt-dlp
      |
      v
vault/inbox/<slug>.md  (+ audio in media/ if applicable)
      |
      v
   [ vault-triage ]  <- companion repo: classification & enrichment
```

## Stack

Python 3, FastAPI + Uvicorn, `yt-dlp`, `trafilatura`, `python-slugify`, `httpx`.
No database — captures are plain Markdown files in a git-tracked vault directory.

## Quick start

```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt

export VAULT_DIR=/path/to/your/vault
export MEDIA_DIR=/path/to/audio/cache
export CAPTURE_SECRET=<YOUR_BEARER_TOKEN>

venv/bin/uvicorn app:app --host 127.0.0.1 --port 8850
```

Expose the port through whatever tunnel/reverse-proxy you use (Tailscale Funnel,
Cloudflare Tunnel, nginx + TLS, ...), then point an iOS Shortcut at
`https://<YOUR_DOMAIN>/capture` with an `Authorization: Bearer <YOUR_BEARER_TOKEN>`
header and the shared URL as the body.

## Notes on scope

This repo only does capture and extraction. Classification, enrichment, and
notifications happen downstream in the companion **vault-triage** pipeline, which
reads from the same `vault/inbox/` directory this service writes to.

---
Built with Claude Code.
