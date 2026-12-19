# Finnish Shorts, editor and timing comparison

20 December 2026. [Open the 16 local renders](../../.cache/fi50/pilot/ab/compare.html) or [watch the one-minute full replacement](../../.cache/fi50/pilot/ab/full-paced/short.mp4). These links use the ignored project cache. The trials used isolated copies of inputs and separate usage records. The review queue and Highlights were left alone.

## What to run

Keep Turbo on the whole VOD and use Luna for discovery. In the OpenAI Shorts settings, enable “Send shortlisted audio to GPT-Transcribe and edit with Astra”. Enable “Also send the same audio to Astra to check speech and cuts” for the audio pass. Both are opt-in. Video stays local. With just the first option selected, Astra receives text and time references. With both, it also receives WAV excerpts up to 90 seconds per candidate, returns a complete spoken transcript and chooses cuts in one structured response. The app caches the transcript and applies a limited set of reversible corrections on the original timeline. It retains the original word IDs. The full-replacement exports below are experiments.

## Same ten finalists

The three first-attempt text inputs, instructions and schemas were matched to the saved Astra Low requests from the [first pilot](2026-12-20-shorts-pilot.md). Luna High had a larger output allowance for reasoning. It exhausted 6,000 output tokens on one batch, then completed with a repair request. Its cost includes that retry. The audio trial used the same source intervals with updated instructions, a different output schema and additional sound. Its results cannot isolate the effect of sound alone.

| Editor | Kept | Internal cuts | Applied caption changes | Editor cost | Per 100 with GPT-Transcribe |
|---|---:|---:|---:|---:|---:|
| Luna High, text | 9 | 2 | 9 | $0.00985 | $0.41 |
| Astra Low, text | 10 | 4 | 32 | $0.13004 | $1.61 |
| Astra Low, audio | 9 | 4 | 72 | $0.26034 | $2.92 |

Per 100 means ten repetitions of these ten **candidates** including 417 billed seconds of [GPT-Transcribe](https://developers.openai.com/api/docs/models/gpt-transcribe) per ten. Discovery, reserve replacements and new retries are extra. Counts measure behavior, not preference. The text trials used an archived selection with no reserve. The [standard pricing table](https://developers.openai.com/api/docs/pricing) charges more for cache writes. This revises the first pilot’s Astra estimate from $0.11547 to $0.13004. The editor now accounts for Astra cache reads and 30-minute writes, reserves for audio and stores hashes in request logs in place of the inline audio.

- The insomnia story lasted 53.37 seconds with Luna and 34.72 seconds with Astra. Luna left a raid call inside the joke.
- For the League story, Astra removed the entire production-team aside. Luna left its opening. Audio also recovered “Traconissa” from “Dragonissa”.
- Both text edits reduced the four-pull joke to 8.34 seconds, losing the laugh. The audio edit kept all 20.54 seconds. There is still quiet time around the laugh.
- For nine extra pulls, audio reduced a 22.63-second edit to 12.88 seconds by starting at the first boss.

The development run incurred one additional $0.14442 audio request after the local caption validator hit its twelve-change limit. The limit is now enforced before constructing the proposal. The first valid response was reused after verifying its prompt and audio hashes. New experiments together cost roughly $0.74, including the ASR replay, timestamp trial, extra request and prompt checks. These are estimated usage charges.

## Where the words and timing came from

The [transcription reference](https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create) documents the format restriction. A live seven-second request with word granularity and verbose JSON returned HTTP 400. JSON with word granularity returned HTTP 200 and just text, languages and usage. [Astra audio understanding](https://developers.openai.com/api/docs/guides/audio-understanding) accepts inline WAV and can generate a timeline in a requested schema. Those numbers require verification.

On the same 49 seven-second Finnish sources and frozen listening reference as the first pilot, Astra heard each clip and saw both drafts. It did not receive the reference. Seven batches cost $0.196.

| Reading | Word errors out of 801 | Word error rate | Character error rate |
|---|---:|---:|---:|
| Turbo | 326 | 40.70% | 18.14% |
| GPT-Transcribe | 282 | 35.21% | 17.34% |
| Astra full text with both drafts and audio | 131 | 16.35% | 8.28% |
| Conservative correction replay | 239 | 29.84% | 15.51% |

Astra’s complete text beat GPT-Transcribe on 45 clips, tied on three and lost one. The last row uses the app's correction logic on whitespace tokens from these same seven-second outputs with synthetic word intervals. It tests text retention, **not timing accuracy**. Real VOD word splits differ. This is a development set with one listener, uncertain names and colloquial variants. Automatic edits protect negation and do not insert missing sentences. A fused pair may share a single original highlight.

## Full replacement on the Witcher trailer comparison

One 80.34-second request to Astra Low used both draft texts and audio without the Turbo clock. It produced 151 ordered positive word intervals in JSON at a cost of $0.126674. One hundred equally long standalone timestamp requests would be about $12.67 before transcription or editing. This is separate from the $2.92 estimate. It is not enabled for ordinary jobs.

1. [Generated timestamps](../../.cache/fi50/pilot/ab/full-astra/short.mp4) place “Absolute” at 75.12 seconds, 1.78 seconds before the audible return at 76.90.
2. [Manually checked timing](../../.cache/fi50/pilot/ab/full-aligned/short.mp4) uses the same text with interpolated timing based on inspected waveform landmarks. [The ordinary edit without pause cuts](../../.cache/fi50/pilot/ab/full-local/short.mp4) keeps 146 local word positions with selected fixes.
3. [Locally aligned and paced](../../.cache/fi50/pilot/ab/full-paced/short.mp4) keeps every Astra word. For this isolated preview, I divided the audio at long quiet gaps, used Astra's rough times to assign words to regions, then ran the installed [Faster Whisper alignment](https://github.com/SYSTRAN/faster-whisper/blob/master/faster_whisper/transcribe.py) with Turbo against that text. I trimmed quiet word edges and shortened four measured quiet intervals by 20.24 seconds. The laugh survives. Audio returns at the corrected ending. Some captions are still fast and scene changes need a layout check. The method needs broader testing on mixed game audio before it can replace the app's standard clock.

## Pipeline checks

New prompt revisions look for the specific contribution, tolerate interrupted stories and treat a concrete contrast with a dry verdict as a complete take. A first revision recovered three of five approved examples. The revised version recovered five and skipped all five previously rejected English examples. These examples informed tuning. They cannot establish general recall or speaker identity. Use the existing `evaluate-shorts` command for future review outcomes, now split by audio mode.

The caption renderer balances phrases, avoids flashing short fragments and uses up to 300 ms of free time after speech without extending the word highlight. On the nine audio edits, cues shorter than 500 ms fell from 13 to one. Cues faster than 30 characters per second fell from 14 to eight. These are timings of displayed phrases. They do not measure acoustic alignment.

The Aalto, GAIK and Orukeet weight folders were removed from `.cache/models/fi50` after verification, releasing 8,741,814,649 bytes of model files. The earlier audio examples and model results remain available. No dependencies were installed.
