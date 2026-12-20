# Video rendering, captions and delivery

## Audio encoding

New clip renders and rerenders, plus highlight drafts and final videos, encode AAC audio at a target of **128 kbps** for publishing compatibility. Actual average bitrate varies with the audio. Source downloads keep their acquisition quality, and existing rendered or scheduled files are not rewritten.

## Manual timeline in the review queue

**Trim clip** opens the original recording with start/end handles, precise source-time fields, **Start here**, **End here**, **Play selected range** and reset. Click the timeline to seek; arrow keys adjust a focused handle, with Shift for one-second steps. Speech timestamps are shown in blue, the selected range in green and existing speech cuts with stripes. Playback here shows the source before internal cuts and captions.

Timeline handles and playhead buttons snap outward to whole words. The start and end fields accept seconds with a comma or decimal point. Typed times are saved to the nearest microsecond. If a typed edge falls inside a word, its caption covers the portion kept in the clip.

Extensions use only the already downloaded, aligned footage and canonical transcript coverage (usually about ten seconds around the clip). Refined captions keep their own coverage; Turbo and large-v3 timestamps are never mixed. The backend enforces those bounds, at least three seconds of output and valid existing joins. A trim that intersects a speech cut or removes a required neighboring word is rejected with an explanation; moving completely past a cut drops that cut. Manual extensions have no fixed 90-second cap within the available footage.

Saving reuses caption corrections, layout and encoding, recomputes pause trimming, and creates a render revision on the same queue item without ASR or LLM work. A previous preview remains available. Content approval is retained; readiness for posting must be checked again. Cut-undo history is cleared when the excerpt changes so undo cannot restore out-of-range speech. Cancel/reset do not alter saved media. No footage is downloaded merely by opening the dialog.

The review queue now supports **Needs more context**, with before/after directions and an optional note. The LLM can extend the existing moment into a new revision or keep the original with an explanation. See [context repair](context-repair.md) for queue behavior, model inputs and retry semantics.

## Optional Astra editing for new Shorts

Select OpenAI API and enable **Send shortlisted audio to GPT-Transcribe and edit with Astra**. Turbo still scans the whole recording locally. The first option sends only finalist audio to GPT-Transcribe. Astra gets numbered words, times, a second transcript and a little surrounding text. Enable **Also send the same audio to Astra to check speech and cuts** for full transcript replacement and local alignment. Video stays on this machine.

Each proposed clip has a default start and end. The editor sees at most 24 words within eight seconds on each side. Up to six seconds of that context per side can be included in the edit, bounded by neighboring candidates, pauses, phrase boundaries and a 90-second total. The rest is read-only text. Both transcript passes use the same editable interval. The editor can reject a clip, restore a missing setup or ending, trim the edges, or remove up to two unrelated passages. Source-word and timing checks protect the central moment and the minimum three-second duration.

With audio enabled, Astra returns the actual speech for each retained section. The local Turbo worker matches that text to the source recording. This is separate from the original full-stream transcript. Removed words stay available for undo. Uncertain timing, missing sections or unsafe joins keep the existing timed captions with a warning. Automatic pause shortening requires both a transcript gap and quiet audio, so a laugh between words can survive. Game sound may also keep a pause. The text-only editor keeps the original word clock and limited corrections.

The same Astra request can draft a Finnish title and post caption based on the retained speech. The posting draft is tied to the first render. It becomes available for an unchanged clip marked **Ready for posting**. Manual posting copy takes precedence. After a new revision, use the usual posting-copy controls. Generating a draft does not publish or schedule anything.

## Optional final transcription (8 September 2026)

New runs can enable **Refine selected clip captions with large-v3** after explicitly preparing that model (see [setup](setup.md)). It defaults off, and older saved runs keep their existing behavior. The option is disabled in the form until the pinned model is prepared; admission snapshots its manifest and never downloads weights.

The order is Turbo full-VOD ASR → discovery/verification → ranking and review limit → large-v3 selected-section ASR → rendering. Owned Turbo and local LLM processes have exited before large-v3 loads. All pending selected clips share one finite large-v3 child under the existing GPU lock; the child exits before this run starts rendering. Other jobs' ASR/local LLM stages use the same lock. External LLM services are not stopped, and unrelated jobs' encoding retains its existing concurrency behavior.

