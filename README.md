# YouTube Transcripts

Paste YouTube URLs into the web UI; the backend takes each video's English YouTube captions, or, when it has none, downloads the audio and transcribes it locally with whisper.cpp; it then restructures the raw narration into readable Markdown via Claude (Sonnet) without summarising, then produces an actionable practitioner-style digest via Claude (Opus).

## Stack

- **Backend**: Python 3.12, FastAPI, `yt-dlp` (captions and audio), whisper.cpp (`whisper-cli`, run as a separate program for each video), the `claude` CLI for structuring (Sonnet) and summarising (Opus). State persisted to SQLite.
- **Frontend**: Vite + React + TypeScript, with Server-Sent Events for live progress, a resizable splitter, and a Markdown / HTML viewer.
- **Pipeline** (single async worker, serial): `queued → downloading → transcribing → structuring → summarizing → done`. Each stage caches its output on disk and short-circuits on a re-submit. Claude calls are wrapped in a per-call timeout + retry-with-backoff so transient API failures and hung subprocesses don't kill a job.

## Prerequisites

`make doctor` will tell you which of these you're missing:

| What | Why | Install |
| ---- | --- | ------- |
| `uv`     | Python project + script runner | <https://docs.astral.sh/uv/> |
| `node` 20+, `npm` | frontend build/run                | <https://nodejs.org/> |
| `ffmpeg` | decodes the audio for whisper.cpp | <https://ffmpeg.org/download.html> |
| `claude` CLI | Sonnet/Opus calls               | <https://docs.claude.com/en/docs/claude-code/overview> |
| whisper.cpp (`whisper-cli`) and a model file | videos without YouTube captions | Ubuntu 26.04: `apt install whisper.cpp`; models: <https://huggingface.co/ggerganov/whisper.cpp> |

## Authentication for Claude

The structurer (Sonnet) and summarizer (Opus) shell out to the `claude` CLI. Either auth path works:

- **API key** *(recommended for headless / CI / multi-user setups)* — set `ANTHROPIC_API_KEY` in your environment before starting the backend. The CLI is invoked with `--bare`, which uses the key directly and skips the per-call init of hooks, plugins, MCP, and CLAUDE.md auto-discovery — a few seconds faster per call.
- **Subscription / OAuth** — run `claude login` once. With no `ANTHROPIC_API_KEY` set, the CLI uses the cached OAuth credentials. Slower per-call startup since the full Claude Code init runs.
- **Subscription token for a service** — run `claude setup-token` once and set the token as `CLAUDE_CODE_OAUTH_TOKEN` in the service environment. Set `CLAUDE_CONFIG_DIR` to a folder of the service's own, so the calls do not load a user's hooks, plugins or MCP servers.

The choice is made at backend startup by reading the env var; restart the backend after changing.

## Setup

One command installs the Python and Node dependencies and runs a final health check:

```bash
make install              # or: uv run scripts/install.py
uv run scripts/install.py --no-frontend      # backend only (no npm install)
```

Videos without English YouTube captions need whisper.cpp and a model file. On Ubuntu 26.04 or later, `apt install whisper.cpp` installs `whisper-cli`. Download a model from <https://huggingface.co/ggerganov/whisper.cpp> to `models/` in the data folder:

```bash
mkdir -p data/models
curl -L -o data/models/ggml-medium-q5_0.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-medium-q5_0.bin
```

To check prerequisites without installing: `make doctor` (or `uv run scripts/doctor.py`). It verifies `uv`, `node`/`npm`, `ffmpeg`, `whisper-cli`, the `claude` CLI, and Anthropic auth.

## Run

```bash
make dev                  # or: uv run scripts/dev.py
```

That starts both the backend (`:8765`) and frontend (Vite, `:5765`; it stops if the port is busy) in one terminal, with output prefixed `[backend ]` / `[frontend]`. Ctrl+C stops both cleanly. To run just one side: `make backend` / `make frontend`, or pass `--backend` / `--frontend` directly to `dev.py`. The backend port is configurable via `--backend-port`; the Vite proxy in `frontend/vite.config.ts` expects 8765, so change both together.

