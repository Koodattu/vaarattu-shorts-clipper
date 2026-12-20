import numpy as np
import pytest

from vaarattu_shorts import shorts_alignment as alignment, shorts_editor, tighten


def words(text):
    return [
        dict(id=f"w{i}", start_us=i * 500000, end_us=(i + 1) * 500000, text=t)
        for i, t in enumerate(text.split())
    ]


def test_window_offers_adjacent_speech_without_automatically_publishing_it():
    source = words("Vanha. Luulin että tämä olisi helppo mutta kuolin heti. Uusi aihe.")
    item = dict(review_rank=1, start_us=1500000, end_us=4000000, candidate=dict(idea_word_id="w7"))
    start, end, excerpt, data = shorts_editor.edit_window(item, source, [item])
    assert (start, end) == (500000, 4500000)
    assert data["core"] == ["2=tämä", "6=kuolin"]
    assert data["before"] == "Vanha." and data["after"] == "Uusi aihe."
    assert data["anchor"] == "6=kuolin"
    assert [w["text"] for w in excerpt][-1] == "heti."
    edit = shorts_editor.Edit(
        clip=1,
        keep=True,
        first=None,
        last="7=heti.",
        remove=[],
        reason="Testi",
        post=None,
        keep_pauses=False,
        fixes=[],
    )
    resolved = shorts_editor.resolve_edges(edit, {"input": data})
    assert (resolved.first, resolved.last) == ("2=tämä", "7=heti.")


def test_window_respects_short_limit_and_neighbor():
    source = words("sana " * 200)
    item = dict(review_rank=1, start_us=4000000, end_us=92000000, candidate=dict(idea_word_id="w15"))
    other = dict(start_us=0, end_us=4000000)
    start, end, _, data = shorts_editor.edit_window(item, source, [item, other])
    assert (start, end) == (4000000, 93000000)
    assert data["core"][0] == "0=sana"


def test_offer_one_delayed_retort_even_after_a_full_stop():
    source = words("Tämä on valmis. Ei ollut. Seuraava aihe.")
    for w in source[3:]:
        w["start_us"] += 1500000
        w["end_us"] += 1500000
    item = dict(review_rank=1, start_us=0, end_us=1500000, candidate=dict(idea_word_id="w1"))
    _, end, excerpt, data = shorts_editor.edit_window(item, source, [])
    assert end == 4000000
    assert data["core"][-1] == "2=valmis."
    assert excerpt[-1]["text"] == "ollut."
    assert data["after"] == "Seuraava aihe."


def test_measured_silence_excludes_laughter():
    audio = np.zeros(48000, dtype=np.int16)
    audio[16000:32000] = 900
    assert alignment.quiet_intervals(audio, 1000000) == [(1000000, 2000000), (3000000, 4000000)]


def test_long_audio_windows_cover_text_once_and_never_split_a_word():
    source = words(" ".join(f"w{j}" for j in range(120)))
    tokens = [w["text"] for w in source]
    parts = list(alignment.windows(0, 60000000, source, tokens, alignment.anchors(source, tokens)))
    assert [t for _, _, ts in parts for t in ts] == tokens
    assert all(a % 500000 == b % 500000 == 0 and b - a <= 26000000 for a, b, _ in parts)
    with pytest.raises(alignment.UncertainAlignment):
        alignment.anchors(source, ["ei", "samaa", "puhetta"])


def test_alignment_replaces_all_spoken_words_and_keeps_cuts_undoable():
    original = words("tämä peli on joo joo se on tosi vaikee")
    body = dict(
        start_us=0,
        end_us=4500000,
        words=original,
        astra_transcript="Tää peli on | se on tosi vaikea",
        caption_corrections=[{"obsolete": True}],
        trim_silence=True,
    )
    cuts = tighten.resolve(body, [tighten.Cut(start_word_id="w3", end_word_id="w4", reason="Sivupolku")])
    body.update(speech_cuts=cuts, speech_cut_history=[[]])
    replacement = words("Tää peli on joo joo se on tosi vaikea")
    timed = [{k: v for k, v in w.items() if k != "id"} for w in replacement if w["id"] not in ("w3", "w4")]
    result = alignment.apply(body, dict(words=timed, quiet_intervals=[], fingerprint="test"))
    assert [w["text"] for w in result["words"]] == [w["text"] for w in replacement]
    assert "caption_corrections" not in result
    assert result["caption_transcript"]["words"] == result["words"]
    assert tighten.intervals(result) == [[1500000, 2500000]]
    assert tighten.intervals(tighten.undo(result)) == []
    assert body["words"] == original


def test_mismatched_transcript_falls_back_without_losing_the_original():
    original = words("Mä en sanonut noin")
    body = dict(words=original, start_us=0, end_us=4000000, astra_transcript="Mä en sanonut noin")
    result = alignment.apply(body, dict(words=[], quiet_intervals=[], fingerprint="test"))
    assert result["words"] == original and result["caption_warning"]
    assert "caption_transcript" not in result