Each selected interval is extracted from the original full audio with up to ten seconds of context on either side, rather than transcribing the VOD again. CUDA FP16, unbatched beam-5 decoding produces Finnish words and source timestamps. ASR retains its existing VAD preprocessing; **pause cuts themselves still use transcript timestamps only**, with no audio-level detector. Raw results, timing diagnostics and runtime information live in `workdir/runs/<run_id>/final-asr/<fingerprint>/`. Fingerprints include source audio, pinned model manifest and decoding policy; individual section files include their source bounds. Interrupted passes reuse completed sections. A model/child failure stops the run for retry without silently reverting to Turbo captions.

The original Turbo transcript and LLM selection anchors remain unchanged for auditing. Each successful clip saves a separate `caption_transcript` containing large-v3 words, coverage and model/cache hashes. Those words drive captions and pause trimming, with output-relative caption timings still derived from the cut map. A cut crossing a new word can expand outward by at most 500 ms per edge, while retaining the 90-second maximum. Empty results or larger boundary disagreements hold that clip for a timing edit. New overlap diagnostics protect disputed speech as before.

Caption edits validate against the saved large-v3 words. The editor shows the available context range and allows changes within it; expanding beyond that range is rejected instead of mixing Turbo and large-v3 timings. Rerenders preserve this canonical transcription and the user's text edits, and do not load large-v3 again for already refined clips. A pending clip that never completed refinement first retries that step. This option applies to new runs, not a retroactive rewrite of existing exports. Real Finnish accuracy, timestamps and GPU performance still need evaluation on user-started runs.

Updated 8 September 2026: enabled pause trimming now uses transcript word gaps >=1.5 seconds with 300 ms padding on either side, without an audio-volume gate. Known timing conflicts and word spans are protected. Existing files/reviews are preserved; rerender creates a new revision. See [timestamp pacing](pacing-and-evaluation.md) and [the four-clip audit](audits/2026-09-08-review-calibration.md).

## Pacing and GPU update (7 September 2026)

New runs support conservative synchronized pause cuts and default to NVIDIA encoding. Existing saved settings are preserved; queue/editor controls apply the new behavior as a separate revision. Output-relative caption timing has a separate canonical-source artifact, and previous revision previews remain accessible. The minimum is now three seconds. See [pacing and evaluation](pacing-and-evaluation.md) for exact rules, limitations, and the isolated encoder benchmark command. This supersedes historical contiguous-only and CPU-only statements below.

## Current implementation (2026-09-07)

- Final output is 9:16, 1080×1920, constant 30 fps, H.264/AAC. Keep 30 fps for the speech-first baseline to limit encoding work and file size; 60 fps is a future option if smoother gameplay becomes a priority.
- Camera height is adjustable from 192 to 1728 pixels; gameplay gets the rest of the 1920-pixel output. Existing presets default to the original 608/1312 split. Each panel can fill its area with a centered crop, or show the entire selection with black bars. Neither stretches the image.
- Select Camera or Gameplay, drag inside its crop to move it, and drag a corner to resize it. Arrow keys move one source pixel; Shift moves ten. Draw outside the existing crops or use **Redraw selected crop** to replace a selection; Escape cancels an active drag. Each crop supports freeform, output-panel shape, 16:9, 4:3, 1:1 and 9:16. The vertical preview uses the renderer's even-pixel crop rounding (scaler rounding can differ by a pixel). Use a frame from the actual recording without surrounding player borders.
- In **Edit**, pause the source player and click **Use this frame for layout**. This captures the video's own pixel area and loads that clip's saved crops. Adjust the camera and gameplay regions, check the preview, save the preset, then return to **Save and render revision**. The editor selects the clip's existing preset when opened and the newly saved preset after calibration.
- Saving with the same name replaces the preset, ignoring surrounding whitespace and letter case. Duplicate names from older saves collapse on replacement. **Delete preset** removes the preset and its screenshot after confirmation; existing runs and clips keep their stored composition snapshots. A different name creates a separate preset.
- Select or drop a screenshot to load it. Saving stores a compressed local JPEG copy and the original filename in the project database, separate from render snapshots; original dimensions are retained for crop validation and pixel snapping. Browsers do not expose the original disk path. Loading a preset restores its image, and the browser remembers the last selected preset across reloads. Old presets without an image need a screenshot once before saving.
- Captions use short phrases of up to four words / approximately 30 characters, balanced across at most two lines. Bold Arial has a base size of 86 (formerly 58), white text, bright lilac-purple (`#C084FC`) current-word highlighting, black outline and shadow. Unusually long lines reduce size using a conservative character-width estimate, not font measurement; long Finnish compounds still generate review warnings. SRT remains plain phrase captions, while ASS contains the highlighting. Word timestamps remain the source of truth; pauses inside a phrase are neutral. Overlaps use one visible phrase and at most one highlighted word at a time. ASS timing resolution is 10 ms; final output samples this at 30 fps.
- The highlighting approach was compared with `video-generator/src/video_generator/media.py:write_ass`. This implementation emits non-overlapping events instead of stacking a full phrase per active word, avoiding doubled captions when ASR timestamps overlap. It preserves the recorded words and does not use the other project's TTS reconciliation.
- Caption speed, uncertain transcription, unconfirmed speaker/layout and scene-change warnings are advisory. Successfully encoded and technically validated files are **ready**, with warnings retained in metadata and UI, and are promoted to `workdir/ready/<clip_id>/<revision>/short.mp4`. Invalid media, failed download/alignment, bad crop bounds or failed encoding remain held because a usable export could not be verified.
- **Retry render** on a held clip or **Render new revision** on a ready clip runs only the media delivery work, reusing a verified downloaded section when possible. It does not redo transcription or LLM selection. Existing exports are preserved under their previous revision. Browser preview URLs include the current revision to refresh the picture.

