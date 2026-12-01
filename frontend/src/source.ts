import type { Job } from "./types";

type JobSource = Pick<Job, "status" | "transcript_source" | "transcribe_audio">;

/** Where the video's text came from (TR-6, UI-7), or null when unknown. */
export function sourceLabel(job: Pick<Job, "transcript_source">): string | null {
  switch (job.transcript_source) {
    case "captions":
      return "Text from YouTube captions";
    case "audio":
      return "Transcribed from the audio";
    default:
      return null;
  }
}

/** A ready or stopped video whose text came from captions (UI-8). */
export function canTranscribeAudio(job: JobSource): boolean {
  return (job.status === "done" || job.status === "failed") && job.transcript_source === "captions";
}

export function transcribeAudioConfirmText(job: Pick<Job, "title" | "url">): string {
  return (
    `Transcribe the audio of "${job.title || job.url}"? ` +
    "The text and digest from the YouTube captions are removed, and made again from the audio. " +
    "This can take longer than the video itself."
  );
}
