# Finnish Shorts pilot, 20 December 2026

**Keep Turbo for the VOD. Spend about $0.15 extra per ten finalists on a second transcript and a text edit.** This pilot tests the lower-cost variation of the [research proposal](2026-12-19-shorts-research.md). It uses saved material in isolation. Nothing was posted or added to the review queue.

## Running it

Choose OpenAI API for a new Shorts run or batch. Enable “Send shortlisted audio to GPT-Transcribe and edit the text with Astra”. The checkbox starts off. It replaces the two other optional caption passes for that run. Start with a $1 limit per recording to allow room for token reservations and retries. The existing limit applies across all stages. Successful readings and edits are cached for resume.

1. Turbo produces the full timed transcript locally. Discovery and ranking now ask what the streamer contributed. English dialogue loses priority before verification and cannot qualify for ranking without evidence of a creator response. This also applies with the editor off. The [model catalogue](https://developers.openai.com/api/docs/models) and the successful pilot used `gpt-6-luna`. I could not verify a 6.2 Luna API ID.
2. GPT-Transcribe receives mono audio from the shortlisted intervals, each at most 90 seconds. Its responses in this test contained text and duration usage without word times. Keep Turbo’s word timing. The editor can check up to two extra candidates to replace rejected clips.
3. Astra at low effort receives numbered, timed words, the second transcript and up to five seconds of text on each side. It can reject, shorten either end, remove up to two internal passages, protect pauses and suggest caption fixes. Local checks constrain edits to source words and protect the main idea. Review cuts and caption changes in the existing editor. No media goes to Astra.
4. Run `.\.venv\Scripts\python.exe -m vaarattu_shorts evaluate-shorts` to compare reviewed current revisions by ranking version and editor setting. It reads the local database without modifying it or calling a model. Compare first-five approvals, overall approvals, English selections and approvals after revision. Differences across games and dates can skew these numbers.

## Pilot cost

| Step | Observed usage | USD |
|---|---|---:|
| [GPT-Transcribe](https://developers.openai.com/api/docs/models/gpt-transcribe) | 417 seconds at $0.0045/min | 0.031275 |
| [GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra) | 3 calls, 8,184 input and 1,250 output tokens at $8 and $40 per million | 0.115472 |
| Additional cost for ten | Successful calls, reusing cached readings for the final pass | **0.146747** |

Adding the earlier $0.089 average Luna spend gives roughly $0.24 per comparable recording. This is an estimate combining separate measurements. The final pass kept ten clips, removed four internal passages across three and shortened one ending. A [rendered example](../../.cache/fi50/pilot/final-preview/short.mp4) takes a 57.63-second story about falling asleep down to 34.72 seconds including pause cuts. The renderer flagged fast captions. Review the joins and reading speed before publishing.

Across development, recorded usage was about $0.33 including a first edit pass ($0.15496), the Finnish benchmark ($0.025725) and the Luna replay ($0.0035764). A disconnected audio request left a further $0.00435 uncertain. These are usage estimates, separate from a settled bill.

## Finnish speech comparison

[Listen and compare all 49 clips](../../.cache/fi50/comparison.html). These local links require the ignored cache on this machine. Each seven-second excerpt comes from a different older source. I listened and wrote the Finnish references before inspecting model outputs. I excluded recent English material and samples dominated by other speakers. Some overlapping speech, clipped words, game terms and uncertain names remain. The reference is one listener’s interpretation.

| Model | Word errors / 801 | Word error rate | Character error rate | Elapsed for 343 s |
|---|---:|---:|---:|---:|
| GPT-Transcribe | 282 | 35.21% | 17.34% | 29.88 s |
| Faster Whisper Turbo | 326 | 40.70% | 18.14% | 7.53 s |
| [Aalto Qwen3-ASR](https://huggingface.co/Aalto-Speech-Synthesis/Qwen3-ASR-0.6B-hf-fi_is) | 350 | 43.70% | 20.84% | 8.75 s |
| Orukeet | 397 | 49.56% | 22.82% | 2.77 s |
| [GAIK Whisper](https://huggingface.co/GAIK-project/whisper-large-v3-fi-dialects) | 413 | 51.56% | 23.00% | 11.09 s |

GPT-Transcribe won 30 clips, tied four and lost 15 against Turbo. A second reading helps, but copying it wholesale would introduce mistakes. Finnish compounds, slang and alternate spellings count against word accuracy. Local timings are one warm RTX 4090 pass without VAD. API time includes serial HTTP requests. Longer context and production word alignment may change the ranking. Aalto’s noncommercial license matters for production use.

The frozen reference is `.cache/fi50/reference.json` with SHA-256 `69DF72CF9B0347709E54A81A74C26770913705BB90417039B1D451133BED4D30`. Each model JSON maps those same keys to a text field. For each clip, case-fold, normalize to NFC and split into Unicode alphanumeric groups. Sum Levenshtein distances across clips and divide by total reference length. For character error, concatenate the groups first. The comparison page, audio, results and paid pilot responses live under `.cache/fi50`. Only the three extra local model directories are in `.cache/models/fi50`. GAIK ran natively on Windows with an existing isolated environment. No project dependency was added.

## Discovery evidence

Of 940 selected clips with current reviews, 175 were approved. All 27 classified as English were unapproved. In a targeted replay on ten short contexts, Luna skipped five previously unapproved English examples and rediscovered four of five approved Finnish moments. A match required overlap of at least half the shorter interval. This small test does not measure approval lift or establish who spoke. English is a proxy, and the transcript alone cannot identify silent facial reactions. Test those separately if video analysis is added later. Highlights remain unchanged.
