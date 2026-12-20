"""Shorten internal transcript gaps while preserving word spans and speech margins."""

from __future__ import annotations

from .contracts import MIN_CLIP_US


def plan(start, end, words, timing_issues=(), *, enabled=True, speech_cuts=(), quiet=None):
    # Merge occupied word spans, including nested ASR overlaps, before finding gaps.
    occupied = []
    for word in sorted(words, key=lambda w: w.start_us):
        a, b = max(start, word.start_us), min(end, word.end_us)
        if b <= a:
            continue
        if occupied and a <= occupied[-1][1]:
            occupied[-1][1] = max(occupied[-1][1], b)
        else:
            occupied.append([a, b])
    removed = []
    for left, right in zip(occupied, occupied[1:]):
        gap_start, gap_end = left[1], right[0]
        if (
            not enabled
            or gap_end - gap_start < 1500000
            or any(i["start_us"] < gap_end and i["end_us"] > gap_start for i in timing_issues)
        ):
            continue
        # A transcript gap can contain a laugh, a gasp or a teammate. When measured
        # audio is available, shorten only its quiet portions, keeping both margins.
        for a, b in (quiet if quiet is not None else [(gap_start, gap_end)]):
            first, last = max(a, gap_start), min(b, gap_end)
            if last - first >= 1500000:
                removed.append([first + 300000, last - 300000])
    silence_removed = list(removed)
    for a, b in speech_cuts:
        if not start < a < b < end or any(w.start_us < a < w.end_us or w.start_us < b < w.end_us for w in words):
            raise ValueError("A speech cut crosses retained speech or the clip boundary.")
    removed = []
    for a, b in sorted([*silence_removed, *speech_cuts]):
        if removed and a <= removed[-1][1]:
            removed[-1][1] = max(removed[-1][1], b)
        else:
            removed.append([a, b])
    retained, cursor = [], start
    for a, b in removed:
        if a < cursor or b <= a:
            raise ValueError("Silence edits overlap; keep this clip's original pacing.")
        retained.append([cursor, a])
        cursor = b
    retained.append([cursor, end])
    duration = sum(b - a for a, b in retained)
    if duration < MIN_CLIP_US:
        if speech_cuts:
            raise ValueError("The combined speech and silence cuts leave less than three seconds.")
        retained, removed, duration = [[start, end]], [], end - start
    offset, spans = 0, []
    for a, b in retained:
        spans.append({"source_start_us": a, "source_end_us": b, "output_start_us": offset})
        offset += b - a
    return {
        "version": 2,
        "method": "transcript_gaps",
        **({"quiet_intervals": quiet} if quiet is not None else {}),
        "minimum_gap_us": 1500000,
        "margin_us": 300000,
        "retained": spans,
        "removed": removed,
        "output_duration_us": duration,
        **({"version": 3, "method": "speech_cuts_and_transcript_gaps",
            "speech_removed": list(speech_cuts), "silence_removed": silence_removed} if speech_cuts else {}),
    }


def retime(words, edit_plan):
    result = []
    for word in words:
        if any(a <= word.start_us and word.end_us <= b for a, b in edit_plan.get("speech_removed", [])):
            continue
        for span in edit_plan["retained"]:
            if span["source_start_us"] <= word.start_us and word.end_us <= span["source_end_us"]:
                shift = span["output_start_us"] - span["source_start_us"]
                result.append(
                    word.model_copy(update={"start_us": word.start_us + shift, "end_us": word.end_us + shift})
                )
                break
        else:
            raise ValueError("A silence edit would remove speech. Keep the original pacing.")
    return result


def filters(edit_plan, origin_us):
    spans = edit_plan["retained"]
    start = spans[0]["source_start_us"]
    end = spans[-1]["source_end_us"]
    keep = "+".join(
        f"gte(t,{(s['source_start_us'] - start) / 1e6:.6f})*lt(t,{(s['source_end_us'] - start) / 1e6:.6f})"
        for s in spans
    )
    shifts = (
        "+".join(f"{(b - a) / 1e6:.6f}*gte(T,{(b - start) / 1e6:.6f})" for a, b in edit_plan["removed"])
        or "0"
    )
    # Compress the video timeline once; concatenating A/V segments pads each audio seam to a frame.
    parts = [
        f"[0:v]trim=start={(start - origin_us) / 1e6:.6f}:duration={(end - start) / 1e6:.6f},setpts=PTS-STARTPTS,select='{keep}',setpts='PTS-({shifts})/TB'[cutv]"
    ]
    if len(spans) > 1:
        parts.append(f"[0:a]asplit={len(spans)}" + "".join(f"[sa{i}]" for i in range(len(spans))))
    for i, span in enumerate(spans):
        a = (span["source_start_us"] - origin_us) / 1e6
        duration = (span["source_end_us"] - span["source_start_us"]) / 1e6
        ainput = f"sa{i}" if len(spans) > 1 else "0:a"
        fade = ""
        if i:
            fade += "afade=t=in:d=0.005,"
        if i < len(spans) - 1:
            fade += f"afade=t=out:st={duration - 0.005:.6f}:d=0.005,"
        parts.append(
            f"[{ainput}]atrim=start={a:.6f}:duration={duration:.6f},asetpts=PTS-STARTPTS,{fade}aresample=48000[pa{i}]"
        )
    if len(spans) > 1:
        parts.append("".join(f"[pa{i}]" for i in range(len(spans))) + f"concat=n={len(spans)}:v=0:a=1[a]")
    else:
        parts.append("[pa0]anull[a]")
    return ";".join(parts) + ";"
