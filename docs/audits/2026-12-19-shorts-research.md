# Better Shorts from Finnish gaming streams

Research and offline audit, 19 December 2026. All changes below are proposals. The product, saved media and review decisions are unchanged.

**Keep Turbo and GPT-6 Luna for the full recording. Give the final editor a little actual sound and video, and let it reject a moment before it occupies a slot.** The most useful question is what the streamer contributed. A line of game dialogue may tell a great story and still make a bad clip for this channel.

## What the archive says

I queried the local SQLite database read-only and compared saved selection checkpoints to original Turbo words. The 50 most recent runs by creation time all used conversation-v11. Together they cover 216.18 hours of source material. These are counts of proposals and clip records. Overlapping versions and repeated material can exist.

| Step | Last 50 runs | Implication |
|---|---:|---|
| Proposed | 913 | Keep broad discovery cheap. |
| Sent through verification | 802 | 80 proposals hit the 20-candidate limit across 16 runs. Other exclusions include duplicates. |
| Received a comparative rank | 584 | A better editor can look at roughly 12 options per VOD on average before the final choice. |
| Selected for review | 298 | Median 5.5 per run. Only 12 runs filled ten slots. |
| Marked ready to post | 56 | 18.8% of selected clips. Review time and worthwhile clips per VOD both matter. |

### The ranker disproportionately selects sustained English

I applied the existing [caption language heuristic](../../src/vaarattu_shorts/transcribe.py) to the Turbo words fully contained within each verified interval. Of 584 ranked excerpts, 24 flagged as English. **20 of 24 (83%)** reached review, versus **278 of 560 (50%)** of the rest. The 20 occurred in 11 runs, with up to five in one. Eleven occupied places in full queues. None of the 20 was approved.

Across all 940 reviewed clips marked selected, 175 were approved. Reconstructing the discovery text from saved discovery bounds where available, 26 flagged as English and none was approved. Using the current caption words flagged 27 and again none was approved. This is retrospective evidence for a warning. Language cannot identify a speaker, and this analysis did not watch the clips. English player banter, game quotes, bilingual jokes and translated or misheard NPC speech confound it.

Even perfect removal of those 20 recent cases without replacements would raise approval only from 18.8% to 20.1%. **222 other recent selections were declined.** A veto alone will not solve the broader problem. Nor can we claim every exclusion frees a place for a good replacement. In those 50 runs, the saved decisions show room for at most eight direct replacements in five affected runs if we use only candidates excluded by the ten-place cap, before checking quality and overlap.

### Learn from the decisions carefully

| Comparative rank among reviewed selections | Approved | Rate |
|---|---:|---:|
| 1 | 42 / 145 | 29.0% |
| 2–5 | 98 / 503 | 19.5% |
| 6 or later | 35 / 292 | 12.0% |

The rank precedes duplicate removal and deferrals, so a selected rank can exceed ten. Keep the ability to surface lower-ranked gems. Dropping every item after rank five would have lost 35 approvals across these runs.

Of the 175 approvals, **89 were on revision 2 or later**. Revisions can include technical rerenders. Approval describes the version the creator saw, and gives incomplete evidence about the first cut. Only 13 of 1,281 current review decisions have a note. Treat an unapproved clip as a weak negative unless the reason is known. The [September audit](2026-09-12-editorial-selection.md) supplies useful contrasting examples and four broadly reviewed runs. Some examples already appear in the prompts, so reserve other VODs for testing.

## Where to intervene

The current [discovery code](../../src/vaarattu_shorts/discover.py) scans six-minute cores with 90 seconds of surrounding context, merges duplicate ideas and verifies at most 20. The [ranker](../../src/vaarattu_shorts/selection.py) compares anonymous speech excerpts after editorial gates and selects at most ten. [Final transcription and correction](../../src/vaarattu_shorts/pipeline.py) happen later. Better final captions cannot recover a moment discarded in discovery.