Open the URL Vite prints. Paste one or more YouTube URLs (one per line), optionally add tags, and click Add video. Tick "Transcribe the audio, even if YouTube has captions" to skip the captions for those videos. Progress streams live; click a row to view its outputs in the right panel. Drag the splitter to resize.

## Run as a service

The backend can serve the built frontend itself, so one process serves the whole app:

```bash
make install
make build                # writes frontend/dist; the backend serves it at /
```

`deploy/` holds a systemd unit and an example environment file. The settings, all optional:

| Variable | Default | Purpose |
| --- | --- | --- |
| `YT_TRANSCRIPTS_DATA_DIR` | `data/` in the checkout | Runtime data: `audio/`, `transcripts/`, `jobs.db` |
| `YT_TRANSCRIPTS_WHISPER_MODEL` | `models/ggml-medium-q5_0.bin` in the data folder | whisper.cpp model file |
| `YT_TRANSCRIPTS_WHISPER_CLI` | `whisper-cli` | whisper.cpp program |
| `YT_TRANSCRIPTS_WHISPER_THREADS` | one per CPU | whisper.cpp threads |
| `YT_TRANSCRIPTS_FRONTEND_DIST` | `frontend/dist` in the checkout | Built frontend to serve at `/` |

The app has no sign-in. Run it only where you trust everyone who can reach it: each job uses your Claude quota.

## Tests

```bash
make test
```

The requirements the tests check are in [docs/specs.md](docs/specs.md).

## Repo layout

```
youtube-transcripts/
├── Makefile                     # make install / dev / build / test / doctor / wipe / clean
├── deploy/                      # systemd unit + example environment file
├── docs/specs.md                # requirements checked by the tests
├── scripts/                     # standalone uv-run scripts
│   ├── install.py               # installer
│   ├── dev.py                   # runs both servers, prefixed output
│   ├── doctor.py                # prerequisite checker
│   └── _common.py
├── backend/                     # FastAPI service (uv-managed)
│   ├── pyproject.toml, uv.lock
│   ├── tests/                   # pytest
│   └── app/
│       ├── main.py              # routes + SSE + lifespan
│       ├── pipeline.py          # async worker driving each job through stages
│       ├── jobs.py              # Job dataclass, SQLite-backed JobStore, dedup
│       ├── db.py                # connection + schema + migrations
│       ├── paths.py             # data/, audio/, transcripts/ resolution
│       ├── downloader.py        # yt-dlp wrapper (m4a-only, cached)
│       ├── captions.py          # English YouTube captions as the transcript
│       ├── transcriber.py       # whisper.cpp, one process per video
│       ├── structurer.py        # Sonnet, chunked, retry+timeout
│       ├── summarizer.py        # Opus, single call, retry+timeout
│       └── retry.py             # tiny async retry helper
└── frontend/                    # Vite + React + TypeScript
    └── src/
        ├── App.tsx              # main page: submit + jobs table + splitter
        ├── Splitter.tsx         # drag-to-resize horizontal splitter
        ├── Viewer.tsx           # RHS panel with tabs + Markdown/HTML toggle
        ├── api.ts, types.ts, styles.css, main.tsx
```

Runtime artifacts live under a single `data/` directory (gitignored), or in `YT_TRANSCRIPTS_DATA_DIR`:

```
data/
├── audio/                       # <videoId>.m4a (yt-dlp output)
├── models/                      # whisper.cpp model files
├── transcripts/
│   ├── <videoId>.captions.raw.txt  # YouTube captions, single block (later steps: <videoId>.captions.*)
│   ├── <videoId>.raw.txt        # whisper.cpp output, single block
│   ├── <videoId>.structured.md  # Sonnet, restructured (every word preserved)
│   └── <videoId>.summary.md     # Opus, actionable digest
└── jobs.db                      # SQLite (WAL mode)
```

To wipe state completely: `make wipe` (or `rm -rf data/`). Use `make clean` to also drop the venv and node_modules.

## API surface

