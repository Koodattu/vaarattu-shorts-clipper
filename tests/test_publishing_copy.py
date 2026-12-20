import json

import pytest
from fastapi.testclient import TestClient

from vaarattu_shorts import buffer, publishing_copy, publishing_queue
from vaarattu_shorts.web import create_app
from test_buffer import remote as remote
from test_posting_and_cleanup import completed as completed


def sample():
    return publishing_copy.GeneratedCopy(title="Vanha hiiri ei kuole", caption="Uusi tuntee takuuaikansa.")


def test_astra_draft_is_reused_only_for_the_approved_render_and_yields_to_manual_copy(settings, store, completed):
    clip = store.clip("early")
    body = clip["body"]
    body["editor_post"] = dict(id="astra-test", title=body["title"], caption="Siinäpä se.",
                               identity=publishing_copy.identity(clip), generated=True, note="")
    store.save_clip(clip["id"], clip["run_id"], clip["revision"], body)
    assert publishing_copy.get(store, {**clip, "review_status": "not_approved"}) is None
    assert publishing_copy.generate(settings, store, clip)["caption"] == "Siinäpä se."
    assert publishing_copy.get(store, {**clip, "revision": clip["revision"] + 1}) is None
    assert publishing_copy.get(store, {**clip, "body": {**body, "video_sha256": "different"}}) is None
    manual = publishing_copy.save(store, clip, sample().model_dump(), expected_id="astra-test")
    assert publishing_copy.get(store, clip) == manual


def test_prompt_uses_only_final_retained_speech_and_guidance():
    body = {"start_us": 10, "end_us": 90,
            "words": [{"id": str(i), "text": text, "start_us": i * 10, "end_us": i * 10 + 5}
                      for i, text in enumerate(["before", "kept", "fluff", "gap", "ending", "after"])],
            "speech_cuts": [{"word_ids": ["2"]}],
            "pacing": {"retained": [{"source_start_us": 10, "source_end_us": 30},
                                     {"source_start_us": 40, "source_end_us": 50}]}}

    class Evaluator:
        verification_budget = 48000
        verification_reasoning = "low"

        def request_size(self, system, prompt, schema):
            return 100

        def call(self, system, prompt, schema, key, **kwargs):
            data = json.loads(prompt)
            assert data["final_speech"] == "kept ending"
            assert data["guidance"] == "Kuiva huumori"
            assert data["previous_copy"]["title"] == "Old title"
            assert schema is publishing_copy.GeneratedCopy
            kwargs["validate"](sample())
            return sample()

    assert publishing_copy.propose(body, {}, Evaluator(), note="Kuiva huumori",
                                  previous={"title": "Old title", "caption": "Old caption"}) == sample()


def test_saved_copy_preserves_ready_stamp_and_expires_on_revision_or_transcript_change(settings, store, completed):
    clip = store.clip("early")
    saved = publishing_copy.save(store, clip, sample().model_dump())
    assert store.clip("early")["review_status"] == "ready_to_post"
    assert store.clip("early")["body"]["title"] == "early"
    assert publishing_copy.get(store, clip) == saved
    changed = {**clip, "revision": 2}
    assert publishing_copy.get(store, changed) is None
    changed = {**clip, "body": {**clip["body"], "words": [{"id": "w", "text": "edited"}]}}
    assert publishing_copy.get(store, changed) is None
    with pytest.raises(ValueError, match="changed elsewhere"):
        publishing_copy.save(store, clip, sample().model_dump())


def test_regeneration_reuses_saved_copy_until_explicitly_requested(settings, store, completed, monkeypatch):
    calls = []

    def propose(settings, store, clip, note, previous, **options):
        calls.append((note, previous))
        return sample()

    monkeypatch.setattr(publishing_copy, "_propose", propose)
    clip = store.clip("early")
    first = publishing_copy.generate(settings, store, clip)
    assert publishing_copy.generate(settings, store, clip) == first
    second = publishing_copy.generate(settings, store, clip, regenerate=True, expected_id=first["id"], note="Dry")
    assert len(calls) == 2 and calls[1] == ("Dry", first)
    assert second["id"] != first["id"] and second["note"] == "Dry"


def test_generation_cannot_save_over_concurrent_edit(settings, store, completed, monkeypatch):
    clip = store.clip("early")

    def propose(*args):
        store.save_clip("early", completed, 2, clip["body"])
        return sample()

    monkeypatch.setattr(publishing_copy, "_propose", propose)
    with pytest.raises(ValueError, match="clip changed"):
        publishing_copy.generate(settings, store, clip)
    assert publishing_copy.get(store, store.clip("early")) is None


