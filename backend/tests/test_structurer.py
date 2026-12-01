"""Tests for ST-1 to ST-3 in docs/specs.md (Tidy up: chunks and saved parts)."""

import asyncio
import logging

import pytest

from app import structurer


def _words(n: int, every: int = 0) -> str:
    """n words; with `every`, each every-th word ends a sentence."""
    out = []
    for i in range(1, n + 1):
        w = f"w{i}"
        if every and i % every == 0:
            w += "."
        out.append(w)
    return " ".join(out)


def test_st1_unpunctuated_text_is_cut_into_even_chunks_near_the_target():
    text = _words(10518)

    chunks = structurer._chunk_text(text, target_words=5000)

    sizes = [len(c.split()) for c in chunks]
    assert len(chunks) == 3
    assert max(sizes) <= 5000
    assert max(sizes) - min(sizes) <= 1
    assert " ".join(chunks).split() == text.split()


def test_st1_stray_full_stops_in_captions_keep_the_chunks_even():
    # YouTube captions have no sentences, but a few words end in "." (for
    # example "etc."). The webinar's captions were cut at 5010, 4416, 1092.
    words = _words(10518).split()
    for i in (5010, 7000):
        words[i - 1] += "."
    text = " ".join(words)

    sizes = [len(c.split()) for c in structurer._chunk_text(text, target_words=5000)]

    assert len(sizes) == 3
    assert max(sizes) <= 5000
    assert max(sizes) - min(sizes) <= 10518 // 3 // 10
    assert sum(sizes) == 10518


def test_st1_cuts_at_the_last_sentence_end_shortly_before_the_even_size():
    text = _words(10000, every=700)  # sentence ends at 700, 1400, ...

    chunks = structurer._chunk_text(text, target_words=5000)

    # Even size 5000; the last sentence end in the 500 words before it is 4900.
    assert len(chunks[0].split()) == 4900
    assert chunks[0].endswith(".")
    assert " ".join(chunks).split() == text.split()
    assert all(len(c.split()) <= 5000 for c in chunks)


def test_st1_short_text_is_one_chunk():
    text = _words(5000)

    assert structurer._chunk_text(text, target_words=5000) == [text]


def test_st1_text_just_over_the_target_is_split_in_two():
    chunks = structurer._chunk_text(_words(6000), target_words=5000)

    assert [len(c.split()) for c in chunks] == [3000, 3000]


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    calls: list[str] = []
    fail_on = {"chunk": None}

    async def call(text: str) -> str:
        first = text.split()[0]
        calls.append(first)
        if fail_on["chunk"] == first:
            raise RuntimeError("claude CLI exceeded 600s timeout")
        return f"## Part from {first}"

    monkeypatch.setattr(structurer, "_call_claude", call)
    monkeypatch.setattr(structurer, "TRANSCRIPTS_DIR", tmp_path)
    monkeypatch.setattr(structurer, "TARGET_CHUNK_WORDS", 100)
    monkeypatch.setattr(structurer, "RETRY_ATTEMPTS", 1)
    raw = tmp_path / "vid.captions.raw.txt"
    raw.write_text(_words(300), encoding="utf-8")
    return raw, calls, fail_on


def _structure(raw):
    return asyncio.run(structurer.structure_transcript(raw))


def test_st2_a_rerun_reuses_the_chunks_already_done(fake_claude, tmp_path):
    raw, calls, fail_on = fake_claude
    fail_on["chunk"] = "w201"  # the third chunk fails

    with pytest.raises(RuntimeError):
        _structure(raw)
    assert calls == ["w1", "w101", "w201"]

    calls.clear()
    fail_on["chunk"] = None
    out = _structure(raw)

    assert calls == ["w201"]
    assert out == tmp_path / "vid.captions.structured.md"
    assert out.read_text(encoding="utf-8") == (
        "## Part from w1\n\n## Part from w101\n\n## Part from w201"
    )
    assert not (tmp_path / "vid.captions.structured.parts").exists()


def test_st2_a_saved_part_of_different_text_is_not_used(fake_claude, tmp_path):
    raw, calls, fail_on = fake_claude
    fail_on["chunk"] = "w201"
    with pytest.raises(RuntimeError):
        _structure(raw)

    raw.write_text(_words(300).replace("w5 ", "changed "), encoding="utf-8")
    calls.clear()
    fail_on["chunk"] = None
    _structure(raw)

    # The first chunk's text changed, so it runs again; the second did not.
    assert calls == ["w1", "w201"]


def test_st3_each_chunk_logs_its_size_and_time(fake_claude, caplog):
    raw, _, _ = fake_claude

    with caplog.at_level(logging.INFO, logger="app.structurer"):
        _structure(raw)

    lines = [r.getMessage() for r in caplog.records if "chunk" in r.getMessage()]
    assert len(lines) == 3
    assert all("100 words" in m and " s" in m for m in lines)