| Method | Path                              | Purpose                                              |
| ------ | --------------------------------- | ---------------------------------------------------- |
| POST   | `/api/jobs`                       | Body `{urls, tags?, transcribe_audio?}` → enqueue or revive jobs |
| GET    | `/api/jobs?tag=a&tag=b`           | List jobs (ANY-match tag filter)                     |
| GET    | `/api/jobs/{id}`                  | One job's full state                                 |
| PATCH  | `/api/jobs/{id}/tags`             | Body `{tags}` → replace job's tags                   |
| POST   | `/api/jobs/{id}/retry`            | Run a failed job again from the step that failed     |
| POST   | `/api/jobs/{id}/transcribe-audio` | Transcribe the audio instead of using the captions   |
| DELETE | `/api/jobs/{id}`                  | Remove from store (files on disk are kept)           |
| GET    | `/api/jobs/{id}/raw`              | Raw transcript text                                  |
| GET    | `/api/jobs/{id}/structured`       | Structured transcript Markdown                       |
| GET    | `/api/jobs/{id}/summary`          | Practitioner-style summary Markdown                  |
| GET    | `/api/tags`                       | Distinct tag values currently in use                 |
| GET    | `/api/events`                     | SSE stream of job lifecycle events                   |

## Behaviour notes

- **Re-submitting a URL** does not create a duplicate row — the existing job is returned, and any new tags are merged. If it was `failed`, it's reset and re-queued (the cache short-circuits below mean any work that did complete the first time isn't repeated). If it's already `done`, no work happens.
- **Cache short-circuits** are checked before every stage by video id: cached captions (`.captions.raw.txt`) skip the audio, cached audio skips download, cached `.raw.txt` skips transcription, cached `.structured.md` skips structuring, cached `.summary.md` skips summarisation. So re-running an old URL after, say, prompt changes only redoes the affected stage — delete just that file (e.g. `data/transcripts/<id>.summary.md`) to force one stage.
- **Where the text comes from**: each job records `transcript_source` (`captions` or `audio`) and `transcript_detail` (the captions track, or the whisper.cpp model). The UI shows it beside the video's date.
- **whisper.cpp** runs as a separate program for each video, so its memory goes back to the system when it exits; the service's memory does not grow from video to video.
- **Structurer chunking**: long transcripts are split into the fewest even chunks of at most ~5k words (`TARGET_CHUNK_WORDS` in `structurer.py`), cut at a sentence end where there is one, so each Claude call stays well within the output window and surfaces per-chunk progress. A cut moves back at most a tenth of a chunk to a sentence end, so text without punctuation (YouTube captions) is still cut into nearly even chunks. Each finished chunk is saved in `<id>.structured.parts/` until the whole transcript is written, so a retry sends only the chunks not yet done.
- **Resilience layer** (`backend/app/retry.py` plus per-stage timeouts):
  - Each `claude` call has a hard timeout — 10 min per Sonnet chunk, 15 min per Opus summary. On timeout the subprocess is `kill()`'d.
  - Up to 3 attempts per call, with 30 s / 90 s backoff between them. Retries surface in the job's `stage_label` as `… (retry 2/3)`.
  - yt-dlp uses 10 whole-download retries, 10 fragment retries, 5 extractor retries, 30 s socket timeout, exponential backoff.
- **The `claude` CLI** is invoked with `--system-prompt` (replaces the default — also suppresses dynamic prompt sections like cwd / git status / memory paths), `--tools ""` (no tools, no permission prompts), `--no-session-persistence`, `--disable-slash-commands`. `--bare` is added when `ANTHROPIC_API_KEY` is set (see Authentication).
- **Restart semantics** (handled by `JobStore.recover_interrupted()` in lifespan): `queued` jobs are re-submitted to the worker automatically; a job that was running when the process died is queued again once, and marked `failed` if it is interrupted again. Retry runs a failed job again; cache hits make it cheap.
- **Duplicate cleanup**: on every startup the store also de-duplicates rows that point to the same URL, keeping the most-complete one and merging tags from the rest.