Restart the app and reload the page to use the updated layout controls. Verification covers offline Python tests, Node geometry/editor checks, browser save/replace/restore and drag interactions, and a synthetic frame rendered through FFmpeg. No user media, inference, or existing runtime presets were used for these checks; verify your composition against its actual recording before rendering a revision.

The sections below retain the broader original design. The current implementation above supersedes its former camera-padding, phrase-only caption and warning-based export-hold rules; proposed loudness normalization, font measurement and other unimplemented checks below are not claimed to have shipped.

For the implemented range-cut, audio-alignment and retry behavior, see [the 2026-09-06 media fixes](clip-fixes.md). The sections below retain the original broader design; they do not establish that every proposed QC/processing feature has shipped.

## Range acquisition and exact source timing

Download a candidate's interval plus ten seconds of handles on each side, clamped to the VOD bounds. Merge overlapping requested ranges from the same VOD when doing so reduces repeated transfer. Limit initial source quality to the best available at or below 1080p; do not download 4K just to create a cropped phone video without a measured benefit. Preserve the original full audio only as the discovery/alignment reference; use the downloaded section's matching audio for the finished video.

yt-dlp/FFmpeg range requests may retrieve surrounding keyframes or whole transport fragments. Some representations or servers may transfer more than requested. Track downloaded bytes and stop an unexpectedly unbounded fetch; **do not silently fall back to downloading the full VOD**. Refresh expired format URLs and retry within the job limits. Partial download feasibility is a milestone-0 experiment, not an assumption proven by metadata access.

Keep requested start/end, actual probed stream timestamps, selected format IDs, source dimensions/frame rate, acquisition tool versions and a verified mapping from the local section to canonical VOD time. Use FFprobe for streams/duration/PTS and compare distinctive audio from the section against the retained full audio at two positions. A bounded waveform correlation or equivalent audio match can estimate a fixed shift; silence/repetition with ambiguous matches must fail verification. If start/end matches disagree beyond tolerance, do not hide drift by moving captions.

```text
source_time_us = section_local_time_us + verified_section_origin_us
local_trim_start_us = clip_source_start_us - verified_section_origin_us
output_time_us = source_time_us - clip_source_start_us
```

These maps include container start-time normalization and codec delay handling. A requested `--download-sections` start value is not itself a measured section origin. If the request already produces correctly trimmed/normalized media, verify that fact and use it; do not subtract a second guessed offset.

