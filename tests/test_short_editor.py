import json

import httpx
import pytest

from vaarattu_shorts import caption_correction, selection, shorts_editor as editor, tighten
from vaarattu_shorts.llm import ASTRA, Evaluator, ModelAnchorError, rates
from vaarattu_shorts.pipeline import Pipeline
from vaarattu_shorts.evaluation import review_history


def test_background_dialogue_cannot_take_a_review_slot():
    text = "You are the one who will save us from the darkness of the world"
    item = {
        "eligible": True,
        "start_us": 0,
        "end_us": 8000000,
        "candidate": {
            "outcome": "accept",
            "flags": [],
            "idea_word_id": "w0",
            "scores": dict(substance=4, opening=4, standalone=4, payoff=4, fidelity=4),
        },
    }
    words = [dict(text=text, start_us=0, end_us=8000000)]
    result = selection.prioritize({"verified": [item]}, words, None)
    assert not result["verified"][0]["review_selected"]
    item["candidate"]["flags"] = ["creator_response"]
    assert selection.prioritize({"verified": [item]}, words, None)["verified"][0]["review_selected"]


def test_astra_price_and_ordinary_luna_price():
    assert rates("openai", model="gpt-6.3-astra") == (8, 40)
    assert rates("openai", model="gpt-6-luna") == (0.10, 0.50)


def sample_body():
    tokens = "No hei tää ongelma vie tunnin piti hakee kahvia ja nyt ratkaisu toimii".split()
    return dict(
        start_us=0,
        end_us=len(tokens) * 600000,
        selection={"idea_word_id": "w3"},
        words=[
            dict(id=f"w{i}", start_us=i * 600000, end_us=i * 600000 + 500000, text=t)
            for i, t in enumerate(tokens)
        ],
        trim_silence=True,
    )


def decision(**kwargs):
    data = dict(
        clip=1,
        keep=True,
        reason="Selkeä esimerkki",
        post=None,
        first=None,
        last=None,
        remove=[],
        fixes=[],
        keep_pauses=False,
    )
    return editor.Edit(**{**data, **kwargs})


def test_edits_preserve_word_clock_and_undo():
    body = sample_body()
    plan = decision(
        first="2=tää",
        remove=[dict(first="6=piti", last="8=kahvia")],
        keep_pauses=True,
        fixes=[
            dict(original="5=tunnin", word="minuutin"),
            dict(original="3=ongelma", word="loma"),
            dict(original="4=tunnin", word="minuutin"),
        ],
    )
    result = editor.apply_edit(body, plan, "tää ongelma vie minuutin")
    assert result["start_us"] == 1150000
    assert result["words"][3] == {**body["words"][5], "text": "minuutin"}
    assert result["words"][1:3] == body["words"][3:5]
    assert result["trim_silence"] is False
    assert tighten.intervals(result) == [[3550000, 5350000]]
    assert tighten.intervals(tighten.undo(result)) == []
    assert caption_correction.undo(result)["words"] == body["words"][2:]


@pytest.mark.parametrize(
    "changes",
    [
        dict(first="1=No"),
        dict(first="4=vie"),
        dict(last="3=ongelma"),
        dict(remove=[dict(first="6=piti", last="7=kahvia")]),
        dict(remove=[dict(first="2=tää", last="5=tunnin")]),
    ],
)
def test_bad_tags_and_unsafe_cuts_never_reach_render(changes):
    with pytest.raises(ModelAnchorError):
        editor.apply_edit(sample_body(), decision(**changes), "")


def test_audio_cache_billing_and_cap(settings, store, monkeypatch):
    run = store.admit(dict(provider="openai", budget_usd=1), "audio")
    ev = Evaluator("openai", store, run, settings.work, 1, lambda: None, model=ASTRA)
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    extracts = []

    def extract(settings, source, audio, start, duration, check):
        extracts.append((start, duration))
        assert (start, duration) == ((2, 7) if len(extracts) == 1 else (3, 7))
        audio.write_bytes(b"fixture")

    monkeypatch.setattr(editor, "pcm", extract)

    def post(self, url, **kwargs):
        assert kwargs["files"]["file"][1] == b"fixture"
        assert kwargs["data"]["model"] == "gpt-transcribe"
        return httpx.Response(
            200, request=httpx.Request("POST", url), json=dict(text="suomea", usage=dict(seconds=7))
        )

    monkeypatch.setattr(httpx.Client, "post", post)
    for _ in range(2):
        assert editor.transcribe(settings, None, 2000000, 9000000, ev) == "suomea"
    assert store.usage(run)["request_count"] == 1
    assert store.usage(run)["requests"][0]["elapsed_seconds"] >= 0
    assert store.get(run)["spent"] == pytest.approx(0.000525)
    assert store.get(run)["reserved"] == 0
    ev.cap = 0.0006
    with pytest.raises(ValueError, match="Spending limit"):
        editor.transcribe(settings, None, 3000000, 10000000, ev)
    assert extracts == [(2, 7), (3, 7)]
    assert not list(settings.work.glob("*.wav"))


