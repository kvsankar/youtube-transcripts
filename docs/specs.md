# Specification

This document states what the application must do when it runs as a
service. Each requirement has an ID; tests in `backend/tests/` name the ID
they check.

## Configuration

| ID | Requirement |
| --- | --- |
| CFG-1 | When `YT_TRANSCRIPTS_DATA_DIR` is set, the backend keeps all runtime data (`audio/`, `transcripts/`, `jobs.db`) in that folder and creates the folders it needs. When it is not set, the folder is `data/` at the repository root. |
| CFG-2 | When `YT_TRANSCRIPTS_WHISPER_MODEL` is set, the transcriber uses that whisper.cpp model file. When it is not set, it uses `models/ggml-medium-q5_0.bin` in the data folder. |
| CFG-3 | When `YT_TRANSCRIPTS_WHISPER_CLI` is set, the transcriber runs that program. When it is not set, it runs `whisper-cli` from the `PATH`. |
| CFG-4 | When `YT_TRANSCRIPTS_WHISPER_THREADS` is set, whisper.cpp uses that many threads. When it is not set, it uses one thread per CPU. |

## Serving the frontend

| ID | Requirement |
| --- | --- |
| WEB-1 | When the built frontend exists (`frontend/dist`, or the folder in `YT_TRANSCRIPTS_FRONTEND_DIST`), the backend serves it at `/`, with `index.html` for `/`. |
| WEB-2 | The `/api` routes answer as before when the frontend is served. |
| WEB-3 | When the built frontend does not exist, the backend serves only `/api`, as in development with the Vite dev server. |

## Downloading

| ID | Requirement |
| --- | --- |
| DL-1 | Every yt-dlp call (the metadata probe and the download) enables the Deno and Node JavaScript runtimes, and the backend installs the EJS challenge scripts (`yt-dlp[default]`), so yt-dlp can solve YouTube's JavaScript challenges. Without them YouTube answers the audio download with HTTP 403. |

## Transcribing

| ID | Requirement |
| --- | --- |
| TR-1 | The transcriber decodes the audio with ffmpeg to a 16 kHz mono 16-bit WAV file in a temporary folder. |
| TR-2 | The transcriber runs whisper.cpp (`whisper-cli`) as a separate program for each video, with the model of CFG-2, the threads of CFG-4 and the language `en`. Its memory goes back to the system when it exits, so the service's memory does not grow from video to video. When it exits with an error, the step fails with its last messages. When the model file is missing, the step fails and names the file. |
| TR-3 | The raw transcript is the text that whisper.cpp writes, as one line. The step's progress follows the progress that whisper.cpp prints. |
| TR-4 | Before it downloads the audio, the backend looks for English captions on YouTube: captions written by people first, then YouTube's automatic captions of an English video (`en-orig`, or `en` when the video's language is English). Captions that YouTube translated from another language are not used. When it finds captions, the raw transcript is their text (`<video id>.captions.raw.txt`), the audio is not downloaded and Whisper does not run. When there are none, or fetching them fails, the backend downloads and transcribes the audio. A saved captions transcript is reused. |
| TR-5 | A job can ask for the audio to be transcribed even when YouTube has captions: `transcribe_audio` in `POST /api/jobs` for new videos, or `POST /api/jobs/{id}/transcribe-audio` for a done or failed job whose text did not come from the audio. The second queues the job again with the request set, and drops its transcript, tidied text and digest from the job (the files stay on disk); title, tags and added time stay. It answers 404 for an unknown job and 409 for any other job, as one conditional database update, so two requests queue the job once. |
| TR-6 | Each job records where its raw transcript came from: `transcript_source` is `captions` or `audio`, and `transcript_detail` names the captions track (for example "YouTube automatic captions (en-orig)") or the engine and model (for example "whisper.cpp, ggml-medium-q5_0.bin"). Transcripts made before this record existed came from faster-whisper `medium` and are recorded as such. |

## Tidying up

| ID | Requirement |
| --- | --- |
| ST-1 | The Tidy up step gives Claude the raw transcript in chunks. A transcript of at most 5,000 words is one chunk. A longer one is split into the fewest chunks of at most 5,000 words, of even size; each cut is at the first sentence end at or after the even size, within 2,000 words, or else at the even size. So text without punctuation, such as YouTube captions, is cut into even chunks of at most 5,000 words, and no chunk has more than 7,000 words. |
| ST-2 | Each finished chunk is saved beside the transcripts, keyed by the chunk's text. When the step runs again (Retry, or a restart), a chunk whose saved part exists is not sent to Claude again. The saved parts are deleted when the tidied transcript is written. |
| ST-3 | The log names each chunk's number, size in words and time taken. |

## Job list

| ID | Requirement |
| --- | --- |
| UI-1 | Remove asks for confirmation, naming the video by title (or URL when it has no title). Cancel keeps the job; OK deletes it. Removing a job deletes only its row, not its audio or transcript files. |
| UI-2 | Each video shows a four-step track: Download, Transcribe, Tidy up, Summarise. Steps before the running one are done, the running one fills with its progress, and a failed job marks the step its error names. |
| UI-3 | The status text reads Waiting, "<Verb> <n>%" while a step runs, Ready, "Stopped at <step>" (or Stopped) on failure, and Cancelled. A video with no title reads "Finding the video…" while it is queued or downloading, and "Untitled video" after that. |
| UI-5 | A stopped video (failed) shows a Retry button in its notice, and the notice says to choose Retry; it does not tell the user to remove the video. Remove stays available as a secondary action. While a Retry request is in progress, further clicks send nothing and the button is disabled. Videos in any other state show no Retry button. |
| UI-6 | The add form has a checkbox "Transcribe the audio, even if YouTube has captions", off by default. It applies to the videos added with it (TR-5), and is cleared after they are added. |
| UI-7 | A video's details say where its text came from: "Text from YouTube captions" or "Transcribed from the audio", with the exact source (TR-6) as a tooltip. Nothing is shown when the source is not known. |
| UI-8 | A ready or stopped video whose text came from YouTube captions has a "Transcribe the audio" action. It asks for confirmation, naming the video and saying that the text and digest are made again from the audio; Cancel changes nothing. While the request is in progress, further clicks send nothing. Other videos do not show the action. |
| UI-4 | Every colour, type size, weight, radius, shadow and spacing value lives in `frontend/src/tokens.css`. `npm run lint:css` (stylelint) rejects raw values in the other stylesheets, and no element has a `style` attribute; dynamic sizes go through CSS custom properties. |

## Restarts

| ID | Requirement |
| --- | --- |
| JOB-1 | When the backend starts and finds a job that was running when the process stopped (a crash, an out-of-memory kill or a restart), it puts the job back in the queue and runs it again. The steps whose output files exist are skipped. Jobs that were waiting stay in the queue. |
| JOB-2 | The backend puts an interrupted job back in the queue once. If the job is interrupted again, it is marked failed, and its error names the step (for example "Transcription failed: …") and says to choose Retry. Submitting the URL of a failed job queues it with a new allowance of one restart. |
| JOB-3 | `POST /api/jobs/{id}/retry` puts a failed job back in the queue with a new allowance of one restart. The job keeps its id, URL, title, tags and added time, and the steps whose output files exist are skipped (as in JOB-1). The backend answers 404 for an unknown job and 409 for a job that is not failed, for example one that is waiting, running, done, or already retried; it then queues nothing. The state change is one conditional database update, so two requests at the same time queue the job once. |
