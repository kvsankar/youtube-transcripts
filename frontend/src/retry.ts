import type { Job } from "./types";

/** The notice text for a stopped video (UI-5). */
export const RETRY_HINT = "Choose Retry to run it again from this step. The steps already done are kept.";

/** Only a stopped (failed) video can be retried; the backend refuses the rest. */
export function canRetry(job: Pick<Job, "status">): boolean {
  return job.status === "failed";
}

/**
 * Wrap a request about one video (Retry, Transcribe the audio) so a second
 * click on the same video, while the first request is in progress, sends
 * nothing. Resolves true when a request
 * was sent and succeeded, false when it was skipped; rejects when it failed.
 */
export function oncePerJob(send: (jobId: string) => Promise<unknown>): (jobId: string) => Promise<boolean> {
  const pending = new Set<string>();
  return async (jobId) => {
    if (pending.has(jobId)) return false;
    pending.add(jobId);
    try {
      await send(jobId);
      return true;
    } finally {
      pending.delete(jobId);
    }
  };
}
