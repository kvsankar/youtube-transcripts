"""Claude-based transcript structurer.

Invokes the `claude` CLI in non-interactive print mode (`-p`). The CLI
handles whichever auth the user has configured:

- If `ANTHROPIC_API_KEY` is set in the environment, we add `--bare` so the
  CLI runs in a minimal mode that uses the key directly (no plugin, hook,
  or MCP loading — faster startup too).
- Otherwise the CLI falls back to the OAuth credentials from
  `claude login`.

The model is given strict instructions: re-flow the raw narration into
paragraphs, headings, and proper punctuation. Do NOT summarize, paraphrase,
add, or remove words.

Long transcripts are split into even chunks of at most ~5k words, at
sentence boundaries where there are any (ST-1), and processed serially.
This keeps each call comfortably within Sonnet's output window and gives
the UI per-chunk progress. Each finished chunk is saved, so a rerun after a
failure sends only the chunks not yet done (ST-2).

Notes on the other flags:
- `--system-prompt` (replace, not append) is used so dynamic per-machine
  prompt sections (cwd, env info, git status, memory paths) are suppressed.
- `--tools ""` disables every built-in tool, so no permission decisions are
  ever made — there's no need for `--permission-mode`.
- `--disable-slash-commands` skips skill resolution at startup.
- `--no-session-persistence` keeps this one-shot call out of the session log.
"""

import asyncio
import hashlib
import logging
import math
import os
import shutil
import time
from pathlib import Path
from typing import Callable

from .paths import TRANSCRIPTS_DIR
from .retry import with_retry


log = logging.getLogger(__name__)

# `--bare` makes the CLI use ANTHROPIC_API_KEY exclusively and skips the
# slow per-call init (hooks, MCP, plugins, auto-memory). Computed at import
# time — env changes require a restart.
_AUTH_FLAGS: tuple[str, ...] = (
    ("--bare",) if os.environ.get("ANTHROPIC_API_KEY") else ()
)


SYSTEM_PROMPT = """You are a transcript editor. The user message contains the raw output of an automatic speech-to-text transcription of a YouTube video. The text is a single block with no paragraphs, weak punctuation, and no structure. The text may be a chunk from the middle of a longer transcript — do not assume it begins or ends at a topic boundary.

Your job is to restructure this text for readability. You MUST follow these rules strictly:

1. PRESERVE EVERY WORD. Do not summarize. Do not paraphrase. Do not condense. Do not omit. Do not add new content of your own.
2. You MAY fix obvious transcription errors only when the correction is unambiguous from context (e.g. clear homophone slips). When in doubt, leave the original word.
3. You MAY add and adjust punctuation: periods, commas, question marks, quotation marks, dashes.
4. You MAY split the text into paragraphs at natural topic or speaker shifts.
5. You MAY add Markdown headings (## Section title) where the speaker clearly transitions to a new topic. Headings must be drawn from words actually said in the text — do not invent topic names.
6. You MAY normalize capitalization (sentence case, proper nouns).
7. Do not add a preamble, summary, or commentary. Output only the restructured transcript.

Return Markdown."""

CLAUDE_MODEL = "claude-sonnet-4-6"

# Chunks of at most ~5k words (~6.5k tokens); a cut may move up to the next
# sentence end, but never past ~7k words (ST-1).
TARGET_CHUNK_WORDS = 5000
MAX_CHUNK_WORDS = 7000

# Per-attempt timeout. Generous enough to absorb subscription throttling
# (we've measured chunks taking 4-7 min during heavy throttling) without
# letting a truly hung subprocess block forever.
PER_CALL_TIMEOUT_SECONDS = 600.0  # 10 min
RETRY_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS: tuple[float, ...] = (30.0, 90.0)


