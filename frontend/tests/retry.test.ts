// UI-5 in docs/specs.md: a stopped video offers Retry, and one click sends one request.
// Run: npm test (node --test with type stripping; no extra packages).
import { test } from "node:test";
import assert from "node:assert/strict";
import { RETRY_HINT, canRetry, oncePerJob as retryOnce } from "../src/retry.ts";

test("only a stopped video can be retried", () => {
  assert.equal(canRetry({ status: "failed" }), true);
  for (const status of ["queued", "downloading", "transcribing", "structuring", "summarizing", "done", "cancelled"] as const) {
    assert.equal(canRetry({ status }), false, status);
  }
});

test("the hint points to Retry, not to removing the video", () => {
  assert.match(RETRY_HINT, /Retry/);
  assert.doesNotMatch(RETRY_HINT, /remove/i);
});

test("a second click while the first request runs sends nothing", async () => {
  const sent: string[] = [];
  let finish!: () => void;
  const retry = retryOnce((id) => {
    sent.push(id);
    return new Promise<void>((resolve) => { finish = resolve; });
  });

  const first = retry("j1");
  const second = await retry("j1");
  finish();

  assert.equal(await first, true);
  assert.equal(second, false);
  assert.deepEqual(sent, ["j1"]);
});

test("after a failed request the video can be retried again", async () => {
  let calls = 0;
  const retry = retryOnce(async () => {
    calls += 1;
    if (calls === 1) throw new Error("409");
  });

  await assert.rejects(retry("j1"));
  assert.equal(await retry("j1"), true);
  assert.equal(calls, 2);
});