Decode and re-encode the final exact cut. [FFmpeg's seeking documentation](https://ffmpeg.org/ffmpeg.html) explains why input seeks can begin at an earlier seek point and how transcoding with accurate seek discards that lead-in; stream copy can preserve it. Validate the chosen invocation with beginning/middle/end fixtures and actual VOD audio rather than relying on an apparently correct duration alone.

## Two-panel vertical layout

Default canvas: 1080×1920, square pixels, 30 fps constant output, H.264/yuv420p and AAC 48 kHz audio. Initial panel split: 1080×608 camera above 1080×1312 gameplay. The split is a starting visual choice, adjustable during preset calibration.

```text
┌──────────────────────────┐
│                          │
│       CAMERA PANEL       │  608 px
│                          │
├──────────────────────────┤
│                          │
│                          │
│     GAMEPLAY PANEL       │  1312 px
│                          │
│   readable captions      │
│                          │
└──────────────────────────┘
         1080 px
```

For each layout preset, save a normalized source camera rectangle and gameplay rectangle, plus per-panel fill/fit behavior and a caption-safe region. Resolve to even integer pixel dimensions after probing orientation/display size; reject out-of-bounds or too-small rectangles. Camera is fitted with preserved aspect ratio and padding when needed, so filling a wide top panel does not silently cut off the face. Gameplay normally fills its panel using an explicitly previewed center crop. Do not stretch either panel.

The source camera can be embedded in a corner of the game picture. Define the gameplay crop so it does not show a distracting second copy of the face. If this cannot be achieved without losing the useful scene, use a saved alternative layout. Face-off/BRB/fullscreen-browser scenes are not automatically valid camera presets.

Calibration workflow: extract representative frames from an acquired short section → drag camera/gameplay rectangles → see the vertical preview → save the preset for that VOD or a confirmed era of recordings. Recheck start/middle/end frames of each selected clip for scene changes. Geometric checks and scene-change heuristics cannot prove the rectangle contains Juha; bootstrap presets need actual visual review, and suspicious changes route to attention. A known preset can thereafter render automatically without per-clip approval.

Compile one deterministic filter graph: exact trim/reset timestamps → split the same decoded source → crop/scale/pad each panel → stack → render captions → encode. Trim/reset the corresponding audio against the same verified source interval. The [FFmpeg filter reference](https://ffmpeg.org/ffmpeg-filters.html) covers the necessary crop, scale, pad, stack, trim, timestamp and subtitle primitives. FFmpeg is sufficient; MoviePy, Remotion, a face tracker and a scene-generation engine are unnecessary for this template.

## Finnish captions

Burn readable Finnish captions into the primary `short.mp4` and also emit editable SRT plus a word-timing JSON artifact. One canonical caption track drives both. An optional clean MP4 can be added later if needed; do not double storage by default.

Start from the chosen words in the canonical transcript. Refine shortlisted audio with the selected accuracy profile when necessary, then verify correspondence against the original words/audio. Do not automatically accept every difference from a second ASR pass: changed negation, names, numbers or apparent speaker identity need attention. Keep raw transcript, proposed corrections and accepted caption text distinct. Manual edits create a new caption revision.

Refinement must respect the [GPU lifecycle](models-and-providers.md): unload the discovery/verifier LLM, load ASR once for all selected ranges requiring refinement, then unload ASR. Any subsequent text reverification reloads the LLM only after ASR exit. Routine captions may use the original word track without this extra phase. Never retain Whisper in memory during Gemma inference for the convenience of later caption work.

Rules for the first caption style:

- Preserve Finnish characters, spoken register and meaningful repetitions. Sentence casing/punctuation may improve readability, but do not rewrite the opinion or translate English game terms automatically.
- Group short phrases, typically 3–6 words, at most two lines. Finnish compound words make word count insufficient: use measured font widths inside the caption region and a provisional reading-speed ceiling around 20 characters/second.
- Prefer cues around 0.8–3 seconds where speech allows. Do not stretch a cue through a long silence to hit a minimum. Flag bursts that cannot remain readable without omitting speech.
- Use a bundled/licensed font with Finnish glyphs, high contrast, outline/shadow and a calibrated safe region away from the face, bottom controls and right-side controls. Platform overlays vary; inspect at phone size rather than claiming one universal safe margin.
- Phrase captions are the first baseline. Word highlighting via ASS is an optional style only after word timing proves good enough.
- Escape ASS control syntax in literal spoken text. Keep filter scripts/relative paths in a controlled working directory so Windows drive-colon and quoting issues do not corrupt subtitle arguments.

Convert timing only once: `caption_output_us = source_word_us - clip_source_start_us`. Clip cues to the final output interval, preserve order, and never include context words outside the cut. If a later editing feature removes pauses, it will require a new piecewise time map; this version does not remove them.

Use the small caption/QC techniques in video-generator as references, not its narrated-script pipeline. This project has recorded speech as the authority; there is no original TTS script to force ASR words to match.

## Audio treatment and editorial exceptions

Keep original delivery and the section's original mixed track. Apply measured two-pass loudness normalization conservatively (initial target −16 LUFS integrated, true peak ≤−1.5 dBTP) only after checking that gain does not make game noise distracting. Those targets are our starting delivery choices, not YouTube requirements. No voice synthesis, background music addition or automatic source separation in v1.

Music, a voice call or a played video can remain in the mixed recording. Speech confidence does not prove that the voice is Juha or that background music is clear for reuse. Flag apparent attribution/music problems for inspection; do not claim to solve them with volume normalization.

YouTube currently categorizes eligible square/vertical uploads up to three minutes as Shorts. Its help page also states that Shorts over one minute with an active Content ID claim are blocked globally. The 20–90-second default is therefore an editorial range, not a claim that 60 seconds is the maximum; longer music-bearing clips particularly need inspection before Juha publishes. See [YouTube Shorts guidance](https://support.google.com/youtube/answer/15424877?hl=en).

## QC and automatic ready-folder promotion

Before promoting a delivery:

1. Fully decode it and probe expected streams, dimensions, pixel format, frame rate, duration and seekability; reject truncated/empty/corrupt files and missing audio.
2. Verify requested source words are retained, start/end audio mapping is consistent, and A/V duration agreement is within 100 ms (initial tolerance). For known timing fixtures use tighter frame-based checks.
3. Check caption bounds, glyph rendering, line width, clipping, cue order and word coverage. Compare audible word onset to caption timing on the benchmark; an SRT parser passing alone does not establish sync.
4. Inspect sampled frames for invalid/black panels or likely scene changes. Emit a contact sheet for layout diagnosis. An automated pass does not certify face framing or editorial appeal.
5. Recheck editorial/context flags and current recipe revision. An obsolete render cannot overwrite the active clip.

Automatic promotion requires: the verifier's editorial gate passes; source timing and delivery QC pass; the assigned layout preset was calibrated for this source/era; and there is no detected scene/layout uncertainty. Preset mismatch, suspected camera-off/BRB/fullscreen/browser content or an uncalibrated camera/gameplay region becomes `needs_layout`, not ready. Speaker status must be `primary_verified`, or `primary_assumed` with the source-profile basis and absence of contrary evidence defined in [discovery.md](discovery.md); other/mixed/unknown outcomes cannot promote automatically. These are explicit technical/layout checks and bounded editorial judgments, not a guarantee that automation understands every frame or voice. Routine successful output requires no approval dialog. Material uncertainty produces a specific held state and fix action. Zero deliverable clips is preferable to padding the ready folder with broken ones.

Proposed delivery package:

```text
ready/<clip_id>/<revision>/
  short.mp4
  captions.srt
  captions.words.json
  metadata.json       # source ID/link/date, exact interval, title and revisions
  title.txt           # proposed Finnish title, faithful to the clip
```

Stage the whole package in a temporary directory and atomically rename it on the same volume after validation, then register it in SQLite. Recovery verifies/reconciles a package if the process died between rename and DB commit. Repeating an identical render is idempotent. Preserve previous exports; when an edit becomes current, remove the superseded revision from the active ready listing by moving/registering it under clip history, without deleting it. Already manually published records remain attached to their exact revision.

The single-video Run action advances through all these stages automatically and writes `ready/runs/<run_id>.json` as its output index. Include the selected VOD, completed/partial coverage, delivered package paths and held/rejected counts. A zero-clips result still gets a completed outcome/index; do not create empty fake MP4 packages. The configured output directory replaces the `ready/` root, and destination-side staging preserves atomic promotion across volumes. The UI exposes that run's results and Open output folder; it does not require candidate approval or start the next VOD.

The ready folder is an inventory, not an automatic publishing queue. The UI may suggest an order with topic variety and let Juha mark files published. A future one-per-day publication scheduler would be a separate feature requiring explicit publishing authorization and channel decisions.
