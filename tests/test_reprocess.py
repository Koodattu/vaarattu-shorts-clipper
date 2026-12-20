import json

import pytest
from fastapi.testclient import TestClient

from vaarattu_shorts import discover, reprocess
from vaarattu_shorts.contracts import CHANNEL_ID, Proposals
from vaarattu_shorts.llm import Evaluator
from vaarattu_shorts.storage import atomic_json, digest
from vaarattu_shorts.web import create_app
from test_discovery_passages import candidate, speech
from test_library import TWITCH, YT1, finish, library, seed, yt
from test_posting_and_cleanup import rendered


@pytest.fixture
def previous(settings, store):
    seed(store)
    old = finish(store, TWITCH)
    rendered(settings, store, old, "a" * 32, 4_000_000, "not_approved")
    rendered(settings, store, old, "b" * 32, 16_000_000)
    return old


def request(store, source=YT1):
    return dict(
        video=source,
        channel_id=CHANNEL_ID,
        twitch_channel="vaarattu",
        reprocess_mode="fresh",
        replace_previous=True,
        history_token=library(store)[TWITCH]["previous"]["history_token"],
    )


def complete(settings, store, run, result):
    reprocess.complete(settings, store, run, {"state": "completed", "result": result, "message": "Test."})


def test_replace_matches_both_platforms_excludes_both_reviews_and_survives_deletion(
    settings, store, previous
):
    meta = library(store)[yt()["url"]]["previous"]
    assert (meta["total"], meta["approved"], meta["ready"]) == (2, 1, 1)
    config = request(store)
    run = store.admit(config, "new")
    assert store.admit(config, "new") == run
    assert store.get(run)["config"]["prior_shorts"]["ranges"] == [[4000000, 9000000], [16000000, 21000000]]
    result = {"coverage": "complete", "ready": [], "held": 0}
    complete(settings, store, run, result)
    assert len(store.clips(previous)) == 2
    rendered(settings, store, run, "c" * 32, 40_000_000, "unreviewed")
    result["ready"] = [{"clip_id": "c" * 32}]
    complete(settings, store, run, {**result, "coverage": "partial"})
    assert len(store.clips(previous)) == 2
    complete(settings, store, run, result)
    with pytest.raises(KeyError):
        store.get(previous)
    assert not (settings.ready / ("b" * 32)).exists()
    assert (settings.ready / ("c" * 32) / "1" / "short.mp4").is_file()
    store.update(run, state="completed")
    next_id = store.admit(request(store, TWITCH), "third")
    assert store.get(next_id)["config"]["prior_shorts"]["ranges"] == [
        [4000000, 9000000],
        [16000000, 21000000],
        [40000000, 45000000],
    ]


def test_scheduled_while_running_is_preserved(settings, store, previous):
    run = store.admit(request(store), "new")
    with store.connect() as db:
        db.execute(
            "INSERT INTO buffer_publications VALUES(?,?)",
            ("b" * 32, json.dumps({"receipts": {"youtube": {"status": "scheduled"}}})),
        )
    rendered(settings, store, run, "c" * 32, 40_000_000, "unreviewed")
    complete(settings, store, run, {"ready": [{"clip_id": "c" * 32}], "held": 0, "coverage": "complete"})
    assert [c["id"] for c in store.clips(previous)] == ["b" * 32]
    assert (settings.ready / ("b" * 32) / "1" / "short.mp4").is_file()
    assert store.get(previous)["result"]["scheduled_only"]
    assert not (settings.ready / ("a" * 32)).exists()


def test_explicit_delete_previews_and_rechecks_local_schedule(settings, store, previous):
    api = TestClient(create_app(settings), base_url="http://127.0.0.1:8765")
    headers = {"x-local-token": api.get("/api/status").json()["token"]}
    url = f"/api/runs/{previous}"
    preview = api.get(url + "/deletion").json()
    assert preview["delete"] == 2 and preview["approved"] == 1
    assert api.request("DELETE", url, json=preview).status_code == 403
    with store.connect() as db:
        db.execute(
            "INSERT INTO posting_plan VALUES(?,?,?,?,?,?,?)",
            ("post", "b" * 32, 1, "2030-01-02", "2030-01-02", "UTC", '{"youtube":{"status":"pending"}}'),
        )
    assert api.request("DELETE", url, json=preview, headers=headers).status_code == 400
    fresh = api.get(url + "/deletion").json()
    assert fresh["delete"] == fresh["keep"] == 1
    assert api.request("DELETE", url, json=fresh, headers=headers).status_code == 200
    assert len(store.clips(previous)) == 1
    assert store.clip("b" * 32)["review_status"] == "ready_to_post"
    assert not library(store)[TWITCH]["processed"]


def test_replacement_refuses_stale_and_active_runs(store, previous):
    old = request(store)
    store.review_clip("b" * 32, 1, "not_approved")
    assert library(store)[TWITCH]["previous"]["all_rejected"]
    with pytest.raises(ValueError, match="changed"):
        store.admit(old, "stale")
    store.update(previous, state="running")
    with pytest.raises(ValueError, match="active"):
        store.admit(request(store), "busy")