def test_lost_audio_response_remains_reserved(settings, store, monkeypatch):
    run = store.admit(dict(provider="openai", budget_usd=1), "retry")
    ev = Evaluator("openai", store, run, settings.work, 1, lambda: None, model=ASTRA)
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setattr(ev, "wait_for_retry", lambda *args, **kwargs: None)
    monkeypatch.setattr(editor, "pcm", lambda s, v, p, *args: p.write_bytes(b"fixture"))
    calls = []

    def post(self, url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            raise httpx.RemoteProtocolError("disconnected")
        return httpx.Response(200, request=httpx.Request("POST", url), json={"text": "terve"})

    monkeypatch.setattr(httpx.Client, "post", post)
    assert editor.transcribe(settings, None, 0, 10000000, ev) == "terve"
    assert store.get(run)["spent"] == pytest.approx(0.00075)
    assert store.get(run)["reserved"] == pytest.approx(0.00075)
    assert store.usage(run)["unreported_requests"] == 1


def test_fused_caption_needs_similar_words_and_context():
    body = sample_body()
    body["words"][4]["text"] = "saunta"
    fixed = editor.apply_edit(body, decision(), "ongelma saa unta tunnin")
    assert fixed["words"][4] == {**body["words"][4], "text": "saa unta"}
    assert caption_correction.undo(fixed)["words"] == body["words"]
    assert editor.apply_edit(body, decision(), "jossain saa unta nyt")["words"] == body["words"]
    assert editor.apply_edit(body, decision(), "ongelma aivan muuta tunnin")["words"] == body["words"]


def test_audio_fixes_keep_timing_and_skip_compound_duplicates_and_negation():
    body = sample_body()
    for w, text in zip(body["words"], "No hei tää peli tuoli maksaa 600 euroo ei voi olla totta nyt".split()):
        w["text"] = text
    heard = "No hei tää pelituoli maksaa 60 euroa se voi olla totta nyt"
    result = editor.apply_edit(body, decision(), heard, heard)
    assert result["words"] == [{**w, "text": "euroa"} if w["text"] == "euroo" else w for w in body["words"]]
    assert caption_correction.undo(result)["words"] == body["words"]


def test_long_audio_edit_respects_the_correction_limit():
    words = []
    for n in range(32):
        for token in ("Mä", "sanon", "vähä"):
            start = len(words) * 400000
            words.append(dict(id=str(start), text=token, start_us=start, end_us=start + 350000))
    body = dict(words=words, selection={"idea_word_id": "0"}, start_us=0, end_us=40000000)
    reading = "Mä sanon vähän " * 32
    result = editor.apply_edit(body, decision(), reading, reading)
    assert sum(w["text"] == "vähän" for w in result["words"]) == 12


def test_astra_audio_cache_budget_and_request_log(settings, store, monkeypatch):
    run = store.admit(dict(provider="openai", budget_usd=1), "audio-editor")
    ev = Evaluator("openai", store, run, settings.work, 1, lambda: None, model=ASTRA)
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    body = sample_body()
    calls = []

    def post(self, url, **kwargs):
        content = kwargs["json"]["input"][0]["content"]
        assert content[1]["text"] == "Clip 1"
        assert content[2]["audio_url"].startswith("data:audio/wav;base64,")
        calls.append(content[2]["audio_url"])
        plan = editor.AudioEdit(**decision().model_dump(exclude={"fixes"}), transcript="No hei tää ongelma")
        text = editor.AudioDecisions(edits=[plan]).model_dump_json()
        usage = dict(input_tokens=200, output_tokens=40, input_tokens_details=dict(cache_write_tokens=100, audio_tokens=50))
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json=dict(
                status="completed", output=[dict(content=[dict(type="output_text", text=text)])], usage=usage
            ),
        )

    monkeypatch.setattr(httpx.Client, "post", post)
    for wav in (b"audio A", b"audio A", b"audio B"):
        row = dict(wav=wav, input=dict(clip=1, second="No hei"), body=body)
        assert editor.edit_batch([row], ev)[1].transcript == "No hei tää ongelma"
    assert len(set(calls)) == len(calls) == 2
    assert store.get(run)["spent"] == pytest.approx(2 * 0.0034)
    assert store.usage(run)["requests"][0]["audio_cost"] == pytest.approx(.0004)
    for path in settings.work.glob("*.request.json"):
        assert "data:audio" not in path.read_text("utf-8")
        assert "audio_sha256" in json.loads(path.read_bytes())


