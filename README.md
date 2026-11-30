# Vault Capture

A small FastAPI service that takes a URL (from an iOS Share Sheet shortcut) and saves the content as a Markdown file in a git-backed folder you own.

Read-later apps keep your notes in someone else's database, and a bookmark rots when the tweet or reel is deleted. Vault Capture saves the content, not the link: the text, or the audio for later transcription, ends up as a plain file you can grep, diff and back up. It is the intake half of a personal knowledge pipeline; [vault-triage](https://github.com/Enrique-Omen/vault-triage) classifies what lands here.

## Quickstart

Needs Python 3 and git. It fetches the page from the internet; no API keys.

```bash
git clone https://github.com/Enrique-Omen/vault-capture && cd vault-capture
python3 -m venv venv && venv/bin/pip install -r requirements.txt
export VAULT_DIR=/tmp/vault MEDIA_DIR=/tmp/vault-media CAPTURE_SECRET=change-me
mkdir -p "$VAULT_DIR/inbox" && git init "$VAULT_DIR"
venv/bin/uvicorn app:app --host 127.0.0.1 --port 8850
```

In a second terminal:

```bash
curl -X POST http://127.0.0.1:8850/capture \
  -H "Authorization: Bearer change-me" -H "Content-Type: application/json" \
  -d '{"url":"https://en.wikipedia.org/wiki/Brier_score"}'
```

The response comes back at once and the extraction runs in the background. A few seconds later `/tmp/vault/inbox/` holds a file that starts like this (a real run, body shortened):

```
{"status":"capturing","file":"2026-11-30-en-wikipedia-org-wiki-brier-score-3371d4695d9e.md","platform":"web"}

---
url: https://en.wikipedia.org/wiki/Brier_score
key: 3371d4695d9e
platform: web
status: captured
title: Brier score
source: trafilatura
---

Brier score
The Brier score is a strictly proper scoring rule that measures the accuracy of probabilistic predictions. ...
```

Sending the same URL again returns `{"status": "duplicate", ...}`. To use it from a phone, put the port behind a tunnel with TLS and point an iOS Shortcut at `/capture` (see the end of this file).

**Status:** a personal tool that runs on one small server. The author reports it has processed 500+ items together with vault-triage; that figure is not measured in this repo. Tested here: URL normalization (5 unit tests) and one web article end to end. X, YouTube, Instagram and TikTok extraction depends on the platform not blocking the server and is not covered by tests.

## What it does

- Accepts a URL via a bearer-token-protected HTTP endpoint, built for an iOS Share
  Sheet shortcut as the front door.
- Normalizes the URL - canonical host (`x.com`, `youtube.com`, `reddit.com`,
  `instagram.com`, `tiktok.com`, ...), stripped tracking params, dedup key - so the
  same link shared twice doesn't create two captures.
- Detects the platform and routes to the right extraction strategy: X/Twitter
  syndication endpoint first, `trafilatura` for articles, `yt-dlp` for anything
  with media, falling back gracefully when a platform blocks text-only scraping.
- Downloads audio for video/voice content (capped at 15 minutes) so a downstream
  pipeline can transcribe it, and cleans up stale temp audio on startup.
- Writes each capture as a Markdown file with frontmatter (`platform`, `status`,
  `captured_at`, ...) into `vault/inbox/`, ready for triage.
- Runs behind a Tailscale Funnel, where TLS terminates before the app and every
  request looks local - so the bearer token, not IP-based rate limiting, is the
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
No database - captures are plain Markdown files in a git-tracked vault directory.

## From a phone

Expose the port through whatever tunnel/reverse-proxy you use (Tailscale Funnel,
Cloudflare Tunnel, nginx + TLS, ...), then point an iOS Shortcut at
`https://<YOUR_DOMAIN>/capture` with an `Authorization: Bearer <YOUR_BEARER_TOKEN>`
header and the shared URL as the body.

## Notes on scope

This repo only does capture and extraction. Classification, enrichment, and
notifications happen downstream in the companion
**[vault-triage](https://github.com/Enrique-Omen/vault-triage)** pipeline, which reads from the
same `vault/inbox/` directory this service writes to.