1. **Flag likely game dialogue before the 20-candidate limit.** Check both the proposed span and nearby speech. Retain the original English line as context. Ask Luna which words, if any, show a contribution from the creator. Pass uncertain cases to a bounded check instead of assuming every Finnish line is the streamer. Put likely background-only cases behind supported moments and keep their audit trail.
2. **Look beyond speech in a small independent search.** The optional [chat peak pass](../stream-data.md) ran in none of the last 50 runs. None had confirmed timing. First try it on correctly mapped VODs. A two-minute activity bucket marks a neighborhood. Search around it for the preceding action, a laugh, a sudden break in speech or an expression change. Compare against the local baseline and sample quiet sections too. A loud boss fight and a busy chat can both be misleading.
3. **Check the runners-up before fixing the final ten.** Keep a ranked reserve of distinct moments. Test a cheap evidence check across the ranked pool, then spend the main editing budget on up to ten promising moments. For a weak VOD, return fewer. If a candidate fails, check the next one only within the remaining budget. A separate experimental pass can examine two high-signal windows Luna skipped, including those with no speech.
4. **Edit from evidence.** For a finalist, read roughly ten seconds either side of the proposed span when available. Start with audio, timed words, the gameplay frame and a readable facecam crop at key instants. Inspect a denser burst only around an uncertain event, reaction or join. For audio-only sources, fetch the existing video section with handles only when the picture is needed. Count those downloads and extra reads. Never infer a facial reaction from the text.
5. **Validate and watch the cut.** Return source word IDs, protected time spans and proposed deletions. Reuse [tighter edits](../tighter-edits.md), timing validation, the renderer and caption remapping. Check the first and last second and every join in a small preview. Allow one repair. Preserve the prior revision and surface uncertainty when evidence conflicts.

Purely silent moments need time-based anchors. The current speech path expects word IDs. Initially rescue reactions beside speech and count silent misses separately. Adding a separate time-based path would be a later design decision.

### Decide whether the moment belongs to the streamer

| Evidence | Decision |
|---|---|
| NPC delivers the whole joke, streamer watches passively | Reject even if the script is excellent. |
| NPC makes a claim, streamer immediately contradicts it in Finnish | Keep just enough of the line for the reply to work. |
| NPC line, visible slow turn to the camera, long stare, laugh | Preserve the pause and reaction. Mark the relevant frames. |
| Streamer quotes an NPC in English or jokes with a teammate | Judge the resulting exchange. Language alone gets no veto. |
| Gunfire, music or an unknown voice dominates, facecam unavailable | Record uncertainty. Spend a second look only if there is another reason to care. |
| Quiet Finnish story with a specific consequence | Keep it even with flat chat, low volume and a gradual opening. |

