# Vault Capture

**Share a link from your phone. Get clean Markdown in your knowledge vault.**

<p>
  <img alt="Python" src="https://img.shields.io/badge/Python-3-3776ab?style=flat-square&logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-uvicorn-009688?style=flat-square&logo=fastapi&logoColor=white">
  <img alt="Self-hosted" src="https://img.shields.io/badge/self--hosted-single_VPS-4a5568?style=flat-square&logo=linux&logoColor=white">
  <img alt="Storage" src="https://img.shields.io/badge/storage-git_+_Markdown-2f855a?style=flat-square&logo=markdown&logoColor=white">
  <img alt="License" src="https://img.shields.io/badge/license-MIT-4a5568?style=flat-square">
</p>

Vault Capture is the ingestion side of a personal knowledge pipeline: an iOS Share
Sheet shortcut posts a URL to a small FastAPI service on your own server, which
detects the platform, pulls the real content (text, caption, or audio for later
transcription), and writes a normalized Markdown file into a git-backed vault —
ready for a downstream enrichment pipeline to pick up.

It feeds **[vault-triage](https://github.com/Enrique-Omen/vault-triage)**, which classifies and
enriches whatever lands here. Together they have processed **500+ items unattended.**

## Why it exists

Read-later apps hold your knowledge hostage: the content lives in someone else's database, in a
format you can't grep, behind an API that can disappear. Bookmarking a thread also doesn't capture
it — the tweet gets deleted, the reel gets taken down, and the bookmark rots into a dead link.

Vault Capture takes the opposite position: **capture the content, not the URL.** One tap in the iOS
Share Sheet, and the actual text (or the audio, transcribed downstream) becomes a plain Markdown
file in a git repo you own. No database, no lock-in, no rotting links — just files you can grep,
diff and back up like any other code.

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
notifications happen downstream in the companion
**[vault-triage](https://github.com/Enrique-Omen/vault-triage)** pipeline, which reads from the
same `vault/inbox/` directory this service writes to.