def test_copy_api_generates_saves_and_rejects_stale_revision_without_publishing(settings, store, completed, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(publishing_copy, "_propose", lambda *args, **kwargs: sample())
    client = TestClient(create_app(settings), base_url="http://127.0.0.1:8765")
    headers = {"x-local-token": client.get("/api/status").json()["token"]}
    url = "/api/publishing/copy/early"
    assert client.post(url + "/generate", json={"revision": 1}).status_code == 403
    response = client.post(url + "/generate", headers=headers, json={"revision": 1, "note": "Dry"})
    assert response.status_code == 200, response.text
    copy = response.json()
    response = client.post(url, headers=headers, json={"revision": 1, "title": "My title", "caption": "My caption.",
                                                      "expected_id": copy["id"]})
    assert response.status_code == 200, response.text
    assert response.json()["generated"] is False
    assert client.post(url + "/generate", headers=headers, json={"revision": 2}).status_code == 400
    assert buffer.publications(store) == {}
    assert store.clip("early")["review_status"] == "ready_to_post"


def test_fill_uses_manual_copy_and_generates_missing_copy_before_sending(settings, store, remote, monkeypatch):
    publishing_copy.save(store, store.clip("early"), {"title": "My title", "caption": "My caption."})
    calls = []

    def propose(settings, store, clip, note, previous, **options):
        assert not remote["mutations"]
        calls.append(clip["id"])
        return sample()

    monkeypatch.setattr(publishing_copy, "_propose", propose)
    assert publishing_queue.fill(settings, store)["scheduled"] == 2
    assert calls == ["late"]
    assert [p["text"] for p in remote["mutations"]] == ["My caption."] * 3 + [sample().caption] * 3
    yt = [p["metadata"]["youtube"]["title"] for p in remote["mutations"] if p["channelId"] == "youtube"]
    assert yt == ["My title", sample().title]
    with pytest.raises(ValueError, match="publishing request"):
        publishing_copy.save(store, store.clip("early"), sample().model_dump())


def test_generation_failure_stops_fill_before_planning_or_upload(settings, store, remote, monkeypatch):
    def propose(settings, store, clip, note, previous, **options):
        if clip["id"] == "late":
            raise ValueError("Model unavailable")
        return sample()

    monkeypatch.setattr(publishing_copy, "_propose", propose)
    with pytest.raises(ValueError, match="Model unavailable"):
        publishing_queue.fill(settings, store)
    assert publishing_copy.get(store, store.clip("early")) is not None
    assert not remote["mutations"] and not remote["objects"]
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM posting_plan").fetchone()[0] == 0


def test_preview_uses_saved_copy_when_text_omitted(settings, store, remote):
    publishing_copy.save(store, store.clip("early"), sample().model_dump())
    ticket = buffer.preview(settings, store, [{"clip_id": "early", "revision": 1}], "now")
    assert ticket["items"][0]["title"] == sample().title
    assert ticket["items"][0]["caption"] == sample().caption
    assert not remote["mutations"]


def test_posting_copy_passes_model_and_deadline_to_evaluator(settings, store, completed, monkeypatch):
    from vaarattu_shorts import pipeline
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    clip = store.clip("early")
    now = [0]
    monkeypatch.setattr(publishing_copy.time, "monotonic", lambda: now[0])
    options = {"provider": "openai", "budget_usd": 5}
    checks = []

    def proposal(self, clip, transcript, folder, **kwargs):
        assert kwargs["analysis"] == options
        kwargs["check"]()
        now[0] = 300
        kwargs["check"]()
        pytest.fail("Expired generation must not return copy")

    monkeypatch.setattr(pipeline.Pipeline, "clip_proposal", proposal)
    with pytest.raises(ValueError, match="5 minutes"):
        publishing_copy.generate(settings, store, clip, analysis=options, check=lambda: checks.append(True))
    assert len(checks) == 2
    assert publishing_copy.get(store, clip) is None


def test_implicit_publishing_copy_uses_api_even_for_old_codex_run(settings, store, completed, monkeypatch):
    from vaarattu_shorts import pipeline
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    clip = store.clip("early")
    original = {**store.get(completed)["config"], "provider": "codex",
                "codex": {"model": "gpt-5.6-luna"}}
    with store.connect() as db:
        db.execute("UPDATE runs SET config=? WHERE id=?", (json.dumps(original), completed))
    seen = []

    def proposal(self, clip, transcript, folder, **kwargs):
        seen.append(kwargs["analysis"])
        return sample()

    monkeypatch.setattr(pipeline.Pipeline, "clip_proposal", proposal)
    publishing_copy.generate(settings, store, clip)
    assert seen == [{"provider": "openai", "budget_usd": 5}]
    assert store.get(completed)["config"] == original
