"""Tests for TR-1 to TR-3 in docs/specs.md (transcription with whisper.cpp)."""

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from app import transcriber


FAKE_CLI = textwrap.dedent(
    """
    import sys
    args = sys.argv[1:]
    out = args[args.index("-of") + 1]
    for pct in (0, 40, 100):
        print(f"whisper_print_progress_callback: progress = {pct:3d}%", file=sys.stderr, flush=True)
    if "-l" in args and args[args.index("-l") + 1] == "fail":
        print("error: failed to process audio", file=sys.stderr)
        sys.exit(3)
    with open(out + ".txt", "w", encoding="utf-8") as f:
        f.write(" So today we talk\\n about the corona. \\n\\n")
    """
)


@pytest.fixture
def fake_cli(tmp_path, monkeypatch):
    script = tmp_path / "fake_whisper_cli.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    model = tmp_path / "ggml-test.bin"
    model.write_bytes(b"model")
    out_dir = tmp_path / "transcripts"
    out_dir.mkdir()
    monkeypatch.setattr(transcriber, "CLI", [sys.executable, str(script)])
    monkeypatch.setattr(transcriber, "MODEL_PATH", model)
    monkeypatch.setattr(transcriber, "TRANSCRIPTS_DIR", out_dir)
    # The decoding is tested on its own below; here it only makes a file.
    monkeypatch.setattr(transcriber, "decode", lambda src, dst: dst.write_bytes(b"RIFF"))
    return out_dir


def test_tr2_command_runs_whisper_cpp_with_the_model_and_threads(monkeypatch):
    monkeypatch.setattr(transcriber, "CLI", ["whisper-cli"])
    monkeypatch.setattr(transcriber, "MODEL_PATH", Path("/m/ggml-x.bin"))
    monkeypatch.setattr(transcriber, "THREADS", 6)

    cmd = transcriber.command(Path("/t/a.wav"), Path("/t/out"), "en")

    assert cmd[0] == "whisper-cli"
    assert cmd[cmd.index("-m") + 1] == str(Path("/m/ggml-x.bin"))
    assert cmd[cmd.index("-f") + 1] == str(Path("/t/a.wav"))
    assert cmd[cmd.index("-of") + 1] == str(Path("/t/out"))
    assert cmd[cmd.index("-l") + 1] == "en"
    assert cmd[cmd.index("-t") + 1] == "6"
    assert "-otxt" in cmd and "-pp" in cmd


def test_tr3_progress_lines_are_read():
    assert transcriber.parse_progress("whisper_print_progress_callback: progress =  45%") == 45.0
    assert transcriber.parse_progress("whisper_init_from_file: loading model") is None


def test_tr2_transcribes_in_a_separate_process_and_joins_the_lines(fake_cli, tmp_path):
    progress = []

    out = transcriber.transcribe(tmp_path / "vid.m4a", lambda pct, label: progress.append(pct))

    assert out == fake_cli / "vid.raw.txt"
    assert out.read_text(encoding="utf-8") == "So today we talk about the corona."
    assert progress == sorted(progress) and progress[-1] == 100.0
    assert 40.0 in progress


def test_tr2_a_whisper_error_is_raised_with_its_message(fake_cli, tmp_path):
    with pytest.raises(RuntimeError, match="failed to process audio"):
        transcriber.transcribe(tmp_path / "vid.m4a", lambda p, l: None, language="fail")
    assert not (fake_cli / "vid.raw.txt").exists()


def test_tr2_a_missing_model_is_named(fake_cli, tmp_path, monkeypatch):
    monkeypatch.setattr(transcriber, "MODEL_PATH", tmp_path / "missing.bin")

    with pytest.raises(RuntimeError, match="missing.bin"):
        transcriber.transcribe(tmp_path / "vid.m4a", lambda p, l: None)


def test_tr2_a_saved_transcript_is_reused(fake_cli, tmp_path, monkeypatch):
    (fake_cli / "vid.raw.txt").write_text("saved", encoding="utf-8")
    monkeypatch.setattr(transcriber, "CLI", ["no-such-program"])

    out = transcriber.transcribe(tmp_path / "vid.m4a", lambda p, l: None)

    assert out.read_text(encoding="utf-8") == "saved"


def test_tr6_describe_names_the_engine_and_model(monkeypatch):
    monkeypatch.setattr(transcriber, "MODEL_PATH", Path("/m/ggml-large-v3-turbo-q5_0.bin"))

    assert transcriber.describe() == "whisper.cpp, ggml-large-v3-turbo-q5_0.bin"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_tr1_decode_writes_16_khz_mono_wav(tmp_path):
    src = tmp_path / "tone.m4a"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
         "sine=frequency=440:sample_rate=44100:duration=2", "-ac", "2", str(src)],
        check=True,
    )
    dst = tmp_path / "tone.wav"

    transcriber.decode(src, dst)

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels,codec_name",
         "-of", "csv=p=0", str(dst)],
        check=True, capture_output=True, text=True,
    )
    assert probe.stdout.strip() == "pcm_s16le,16000,1"