def test_caption_hold_uses_silence_without_extending_spoken_highlight(tmp_path):
    from vaarattu_shorts.contracts import Word
    from vaarattu_shorts.render import captions

    words = [
        Word(id="w_1", start_us=0, end_us=200000, text="Hei!"),
        Word(id="w_2", start_us=1000000, end_us=2000000, text="Moi!"),
    ]
    captions(tmp_path, words, 0, 2000000)
    assert "00:00:00,500" in (tmp_path / "captions.srt").read_text("utf-8")
    lines = (tmp_path / "captions.ass").read_text("utf-8").splitlines()
    held = next(line for line in lines if "0:00:00.20,0:00:00.50" in line)
    assert "Hei!" in held and "FC84C0" not in held


def test_rejected_moment_replaced_without_rendering_duplicates(settings, store, monkeypatch):
    run = store.admit({"provider": "openai"}, "reserve")
    ev = Evaluator("openai", store, run, settings.work, 1, lambda: None, model=ASTRA)

    def call(system, prompt, schema, step, validate, **kwargs):
        result = schema(edits=[decision(clip=r["clip"], keep=r["clip"] != 1) for r in json.loads(prompt)])
        validate(result)
        return result

    monkeypatch.setattr(ev, "call", call)
    monkeypatch.setattr(editor, "transcribe", lambda *args: "testi")
    words = [
        dict(id=str(n), start_us=n * 5000000, end_us=n * 5000000 + 4000000, text="testi") for n in range(11)
    ]
    items = [
        dict(
            candidate=dict(idea_word_id=w["id"]),
            start_us=w["start_us"],
            end_us=w["end_us"],
            review_rank=i + 1,
            review_selected=i < 10,
            review_reserve=i >= 10,
        )
        for i, w in enumerate(words)
    ]
    result = editor.finalize(
        dict(verified=items, review_summary={}), dict(words=words), None, settings, ev, True
    )
    assert [v["review_rank"] for v in result["verified"] if v["review_selected"]] == list(range(2, 12))
    assert items[0]["review_selected"] and not items[-1]["review_selected"]


def test_history_counts_only_reviewed_current_revisions(settings, store):
    run = store.admit({"provider": "openai", "shorts_editor": True}, "reviews")
    for n in range(3):
        store.save_clip(str(n), run, 2, {**sample_body(), "review_selected": True, "review_rank": 1})
    with store.connect() as db:
        db.executemany(
            "insert into clip_reviews(clip_id,revision,status) values (?,?,?)",
            [("0", 2, "ready_to_post"), ("1", 1, "not_approved")],
        )
    summary = review_history(settings)["unknown + Astra"]
    assert summary["first_five"] == summary["approved_after_revision"] == summary["reviewed"] == 1


def test_pipeline_edits_text_only_before_render_and_reuses_result(settings, store, monkeypatch):
    run = store.admit(
        dict(provider="openai", video="abc_def-ghI", budget_usd=1, shorts_editor=True, layout={}), "finish"
    )
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    body = sample_body()
    candidate = dict(
        outcome="accept",
        start_word_id="w0",
        end_word_id="w12",
        idea_word_id="w3",
        category="joke",
        title_fi="Vitsi",
        summary_fi="Testi",
        flags=[],
        reason="Testi",
        scores=dict(standalone=4, opening=3, substance=4, payoff=3, fidelity=4),
    )
    item = dict(candidate=candidate, eligible=True, start_us=0, end_us=7700000)
    supplied = dict(
        version="conversation-v12",
        review_policy="ranked-v1",
        review_first=True,
        verified=[item],
        issues=[],
        chat={"status": "unavailable"},
    )
    transcript = dict(words=body["words"], duration_us=8000000)

    def post(self, url, **kwargs):
        request = kwargs["json"]
        assert request["model"] == "gpt-6.3-astra"
        assert request["reasoning"] == {"effort": "low"}
        assert "input_audio" not in request["input"]
        assert json.loads(request["input"])[0]["anchor"] == "3=ongelma"
        text = editor.Decisions(edits=[decision(first="2=tää")]).model_dump_json()
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "status": "completed",
                "output": [{"content": [{"type": "output_text", "text": text}]}],
                "usage": {"input_tokens": 100, "output_tokens": 30},
            },
        )

    monkeypatch.setattr(httpx.Client, "post", post)
    monkeypatch.setattr(editor, "transcribe", lambda *args: "testi")

    def deliver(self, clip, *args):
        store.save_clip(clip["id"], run, 1, {**clip["body"], "status": "ready"})

    monkeypatch.setattr(Pipeline, "deliver", deliver)
    for _ in range(2):
        Pipeline(settings, store, run).export_selection(
            supplied, transcript, dict(id="abc_def-ghI", title="VOD", upload_date="20260202"), None
        )
    assert len(store.clips(run)) == 1
    assert store.clips(run)[0]["body"]["words"] == [{**w, "probability": None} for w in body["words"][2:]]
    assert store.get(run)["spent"] == pytest.approx(0.002)
    assert store.usage(run)["request_count"] == 1