def test_rediscovery_copies_verified_files_and_rejects_tampering(settings, store, previous):
    folder = settings.work / "runs" / previous
    source = folder / "audio" / "source.opus"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"fixture")
    words = folder / "asr" / "transcript.json"
    atomic_json(words, {"words": [], "duration_us": 10000000})
    for name, file in [("audio", source), ("transcript", words)]:
        atomic_json(
            folder / f"{name}.checkpoint.json",
            {
                "artifacts": [{"path": str(file), "sha256": digest(file)}],
                "result": {"path": str(file), "duration": 10},
            },
        )
    config = {**request(store, TWITCH), "reprocess_mode": "rediscover"}
    run = store.admit(config, "reuse")
    assert store.get(run)["config"]["prior_shorts"]["reuse"] == previous
    dest = settings.work / "runs" / run
    data, files = reprocess.copy_stage(settings, previous, dest, "audio")
    assert files[0].parent == dest / "audio" and data["path"] == str(files[0])
    assert reprocess.copy_stage(settings, previous, dest, "transcript")[0]["duration_us"] == 10000000
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="missing or changed"):
        reprocess.copy_stage(settings, previous, dest, "audio")


def test_api_batch_replacement_verifies_output_and_reclaims_files(settings, store, previous, monkeypatch):
    from vaarattu_shorts.pipeline import Pipeline

    app = create_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    monkeypatch.setattr("vaarattu_shorts.web.preflight", lambda *_: {})
    layout = store.add_layout({"name": "Studio"})
    headers = {"x-local-token": client.get("/api/status").json()["token"], "Idempotency-Key": "rerun-key"}
    video = next(v for v in client.get("/api/videos").json()["videos"] if v["url"] == yt()["url"])
    body = {
        "video": video["url"],
        "layout_id": layout,
        "reprocess_mode": "fresh",
        "history_token": video["previous"]["history_token"],
        "replace_previous": True,
    }
    response = client.post("/api/runs", headers=headers, json=body)
    assert response.status_code == 202
    run = response.json()["id"]
    assert client.post("/api/runs", headers=headers, json=body).json()["id"] == run
    assert len(store.clips(previous)) == 2
    store.update(run, state="running")
    rendered(settings, store, run, "c" * 32, 40_000_000, "unreviewed")
    old_folder = settings.work / "runs" / previous
    old_folder.mkdir(parents=True)
    (old_folder / "source.opus").write_bytes(b"old media")
    Pipeline(settings, store, run).finish({}, {"issues": []})
    assert store.get(run)["state"] == "completed"
    assert store.get(run)["result"]["replacement"] == [previous]
    assert not old_folder.exists() and not store.clips(previous)
    assert client.get(f"/api/runs/{previous}").status_code == 404
    assert client.post("/api/runs", headers=headers, json=body).json()["id"] == run


def test_selecting_one_part_never_deletes_the_whole_vod(settings, store):
    from test_library import parts, YT2

    seed(store, parts())
    whole = finish(store, TWITCH)
    rendered(settings, store, whole, "a" * 32, 10_000_000)
    rendered(settings, store, whole, "b" * 32, 4405_000_000)
    part = library(store)[yt(YT2)["url"]]["previous"]
    assert part["total"] == 1 and part["deletable"] == 0
    run = store.admit({**request(store, YT2), "history_token": part["history_token"]}, "only-part")
    prior = store.get(run)["config"]["prior_shorts"]
    assert prior["ranges"] == [[5_000_000, 10_000_000]] and not prior["replace"]


def test_locked_exclusive_folder_can_be_retried_without_redeleting(settings, store, previous, monkeypatch):
    from pathlib import Path

    with store.connect() as db:
        plan = reprocess.preview(db, previous)
    path = settings.ready / ("a" * 32) / "1" / "short.mp4"
    original = Path.unlink

    def locked(file, *args, **kwargs):
        if file == path:
            raise PermissionError
        return original(file, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "unlink", locked)
        result = reprocess.delete_run(settings, store, previous, plan["token"], plan["keep"])
    assert result["remaining"] == 1 and path.exists()
    assert reprocess.drain(settings, store) == 0
    assert not path.exists()
    assert not library(store)[TWITCH]["processed"]
    assert library(store)[TWITCH]["previous"]["excluded"] == 2


def test_no_replacement_when_new_render_is_corrupt(settings, store, previous):
    run = store.admit(request(store), "new")
    rendered(settings, store, run, "c" * 32, 40_000_000, "unreviewed")
    (settings.ready / ("c" * 32) / "1" / "short.mp4").write_bytes(b"truncated")
    complete(settings, store, run, {"ready": [{"clip_id": "c" * 32}], "held": 0, "coverage": "complete"})
    assert len(store.clips(previous)) == 2
    assert "replacement" not in store.get(run)["result"]


def test_previous_moments_block_recut_before_verification_and_after_expansion(tmp_path):
    verified = []

    class Replay(Evaluator):
        def report(self, message):
            pass

        def call(self, system, prompt, schema, key, **options):
            if schema is Proposals:
                assert "Previous clips" in prompt
                return Proposals(
                    feedback="Two stories",
                    candidates=[
                        candidate(),
                        candidate(start_word_id="w30", idea_word_id="w30", end_word_id="w49"),
                    ],
                )
            verified.append(key)
            return candidate(start_word_id="w10", idea_word_id="w30", end_word_id="w49")

    result = discover.discover(
        {"words": speech(60), "duration_us": 60_000_000, "previous_moments": [[13_000_000, 20_000_000]]},
        Replay("openai", None, "offline", tmp_path, 1, lambda: None),
        lambda _: None,
    )
    assert len(verified) == 1 and not result["verified"]
    assert [item["reason"] for item in result["issues"]].count("previous_moment") == 2