async def structure_transcript(
    raw_path: Path,
    on_progress: Callable[[float, str], None] | None = None,
) -> Path:
    """Run the raw transcript through Claude. Returns path to structured file."""
    stem = raw_path.name.removesuffix(".raw.txt")
    out_path = TRANSCRIPTS_DIR / f"{stem}.structured.md"
    if out_path.exists() and out_path.stat().st_size > 0:
        if on_progress:
            on_progress(100.0, f"Using cached structured transcript ({out_path.name})")
        return out_path

    raw_text = raw_path.read_text(encoding="utf-8")
    chunks = _chunk_text(raw_text, TARGET_CHUNK_WORDS, MAX_CHUNK_WORDS)
    parts_dir = TRANSCRIPTS_DIR / f"{stem}.structured.parts"
    parts_dir.mkdir(exist_ok=True)

    structured_pieces: list[str] = []
    for idx, chunk in enumerate(chunks, start=1):
        # ST-2: a chunk finished in an earlier run is not sent again.
        key = hashlib.sha256(chunk.encode("utf-8")).hexdigest()[:16]
        part_path = parts_dir / f"{key}.md"
        if part_path.exists() and part_path.stat().st_size > 0:
            structured_pieces.append(part_path.read_text(encoding="utf-8"))
            log.info("Structuring chunk %d/%d: using the saved part", idx, len(chunks))
            continue

        def report(suffix: str = "", i: int = idx) -> None:
            if on_progress:
                on_progress(
                    (i - 1) / len(chunks) * 100.0,
                    f"Structuring chunk {i}/{len(chunks)}{suffix}…",
                )

        report()

        async def attempt(c: str = chunk) -> str:
            return await _call_claude(c)

        def on_retry(next_attempt: int, total: int) -> None:
            report(f" (retry {next_attempt}/{total})")

        started = time.monotonic()
        piece = await with_retry(
            f"structurer chunk {idx}/{len(chunks)}",
            attempt,
            attempts=RETRY_ATTEMPTS,
            backoff_seconds=RETRY_BACKOFF_SECONDS,
            on_retry=on_retry,
        )
        log.info(
            "Structured chunk %d/%d: %d words in %.0f s",
            idx, len(chunks), len(chunk.split()), time.monotonic() - started,
        )
        part_path.write_text(piece, encoding="utf-8")
        structured_pieces.append(piece)

    structured = "\n\n".join(structured_pieces).strip()
    if not structured:
        raise RuntimeError("claude returned empty output for every chunk")

    out_path.write_text(structured, encoding="utf-8")
    shutil.rmtree(parts_dir, ignore_errors=True)
    if on_progress:
        on_progress(100.0, "Structuring complete")
    return out_path


async def _call_claude(text: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        "claude",
        "-p",
        *_AUTH_FLAGS,
        "--model", CLAUDE_MODEL,
        "--system-prompt", SYSTEM_PROMPT,
        "--output-format", "text",
        "--no-session-persistence",
        "--disable-slash-commands",
        "--tools", "",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(input=text.encode("utf-8")),
            timeout=PER_CALL_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        proc.kill()
        # Drain so the OS pipe buffer doesn't block teardown
        try:
            await asyncio.wait_for(proc.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            pass
        raise RuntimeError(
            f"claude CLI exceeded {PER_CALL_TIMEOUT_SECONDS:.0f}s timeout"
        )

    if proc.returncode != 0:
        err = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"claude CLI exited with code {proc.returncode}: {err or '(no stderr)'}"
        )

    out = stdout_bytes.decode("utf-8", errors="replace").strip()
    if not out:
        raise RuntimeError("claude CLI returned empty output for a chunk")
    return out


def _chunk_text(text: str, target_words: int, max_words: int) -> list[str]:
    """Split text into the fewest even chunks of at most target_words (ST-1).

    Each cut moves forward to the first sentence end (a word ending in '.',
    '?' or '!') at or after the even size, if there is one before
    max_words; otherwise the cut is at the even size, so text without
    punctuation is not cut only at max_words.
    """
    words = text.split()
    if len(words) <= target_words:
        return [text]

    slack = max_words - target_words
    chunks: list[str] = []
    i = 0
    while i < len(words):
        left = len(words) - i
        if left <= target_words:
            chunks.append(" ".join(words[i:]))
            break
        size = math.ceil(left / math.ceil(left / target_words))
        cut = i + size
        for j in range(i + size, min(i + size + slack, len(words)) + 1):
            if words[j - 1].endswith((".", "?", "!")):
                cut = j
                break
        chunks.append(" ".join(words[i:cut]))
        i = cut

    return chunks
