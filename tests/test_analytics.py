import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from vaarattu_shorts import analytics, highlights, reprocess
from vaarattu_shorts.web import create_app
from test_library import TWITCH, YT1, seed
from test_posting_and_cleanup import rendered


def test_history_is_idempotent_and_preserves_usage_across_replacement(settings, store):
    seed(store)
    old = store.admit(
        dict(
            video=TWITCH,
            provider="openai",
            reasoning_effort="low",
            history_token="private",
            pipeline_version=2,
        ),
        "first",
    )
    store.update(old, state="completed")
    rendered(settings, store, old, "a" * 32, 1_000_000, "not_approved")
    rendered(settings, store, old, "b" * 32, 9_000_000, "ready_to_post")
    rendered(settings, store, old, "c" * 32, 17_000_000, "unreviewed")
    folder = settings.work / "runs" / old
    (folder / "asr").mkdir(parents=True)
    (folder / "asr" / "asr.log").write_text("chunk-0: 1205.0s audio in 6.7s\nchunk-1: 300.0s audio in 1.3s")
    (folder / "selection.checkpoint.json").write_text('{"version":"conversation-v11"}')
    req = store.reserve(
        old,
        1,
        5,
        dict(provider="openai", model="luna", step="discovery-1", reasoning_effort="high", prompt="private"),
    )
    store.settle(req, 0.3, {"input_tokens": 400, "output_tokens": 25, "elapsed_seconds": 2})
    store.reserve(old, 0.2, 5, dict(provider="openai", model="luna", step="verify-1"))
    other = highlights.store_for(settings)
    project = other.admit(
        dict(manifest={"title": "Project", "duration": 120}, segments=[dict(start_us=0, end_us=40_000_000)]),
        "landscape",
    )
    other.settle(other.reserve(project, 1, 5, dict(step="episode-edit-0", provider="openai")), 0.1)
    with store.connect() as db:
        analytics.archive(db, settings.work, old)
        analytics.archive(db, settings.work, old)
    assert len(analytics.report(settings.work, store, other)["runs"]) == 2
    store.review_clip("c" * 32, 1, "approved")
    with store.connect() as db:
        preview = reprocess.preview(db, old)
    reprocess.delete_run(settings, store, old, preview["token"], 0)
    with pytest.raises(KeyError):
        store.get(old)
    new = store.admit(dict(video=YT1, provider="openai", shorts_editor=True, astra_audio=True), "batch:xyz:2")
    store.settle(
        store.reserve(new, 1, 5, dict(provider="openai", model="astra", step="shorts-editor-v4")),
        0.15,
        {"audio_seconds": 30, "audio_cost": 0.01},
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8765") as client:
        response = client.get("/api/analytics")
    assert response.status_code == 200 and "private" not in response.text
    rows = {r["id"]: r for r in response.json()["runs"]}
    assert len(rows) == 3 and rows[old]["archived"]
    assert rows[old]["asr_seconds"] == 8 and rows[old]["version"] == "conversation-v11"
    assert rows[old]["group"] == rows[new]["group"] == TWITCH
    assert (rows[old]["approved"], rows[old]["rejected"], rows[old]["generated"]) == (2, 1, 3)
    assert rows[old]["effort"] == "high" and rows[old]["duration"] == 7200
    assert rows[new]["batch"] == "xyz" and rows[new]["usage"][0]["phase"] == "Final edit with audio"
    assert rows[new]["usage"][0]["audio_cost"] == 0.01
    assert rows[project]["duration"] == 40
    all_usage = [u for run in rows.values() for u in run["usage"]]
    assert sum(u["cost"] for u in all_usage) == pytest.approx(0.55)
    assert sum(u["pending"] for u in all_usage) == 0.2
    assert sum(u["calls"] for u in all_usage) == 4


def test_scheduled_remnant_and_final_removal_preserve_original_counts(settings, store):
    key = store.admit({"video": TWITCH}, "scheduled")
    store.update(key, state="completed")
    for letter, decision in (("a", "ready_to_post"), ("b", "not_approved")):
        rendered(settings, store, key, letter * 32, 1_000_000, decision)
    with store.connect() as db:
        db.execute(
            "INSERT INTO buffer_publications VALUES(?,?)",
            ("a" * 32, json.dumps({"receipts": {"youtube": {"status": "scheduled"}}})),
        )
        reprocess.retire(db, settings, key)
    other = highlights.store_for(settings)
    assert len(store.clips(key)) == 1
    store.settle(store.reserve(key, 1, 2, {"provider": "openai"}), 0.2)
    assert analytics.report(settings.work, store, other)["runs"][0]["generated"] == 2
    with store.connect() as db:
        db.execute("DELETE FROM buffer_publications")
        reprocess.retire(db, settings, key)
    archived = analytics.report(settings.work, store, other)["runs"][0]
    assert archived["rejected"] == 1 and archived["usage"][0]["cost"] == 0.2


def test_no_deletion_on_ledger_failure(settings, store):
    key = store.admit({"video": TWITCH}, "first")
    store.update(key, state="completed")
    (settings.work / "usage-history.sqlite3").mkdir()
    with pytest.raises(ValueError, match="usage history"), store.connect() as db:
        reprocess.retire(db, settings, key)
    assert store.get(key)["state"] == "completed"


def test_midnight_and_processing_duration_excludes_queue_and_pauses(settings, store):
    other = highlights.store_for(settings)
    assert not analytics.report(settings.work, store, other)["runs"]
    assert analytics.day(datetime.fromisoformat("2026-03-29T21:15:00+00:00").timestamp()) == "2026-03-30"
    key = store.admit({"video": TWITCH}, "clock")
    with store.connect() as db:
        for state, updated in (
            ("running", 10),
            ("paused", 13),
            ("queued", 50),
            ("running", 60),
            ("completed", 70),
        ):
            db.execute("UPDATE runs SET state=?,updated=? WHERE id=?", (state, updated, key))
        db.execute("INSERT INTO requests VALUES('legacy',?,.4,.4,'settled')", (key,))
    row = analytics.report(settings.work, store, other)["runs"][0]
    assert row["worker"] == 13
    assert row["usage"][0]["cost"] == 0.4 and row["usage"][0]["date"] == row["date"]
