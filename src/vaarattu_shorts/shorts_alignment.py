"""Time Astra's retained speech against source audio without asking it for a word clock."""

from __future__ import annotations

import hashlib
import json
import sys
import wave
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from . import tighten, transcribe
from .contracts import Word
from .models import model_path
from .processes import run_tool, waiting_lock
from .shorts_editor import normalized
from .storage import atomic_json, digest
from .youtube import pcm


class UncertainAlignment(ValueError):
    """The replacement cannot be placed reliably on this excerpt."""


def quiet_intervals(samples, offset):
    # 20 ms frames, a conservative ceiling for signed 16-bit mono audio. In a noisy
    # game the safe result may be no removable silence at all.
    frames = samples[: len(samples) // 320 * 320].astype(np.float32).reshape(-1, 320)
    rms = np.sqrt(np.mean(frames**2, axis=1))
    edges = np.flatnonzero(np.diff(np.r_[False, rms < 100, False]))
    return [
        (offset + int(a) * 20000, offset + int(b) * 20000)
        for a, b in zip(edges[::2], edges[1::2])
        if b - a >= 15
    ]


def anchors(words, tokens):
    old = [normalized(w["text"]) for w in words]
    new = [normalized(t) for t in tokens]
    matches = SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks()
    pairs = [(a + i, b + i) for a, b, n in matches for i in range(n) if old[a + i]]
    if not pairs or len(pairs) < 0.32 * max(len(old), len(new)):
        raise UncertainAlignment("Too little shared speech.")
    return pairs


def windows(start, end, words, tokens, pairs):
    # The encoder accepts at most 30 s. Split at matching neighboring words, favoring
    # actual phrase gaps. Never estimate a split from the number of characters.
    first = 0
    while end - start > 26000000:
        options = []
        for (i, j), (k, m) in zip(pairs, pairs[1:]):
            if k != i + 1 or m != j + 1 or m <= first:
                continue
            left, right = words[i]["end_us"], words[k]["start_us"]
            edge = (left + right) // 2
            if left <= right and 6000000 <= edge - start <= 23000000:
                options.append((min(right - left, 1200000), edge, m))
        if not options:
            raise UncertainAlignment("No reliable phrase boundary.")
        _, edge, stop = max(options)
        yield start, edge, tokens[first:stop]
        start, first = edge, stop
    yield start, end, tokens[first:]


def force_words(model, tokenizer, samples, start, end, tokens, quiet, hints):
    from faster_whisper.audio import pad_or_trim

    encoded = [tokenizer.encode(" " + token) for token in tokens]
    ids = [t for group in encoded for t in group]
    if not ids or len(ids) > 400 or len(samples) < 1600:
        raise UncertainAlignment("Unsupported phrase length.")
    features = model.feature_extractor(samples.astype(np.float32) / 32768)
    aligned = model.find_alignment(tokenizer, [ids], model.encode(pad_or_trim(features)), features.shape[-1])
    if not aligned or not aligned[0]:
        raise UncertainAlignment("No timing returned.")
    # Whisper can split punctuation into separate entries. Reassemble exactly the
    # submitted words, including their spelling and punctuation.
    parts = iter(aligned[0])
    words = []
    for index, (text, group) in enumerate(zip(tokens, encoded)):
        count = 0
        while count < len(group):
            part = next(parts, None)
            if not part or not part["tokens"]:
                raise UncertainAlignment("Incomplete word timing.")
            if count == 0:
                a = start + round(float(part["start"]) * 1e6)
            count += len(part["tokens"])
            b = min(end, start + round(float(part["end"]) * 1e6))
        if not group or count != len(group):
            raise UncertainAlignment("Ambiguous word boundary.")
        for lft, rgt in quiet:
            if lft - 60000 <= a < rgt < b - 60000:
                a = rgt
            if a + 60000 < lft < b <= rgt + 60000:
                b = lft
        # DTW occasionally assigns an entire laugh to the following word. Only
        # narrow a stretched interval when both readings agree on that word.
        hint = hints.get(index)
        if b - a > 2200000 and hint:
            a = max(a, hint["start_us"] - 120000)
            b = min(b, hint["end_us"] + 120000)
        # One very short token can share its time step with the preceding word.
        if a == b and len(text) <= 4 and words and words[-1]["end_us"] == a:
            width = min(60000, (a - words[-1]["start_us"]) // 3)
            if width >= 20000:
                a -= width
                words[-1]["end_us"] = a
        if not 0 < b - a <= 2200000:
            raise UncertainAlignment("Implausible word duration.")
        words.append(dict(text=text, start_us=a, end_us=b))
    return words


def align_clip(model, audio, body):
    from faster_whisper.tokenizer import Tokenizer

    tokenizer = Tokenizer(model.hf_tokenizer, model.model.is_multilingual, task="transcribe", language="fi")
    with wave.open(audio, "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Expected a 16 kHz mono recording.")
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
    start, end = body["start_us"], body["end_us"]
    quiet = quiet_intervals(samples, start)
    result = {"quiet_intervals": [[a, b] for a, b in quiet if b - a >= 1500000]}
    texts = body["astra_transcript"].split("|")
    cuts = sorted(body.get("speech_cuts", []), key=lambda c: c["start_us"])
    if len(texts) != 1 + len(cuts):
        return {**result, "error": "Transcript sections do not match the cuts."}
    edges = [(start, start), *((c["start_us"], c["end_us"]) for c in cuts), (end, end)]
    aligned = []
    try:
        for text, (_, a), (b, _) in zip(texts, edges, edges[1:]):
            original = [w for w in body["words"] if a <= w["start_us"] and w["end_us"] <= b]
            tokens = text.split()
            pairs = anchors(original, tokens)
            section = []
            for left, right, phrase in windows(a, b, original, tokens, pairs):
                sound = samples[round((left - start) * 0.016) : round((right - start) * 0.016)]
                hints = {j - len(section): original[i] for i, j in pairs}
                section.extend(force_words(model, tokenizer, sound, left, right, phrase, quiet, hints))
            errors = [abs(original[i]["start_us"] - section[j]["start_us"]) for i, j in pairs]
            if np.median(errors) > 350000 or np.percentile(errors, 90) > 850000:
                raise UncertainAlignment("Timing drift at shared words.")
            aligned.extend(section)
    except UncertainAlignment as exc:
        return {**result, "error": str(exc)}
    return {**result, "words": aligned}


def apply(body, result):
    original = {**body, "quiet_intervals": result["quiet_intervals"]}
    transcript = original.pop("astra_transcript")
    try:
        if result.get("error"):
            raise UncertainAlignment(result["error"])
        words = [Word(id=f"a_{i:05d}", **w).model_dump() for i, w in enumerate(result["words"])]
        if [w["text"] for w in words] != transcript.replace("|", " ").split():
            raise UncertainAlignment("Transcript changed during alignment.")
        cuts = body.get("speech_cuts", [])
        removed = {key for cut in cuts for key in cut["word_ids"]}
        words.extend(w for w in body["words"] if w["id"] in removed)
        words.sort(key=lambda w: w["start_us"])
        if any(
            a["end_us"] > b["start_us"] for a, b in zip(words, words[1:]) if not {a["id"], b["id"]} <= removed
        ):
            raise UncertainAlignment("Overlapping words.")
        refined = transcribe.apply_refinement(
            original,
            {
                "profile": "Astra + Turbo",
                "start_us": body["start_us"],
                "end_us": body["end_us"],
                "words": words,
                "timing_issues": body.get("transcript_timing_issues", []),
                "fingerprint": result["fingerprint"],
                "language": "fi",
            },
        )
        if cuts:
            proposals = [tighten.Cut(**{k: c[k] for k in tighten.Cut.model_fields}) for c in cuts]
            updated = tighten.resolve({**refined, "speech_cuts": []}, proposals)
            for old, new in zip(cuts, updated):
                for key in ("start_us", "end_us"):
                    left, right = sorted((old[key], new[key]))
                    if right - left > 150000 and not any(
                        a <= left and right <= b for a, b in result["quiet_intervals"]
                    ):
                        raise UncertainAlignment("A join moved outside verified silence.")
            refined["speech_cuts"] = updated
        # The fallback corrections refer to the old word IDs.
        refined.pop("caption_corrections", None)
        refined.pop("caption_correction_pass", None)
        return refined
    except ValueError as exc:
        return {
            **original,
            "caption_warning": "Couldn’t match the new captions to the audio. Kept the timed captions.",
            "caption_error": str(exc),
        }


def refine(settings, source, clips, folder, check):
    """Use one owned GPU session for the entire shortlist. Cache only timing results."""
    model = model_path(settings, "turbo")
    manifest = digest(model / "manifest.json")
    folder.mkdir(parents=True, exist_ok=True)
    chunks = []
    try:
        for clip in clips:
            check()
            body = clip["body"]
            inputs = {
                k: body[k]
                for k in ("start_us", "end_us", "words", "speech_cuts", "astra_transcript")
                if k in body
            }
            key = hashlib.sha256(
                json.dumps(["alignment-v1", manifest, inputs], sort_keys=True).encode()
            ).hexdigest()
            audio = folder / f"{key}.wav"
            output = folder / f"{key}.json"
            chunks.append(dict(audio=str(audio), output=str(output), alignment=inputs, fingerprint=key))
            if not output.exists():
                pcm(
                    settings,
                    source,
                    audio,
                    body["start_us"] / 1e6,
                    (body["end_us"] - body["start_us"]) / 1e6,
                    check,
                )
        missing = [c for c in chunks if not Path(c["output"]).exists()]
        if missing:
            with waiting_lock(settings.work / "gpu.lock", "Local\\VaarattuShortsGpu", check):
                request = folder / "alignment-request.json"
                atomic_json(request, {"model": str(model), "profile": "turbo", "chunks": missing})
                run_tool(
                    [sys.executable, "-m", "vaarattu_shorts.asr_child", request],
                    settings,
                    folder,
                    "alignment",
                    check,
                    timeout=600,
                )
        for clip, chunk in zip(clips, chunks):
            check()
            result = json.loads(Path(chunk["output"]).read_bytes())
            if result["fingerprint"] != chunk["fingerprint"]:
                raise ValueError("The saved caption timing changed. Retry this run.")
            yield clip, apply(clip["body"], result)
    finally:
        for chunk in chunks:
            Path(chunk["audio"]).unlink(missing_ok=True)