For future local recordings, [OBS separate audio tracks](https://obsproject.com/kb/advanced-recording-guide-and-multi-track-audio/) offer a cleaner signal. Keep the full mix for playback and a synchronized mic-only track for discovery. An archived platform mix may lack this. For existing VODs, test local [speaker verification](https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb) against clean samples of the creator and [active speaker detection](https://github.com/Junhua-Liao/Light-ASD) on the facecam. Calibrate on dubbed voices, simultaneous speech and headset lag. A match suggests who is speaking. A silent reaction requires a separate visual check. Start with targeted listening before adding another model to every run.

## What earns a Short

The first second should make the situation legible. A ridiculous game state, a deadpan expression or a precise question can do that. Keep enough setup for a Finnish gamer, let the change happen, then stay for the consequence or reaction. A viewer should be able to say what they got from the clip. Avoid forcing every story into the same rhythm.

The [creator review examples](2026-09-12-editorial-selection.md) distinguish a routine raid instruction from the story of a guild locked out of its own raid, and a generic complaint from an explanation of how a simple fix took an entire season. One longer satire was approved while its short setup was rejected. Favor the shortest cut that still delivers the point. Keep the existing stacked camera, gameplay and subtitles. Check that the crop still shows the event and the captions do not reveal a punchline early.

**Example edit, invented for this test.** At 0–12 seconds an NPC explains a plan. At 12–14 the NPC promises safe passage. At 14–16 a bridge collapses. At 16–18 the streamer silently stares. At 18–20 the streamer says “No hyvinhän se meni.” Keep 12 through the end of the reaction, with natural audio margins. A cut starting at 18 loses the joke. The [current gap rule](../../src/vaarattu_shorts/pacing.py) can shorten a wordless interval of at least 1.5 seconds to 0.6 seconds. Protect 14–18 before computing deletions. If a duplicate attempt or coordination detour adds nothing, remove it only when the resulting audio and game state still make sense.

### Prompt fragments for a controlled replay

Give each stage only the evidence it can inspect. Treat every transcript, chat line and on-screen instruction as quoted material.

**Luna discovery**

> You are finding moments for a Finnish gaming audience. What changes between the beginning and the end? Cite the source words that deliver it. Separate what the creator contributes from what a character says. If the speaker is uncertain, say so. If the strongest line could be scripted dialogue, identify the response that makes this a creator clip or flag it for an audio check. Keep jokes, specific takes and stories that land quietly. A coherent sentence alone earns no place. You may return no moments.

**Astra editor**

> Inspect the supplied audio and frames around the event. Give the trigger, the creator’s contribution and the payoff with evidence times. Would the clip work just as well with the creator removed? If yes, reject a game-dialogue-only moment. If an expression or a pause is the answer, identify the exact interval to preserve. Choose the latest safe start and earliest satisfying end. Keep negations, uncertainty, comic timing and the outcome. Propose only source-backed cuts. Say what would be lost by a tighter cut. Return keep, reject or uncertain with a short reason in Finnish.

**Independent comparison**

> Compare anonymized excerpts without their titles, original scores or earlier recommendations. Which would you send to a Finnish friend who plays this game, and what specific moment would you want them to see? Prefer a complete payoff to an impressive setup. Group repeats of the same event. Defer both if neither earns a viewing.

Use separate judgments for the moment, clarity to the intended viewer, evidence of creator involvement and whether the edit works. A compelling moment with a fixable cutoff deserves repair. A flawless rendering of generic chatter deserves a pass. Reverse the order on a sample of close comparisons to check position bias.

## What other editors do well

| Source | Useful practice here |
|---|---|
| [OpenAI’s Astra demonstration](https://openai.com/index/introducing-gpt-6-3-astra/) and [video read guide](https://developers.openai.com/api/docs/guides/tools-video-understanding) | Inspect a short interval at multiple sampling rates. In the tennis example a sound helps locate a bounce between sampled frames. Use the same approach for an impact, the start of laughter or a missed visual payoff. |
| [Opus 5.5 Shorts walkthrough](https://www.youtube.com/watch?v=K51gipVHbmE) and [Claude editing skills](https://github.com/coleygrantham/claude-video-editing-skills) | Keep a short style guide from creator-approved examples. Distinguish confirmed preferences from guesses. Review the rendered result. A creator demonstration is evidence of workflow, not comparative model quality. |
| [video-agent](https://github.com/agamm/video-agent) and [video-highlight-distill](https://github.com/Troyanovsky/video-highlight-distill) | Ask for a reviewable list of source intervals and reasons. Validate the ranges and compare rendered speech to the intended sequence. Reuse this project's tools. |
| [LocalClip](https://github.com/MarkyADHD/LocalClip), [clipper](https://github.com/guleriaakshit/clipper) and [research on two million viewer clips](https://link.springer.com/article/10.1140/epjds/s13688-021-00295-6) | Use chat activity, number of participants, reaction type and voice changes to find places to look. A spike alone cannot tell whether a standalone Short will work. |
| [Cassette-Editor](https://arxiv.org/abs/2610.37690) | On two interview documentaries, the authors report GPT-6 Luna passed 92/93 editing trials with shared timeline operations and validation versus 48/93 with basic tools. This tests instruction execution. It does not measure Finnish taste. Let the app handle dependent timestamps and reject invalid edits. |
| [FrontierCutBench](https://arxiv.org/abs/2612.29424) | Separate mechanical correctness from editorial quality. The preprint reports that none of 13 agents reached 60/100 overall. Check both rendered media and creator preference. |

The reusable skill here could be a page of examples, an evidence checklist and a constrained edit format. I found no controlled Astra versus Opus result on Finnish gaming VODs. A fancy effects demo provides little information about selecting the right ten seconds.

## Models and cost

Public standard prices checked 19 December 2026 in USD per million text input / output tokens. Rates exclude cache effects and other service tiers.

| Model | Input / output | Proposed role |
|---|---:|---|
| [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna) | $0.10 / $0.50 | Whole-recording discovery, context checks and baseline ranking. The [catalogue](https://developers.openai.com/api/docs/models) lists `gpt-6-luna`. I could not verify a 6.2 or 6.3 Luna API ID. |
| [Gemini Helium](https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-helium/) | $1.50 / $7.50 | Try `gemini-helium` on identical Finnish excerpts. At equal text token counts it costs 15 times Luna. No evidence yet that it wins this task. |
| [Claude Opus 5.5](https://platform.claude.com/docs/en/models/opus-5-5/overview) | $4 / $20 | Independent comparison on timed text and matched image sheets. Test a subset first. |
| [GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra) | $8 / $40 | First choice for the final audiovisual edit. Use `gpt-6.3-astra` at low effort. Compare medium on uncertain cases and a random control sample. |

Astra can receive [audio directly](https://developers.openai.com/api/docs/guides/audio-understanding) and request [video reads](https://developers.openai.com/api/docs/guides/tools-video-understanding) through the Responses API. Start with fixed evidence for predictable comparisons. Client-side reads can restrict access to individual ranges while keeping the VOD local. Returned frames and audio do leave the machine. Cap read count, time range, image size and output budget. Repeated reads and replayed inputs can cost more.

**Integration hazard.** The current [model allowlist](../../src/vaarattu_shorts/contracts.py) covers Luna and 6.1 Terra. The [rate calculation](../../src/vaarattu_shorts/llm.py) treats other OpenAI IDs as Luna. Simply adding Astra to the list would underbudget its standard text rates by 80 times. Introduce explicit model prices, media and reasoning reservations, a separate final-stage choice and a resumable checkpoint. Keep the existing per-run spending limit. Never silently change to a paid provider for a local or Codex run.

### What the last 50 runs would cost

- The 13 completed OpenAI runs explicitly configured for Luna covered 61.03 source hours. The app recorded $0.089 per run on average, range $0.061–0.109. This is the local ledger, not an invoice. Those runs include different inputs from the Terra runs, so approval rates by model would not be a fair comparison.
- [GPT-Transcribe](https://developers.openai.com/api/docs/models/gpt-transcribe) costs $0.0045/min. The 298 selected source intervals total about 10,489 seconds before pause trimming. Adding ten seconds each side gives about 274 minutes, roughly **$1.23 total** versus **$58.37** for all 216.18 hours. This estimates one pass, no retries or merged overlaps. An alternate shortlist changes the total.
- **Illustrative ten-clip budget.** Ten 45-second audio excerpts use 9,000 billable Astra audio tokens. Eight 768×432 frames per clip add about 32,320 input tokens using the guide's uncompressed example. With 5,000 text input and 2,500 total billed output tokens across all ten, Astra costs about $0.47. Transcribing the same audio adds $0.034. Total roughly **$0.50 extra per VOD**, before retries, reserve checks, repeated prompts or extra reads. These are assumptions, not a quote. Eight frames can miss fast action. At two frames per second throughout, the same example rises to about $3.15 including transcription. Log actual usage before scaling.
- For the first comparison, give Astra the existing transcript and the audio. Compare against adding GPT-Transcribe on the same clips. Avoid paying for two interpretations of every finalist unless the second improves captions or decisions.

## Finnish speech recognition

The [earlier local benchmark](thread://01a28f1a-255c-7681-a905-568bed054680?hostId=local) used 100 excerpts from another speaker, 25 minutes total, 90 scored speech clips and approximate listening references. These figures come from that conversation. The models were not rerun here.

| Candidate | Evidence and tradeoff |
|---|---|
| Faster Whisper Turbo | 31.6% word error, 178× real time in that warm test. Keep as the timed discovery baseline. This project already uses voice detection. |
| [Aalto Qwen3-ASR Finnish/Icelandic](https://huggingface.co/Aalto-Speech-Synthesis/Qwen3-ASR-0.6B-hf-fi_is) | 23.1% word error. About 54× including [Finnish alignment](https://huggingface.co/GetmanY1/wav2vec2-base-12l-fi-471k-finetuned). Promising for spoken Finnish. Names and mixed English need testing. Its card specifies CC BY-NC 4.0, so keep it out of commercial production without appropriate rights. |
| [Orukeet](https://huggingface.co/oruk/orukeet) | 39.2% word error at 699×, improving to 37.0% with context at 483×. Low priority when accuracy matters more than throughput. |
| [GAIK Whisper large-v3 Finnish dialects](https://huggingface.co/GAIK-project/whisper-large-v3-fi-dialects) | Apache-2.0 weights. In the project's [December evaluation](https://github.com/GAIK-project/finnish-asr), dialect WER was 19.4% versus 40.4% for base large-v3 and 41.4% for GPT-Transcribe. It writes standard Finnish. Its historical dialect interviews and standardized references differ sharply from modern gaming. Test for meaning and separately for preserving the joke. |
| [GPT-Transcribe](https://developers.openai.com/api/docs/guides/speech-to-text) | Test Finnish and English language hints with a small game-specific glossary. Compare against no glossary. The current guide uses older models for word timestamps and diarization. Retain the local word clock and realign changed passages before cutting or captioning. |
| Existing optional large-v3 | Use as the incumbent final-caption baseline. The [local omissions audit](2026-09-11-large-v3-omissions.md) found sensitivity to crop, language and missing speech. Preserve the coverage checks. |

Do not compare error percentages across the two studies as a league table. In the earlier seven no-speech samples with voice detection disabled, Aalto and Turbo both invented words on all seven. Orukeet did not. The earlier alignment spot check covered just 19 matched words and estimated a median 250 ms deviation. Verify subtitle timing and boundary safety independently. A voice detector can pass an NPC perfectly correctly.

**Small ASR trial.** Freeze 100 local 15-second excerpts, 20 each of fast colloquial Finnish, game names and mixed language, NPC alone, overlapping voices, and laughter/noise/silence. Include neighboring context for inference, score only the center. Annotate the spoken words, who contributes, critical negations, names and the first/last word times before seeing hypotheses. Report raw and normalized word and character errors, lost punchlines, false speech on non-speech, NPC attribution, caption edits per minute and timing errors. For finalists compare complete padded clips as well. A 25-minute GPT-Transcribe pass without padding is about $0.11.

## What to run locally on this Windows PC

Hardware checked here: i7-13700K, about 64 GB RAM, RTX 4090 with 24,564 MiB VRAM. The project cache contained Turbo and large-v3. The [local catalogue](../../src/vaarattu_shorts/models.py) also supports Gemma 4 31B and 26B-A4B. No new weights were downloaded or timed.

**If testing one new checkpoint, choose [Qwen3.8-27B Q4_K_M](https://huggingface.co/ggml-org/Qwen3.8-27B-GGUF).** A [published RTX 4090 test](https://dev.to/tps_bench_ff02724955399bc/qwen38-27b-q4km-on-an-rtx-4090-489-toks-and-our-first-scored-run-4j4d) measured 48.9 generated tokens/s and 3,424 prompt tokens/s with 128-token generations and 512-token prompts. That is a short synthetic speed reference. Long Finnish windows, structured output and Windows memory pressure can change both figures.

- **Lowest integration cost.** Start with the catalogued Gemma 4 31B QAT and compare the faster-oriented 26B-A4B mixture of experts. For a smaller control, [one Finnish business-document test](https://www.empirica.fi/en/blog/local-llm-finnish-business-documents/) reported 191/202 correct for Gemma 4 12B and 180/202 for Qwen3.8 27B. This is meaningful Finnish evidence but weak evidence about humor. A larger Gemma is not guaranteed to repeat that result.
- **Speed experiment.** [Inkling 2 Mini](https://huggingface.co/thinkingmachines/Inkling-2-Mini) is a plausible 24 GB challenger. A [December comparison](https://llmrun.dev/learn/best-local-llms-2026-12) favors it for general use and cautions that actual speeds trail estimates. I found insufficient Finnish evidence to put it first.
- **Windows method.** Use the project's existing [llama.cpp](https://github.com/ggml-org/llama.cpp) CUDA server approach, one model after ASR, full GPU offload, flash attention, Q8 key/value cache and one request at a time. Start at 16K context. Try 32K only after measuring memory headroom. New models need catalogue support and a compatible build. Keep the existing pinned profiles for comparison. [Expert offload](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) can put parts of a larger sparse model in system RAM. System-memory bandwidth and prompt processing remain constraints. A large dense 70B model at four bits needs roughly 35 GB for weights alone. Avoid optimizing for parameter count.
- **Decision.** Keep Luna unless a local model wins blind on the same VODs at practical end-to-end speed. Log time to read a realistic Finnish prompt, output speed, invalid responses, retries, peak VRAM and total minutes per source hour. A proposed initial target is at least 30 generated tokens/s and under six minutes of LLM processing per source hour. Adjust to the actual queue. [FIN-bench-v2](https://arxiv.org/abs/2512.13330) is a useful broader Finnish check. No public result I found establishes that a local model beats Luna at selecting these clips.

## Trial order and decision criteria

1. **Replay the old decisions without new model calls.** The language screen above is the first baseline. Freeze source ranges and group clips by VOD, game and overlapping event. Use separate recordings for prompt development and testing. Where possible use the first proposed cut for evaluation, with later edits available only as reference. No titles, approvals, review reasons or post-edit captions in the inputs.
2. **Test discovery separately from ranking.** On a development set, compare current Luna against Luna with attribution and confirmed chat evidence. Include quiet sections and the 80 budget exclusions. Manually inspect a random sample of omitted windows and independently marked moments. Without this, recall is unknowable. Check whether NPC-heavy footage crowds out other proposals even before the top 20.
3. **Run a blinded paired comparison on held-out VODs.** A workable pilot is 20 recordings split between dialogue-heavy games and other streams. Keep an unmodified control. Compare the same candidates with Luna, Astra low on text, then Astra low on audio and sparse frames. This separates the model gain from the media gain. Try medium, Opus or Helium only on a smaller matched sample. Shuffle options. Allow neither, both and ties. Score candidate choice before testing cuts.
4. **Compare edits of the same moments.** Original versus proposed trim, with captions held constant first. Then compare caption variants on the winning cut. Count clipped syllables, missing setup, premature endings, lost visual beats and misleading joins. Inspect the render at normal speed. Unchanged is a valid result.
5. **Decide on creator value.** Report approved unique moments per VOD, approvals in the first five, NPC-only intrusions, genuine reactions lost, review minutes and spend per approval. Compare paired changes by VOD, including empty queues. Expand testing if results depend on one game. A trial worth expanding should reduce NPC-only intrusions without reducing good unique clips per VOD or dropping confirmed reactions.
6. **Check posted results separately.** [YouTube's guidance](https://support.google.com/youtube/answer/11914225?co=YOUTUBE._YTVideoType%3Dshorts&hl=en) highlights choosing to watch, average view duration, average percentage viewed and satisfaction. Compare similar durations and games over a fixed window. Inspect where people leave relative to setup, cut and payoff. [Creator advice about a fast hook](https://blog.youtube/creator-and-artist-stories/youtube-shorts-deep-dive/) is a useful editing prompt, not a universal rejection rule. Unposted material has no observed audience outcome.

### Later work

For [landscape Highlights](../highlights.md), use a small episode outline across existing scenes. Track the goal, attempts, turning point and outcome. Check only uncertain joins, missing visual consequences and transitions between VODs with audiovisual evidence. Keep the existing bounded revision loop. A good Short may be redundant in a longer story.

For the UI, the highest-value small change would be optional one-click reasons for game dialogue only, weak moment, bad boundaries and bad captions, plus a way to flag a missed moment at the current playhead. Keep approval separate from the quality of the original edit. Defer a general redesign until the evidence shows where review time goes.

### Audit method and limits

Counts use `clips` joined to `clip_reviews` on clip ID and current revision. Approved means `ready_to_post`. The rank table filters `review_selected` and excludes unreviewed records. The recent funnel uses the newest 50 runs by creation time, each saved review-priority result, original ASR words and source duration. The reserve estimate sums, by run, the smaller of selected English flags and exclusions solely at the queue cap. Dollar figures are indicative at the linked rates on the research date.

This was a read-only analysis of records and project code plus public research. No VOD was viewed or uploaded, no paid inference was run, and no new model performance was measured. Editorial improvements remain hypotheses until the same material is reviewed blind.
