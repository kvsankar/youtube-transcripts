// TR-5, TR-6 and UI-6 to UI-8 in docs/specs.md: where a video's text comes
// from, and the action that transcribes the audio instead of using captions.
// Run: npm test (node --test with type stripping; no extra packages).
import { test } from "node:test";
import assert from "node:assert/strict";
import { canTranscribeAudio, sourceLabel, transcribeAudioConfirmText } from "../src/source.ts";

const base = { status: "done", transcript_source: null, transcribe_audio: false } as const;

test("the label names YouTube captions or the audio, and nothing when unknown", () => {
  assert.equal(sourceLabel({ ...base, transcript_source: "captions" }), "Text from YouTube captions");
  assert.equal(sourceLabel({ ...base, transcript_source: "audio" }), "Transcribed from the audio");
  assert.equal(sourceLabel(base), null);
});

test("a ready or stopped video with text from captions can be transcribed from the audio", () => {
  assert.equal(canTranscribeAudio({ ...base, transcript_source: "captions" }), true);
  assert.equal(canTranscribeAudio({ ...base, status: "failed", transcript_source: "captions" }), true);
});

test("running videos and videos already from the audio cannot", () => {
  for (const status of ["queued", "downloading", "transcribing", "structuring", "summarizing"] as const) {
    assert.equal(canTranscribeAudio({ ...base, status, transcript_source: "captions" }), false, status);
  }
  assert.equal(canTranscribeAudio({ ...base, transcript_source: "audio" }), false);
  assert.equal(canTranscribeAudio(base), false);
});

test("the question names the video and says the digest is made again", () => {
  const text = transcribeAudioConfirmText({ title: "A webinar", url: "https://youtu.be/x" });
  assert.match(text, /A webinar/);
  assert.match(text, /digest/);
  assert.match(transcribeAudioConfirmText({ title: null, url: "https://youtu.be/x" }), /youtu\.be\/x/);
});
