"""Transcription with whisper.cpp (TR-1 to TR-3 in docs/specs.md).

The pipeline uses YouTube's captions when a video has them (TR-4), so this
module runs only for videos without captions, or when the user asks for
the audio to be transcribed (TR-5).

whisper.cpp runs as a separate program (`whisper-cli`) for each video. Its
memory goes back to the system when it exits, so the service's own memory
does not grow from video to video. whisper.cpp reads the audio in
30-second windows, so its memory does not grow with the length of the
video either.
"""

import logging
import os
import re
import subprocess
import tempfile
from collections import deque
from pathlib import Path
from typing import Callable, Optional

from .paths import DATA_DIR, TRANSCRIPTS_DIR


log = logging.getLogger(__name__)

SAMPLE_RATE = 16000

# CFG-2 to CFG-4: the program, the model file and the number of threads.
CLI: list[str] = [os.environ.get("YT_TRANSCRIPTS_WHISPER_CLI") or "whisper-cli"]
DEFAULT_MODEL_FILE = "ggml-medium-q5_0.bin"
MODEL_PATH = Path(
    os.environ.get("YT_TRANSCRIPTS_WHISPER_MODEL") or DATA_DIR / "models" / DEFAULT_MODEL_FILE
)
THREADS = int(os.environ.get("YT_TRANSCRIPTS_WHISPER_THREADS") or os.cpu_count() or 4)

_PROGRESS = re.compile(r"progress\s*=\s*(\d+)%")


def describe() -> str:
    """The engine and model, as recorded with each transcript (TR-6)."""
    return f"whisper.cpp, {MODEL_PATH.name}"


def decode(audio_path: Path, out_path: Path) -> None:
    """Decode the audio with ffmpeg to a 16 kHz mono 16-bit WAV file (TR-1)."""
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(audio_path),
            "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(out_path),
        ],
        check=True,
        capture_output=True,
    )


def command(wav_path: Path, out_base: Path, language: str) -> list[str]:
    """The whisper-cli command line (TR-2)."""
    return [
        *CLI,
        "-m", str(MODEL_PATH),
        "-f", str(wav_path),
        "-l", language,
        "-t", str(THREADS),
        "-otxt",
        "-of", str(out_base),
        "-pp",
    ]


def parse_progress(line: str) -> Optional[float]:
    """The percentage in a whisper-cli progress line, or None (TR-3)."""
    match = _PROGRESS.search(line)
    return float(match.group(1)) if match else None


def transcribe(
    audio_path: Path,
    on_progress: Callable[[float, str], None],
    language: str = "en",
) -> Path:
    """Transcribe the audio file. Saves the raw transcript in TRANSCRIPTS_DIR.

    Skips work entirely if the raw transcript already exists for this audio
    file. Returns the path to the raw transcript file.
    """
    out_path = TRANSCRIPTS_DIR / f"{audio_path.stem}.raw.txt"
    if out_path.exists() and out_path.stat().st_size > 0:
        on_progress(100.0, f"Using cached transcript ({out_path.name})")
        return out_path
    if not MODEL_PATH.is_file():
        raise RuntimeError(f"the Whisper model file {MODEL_PATH} does not exist")

    on_progress(0.0, "Transcribing 0%")
    with tempfile.TemporaryDirectory(prefix="yt-transcribe-") as tmp:
        wav_path = Path(tmp) / "audio.wav"
        out_base = Path(tmp) / "transcript"
        decode(audio_path, wav_path)

        log.info("Transcribing %s with %s", audio_path.name, describe())
        tail: deque[str] = deque(maxlen=10)
        pct = 0.0
        proc = subprocess.Popen(
            command(wav_path, out_base, language),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.stderr is not None
        for line in proc.stderr:
            line = line.strip()
            if not line:
                continue
            tail.append(line)
            got = parse_progress(line)
            if got is not None and min(got, 99.0) > pct:
                pct = min(got, 99.0)
                on_progress(pct, f"Transcribing {pct:.0f}%")
        code = proc.wait()
        if code != 0:
            raise RuntimeError(f"whisper.cpp stopped with exit code {code}: " + " | ".join(tail))

        lines = out_base.with_suffix(".txt").read_text(encoding="utf-8").splitlines()

    raw_text = " ".join(" ".join(lines).split())
    out_path.write_text(raw_text, encoding="utf-8")
    on_progress(100.0, "Transcription complete")
    return out_path
