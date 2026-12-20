"""Shorts history, source-time exclusions and replacement of completed runs."""

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import shutil

from . import analytics
from .contracts import recording_id
from .delivery import checked_path
from .storage import REVIEW_STATUS_SQL, digest
from .processes import LockBusyError, lock


def prepared_batch(settings):
    try:
        batch = json.loads((settings.work / "shorts-batch.json").read_bytes())
    except (OSError, ValueError):
        return []
    if not isinstance(batch, list) or not all(isinstance(v, dict) for v in batch):
        return []
    return [{"url": v.get("url"), "run": v.get("run")} for v in batch]


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def protected(plan, publication):
    # Keep pending local plans and uncertain Buffer sends until their outcome is known.
    if plan is not None:
        deliveries = json.loads(plan)
        if not deliveries or any(x.get("status") != "posted" for x in deliveries.values()):
            return True
    receipts = json.loads(publication or "{}").get("receipts", {})
    return any(x.get("status") not in {"posted", "failed", "error"} for x in receipts.values())


def clip_rows(db, run_id=None):
    rows = db.execute(
        f"""SELECT clips.id,clips.run_id,clips.revision,{REVIEW_STATUS_SQL} AS review,
                   json_extract(clips.body,'$.start_us') AS a,json_extract(clips.body,'$.end_us') AS b,
                   p.deliveries, b.body AS publication
            FROM clips LEFT JOIN clip_reviews ON clip_reviews.clip_id=clips.id
            LEFT JOIN posting_plan p ON p.clip_id=clips.id
            LEFT JOIN buffer_publications b ON b.clip_id=clips.id
            WHERE (? IS NULL OR clips.run_id=?) ORDER BY clips.id""",
        (run_id, run_id),
    )
    for row in rows:
        yield (
            row["run_id"],
            row["id"],
            row["revision"],
            row["review"],
            row["a"],
            row["b"],
            protected(row["deliveries"], row["publication"]),
        )


def history(db, videos, runs, work, target=None):
    """Use the same recording groups as the library. Offset clocks for split exports."""
    by_video, clips, skipped = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in runs:
        try:
            by_video[recording_id(r["config"].get("video", ""))].append(r)
        except (ValueError, AttributeError):
            continue
    for row in clip_rows(db):
        clips[row[0]].append(row)
    for video, a, b in db.execute("SELECT video,start_us,end_us FROM skipped_moments"):
        skipped[video].append((a, b))
    ids = {v["url"]: recording_id(v["url"]) for v in videos}
    durations = {v["url"]: v.get("duration") for v in videos}
    offsets = {key: {key: 0} for key in ids.values()}
    for v in videos:
        if v["provider"] != "twitch":
            continue
        whole, offset = ids[v["url"]], 0
        for other in v["matched_sources"]:
            part = ids[other["url"]]
            offsets[whole][part] = offset
            offsets[part][whole] = -offset
            offset += durations[other["url"]] * 1_000_000
    if target is not None and target not in ids.values():
        videos = [{"url": target}]
    for v in videos:
        key = recording_id(v["url"])
        if target is not None and key != target:
            continue
        sources = offsets.get(key, {key: 0})
        limit = int(v.get("duration") or 0) * 1_000_000
        ranges, records, owners = set(), [], {}
        reuse = layout = None
        for source, shift in sources.items():
            # Selecting one part never authorizes removing the entire Twitch VOD.
            owns = source == key or len(offsets.get(source, {})) <= 2
            spans = list(skipped[source])
            for r in by_video[source]:
                rid = r["id"]
                if owns:
                    owners[rid] = r["state"]
                    if not layout:
                        layout = r["config"].get("layout_id")
                if source == key and not reuse and r["state"] == "completed":
                    folder = work / "runs" / rid
                    if (
                        not r["result"].get("media_cleaned")
                        and not (folder / "media-cleanup.json").exists()
                        and all(
                            (folder / f"{stage}.checkpoint.json").is_file()
                            for stage in ("audio", "transcript")
                        )
                    ):
                        reuse = rid
                for row in clips[rid]:
                    a, b = row[4:6]
                    if owns or (a is not None and b is not None and b + shift > 0 and a + shift < limit):
                        records.append(row)
                    if a is not None and b is not None:
                        spans.append((a, b))
            for a, b in spans:
                start, end = max(0, a + shift), b + shift
                if limit:
                    end = min(limit, end)
                if start < end:
                    ranges.add((int(start), int(end)))
        counts = Counter(row[3] for row in records)
        token = fingerprint([owners, sorted(records)])
        if target is not None:
            return dict(
                runs=owners,
                ranges=sorted(ranges),
                token=token,
                reuse=reuse,
                incomplete=any(x[4] is None or x[5] is None for x in records),
            )
        v["previous"] = {
            "no_candidates": not records
            and any(
                r["state"] == "completed" and r["result"].get("outcome") == "no_candidates"
                for source in sources
                for r in by_video[source]
            ),
            "total": len(records),
            "approved": counts["approved"] + counts["ready_to_post"],
            "ready": counts["ready_to_post"],
            "unreviewed": counts["unreviewed"],
            "all_rejected": bool(records)
            and counts["not_approved"] == len(records)
            and all(state == "completed" for state in owners.values()),
            "protected": sum(row[-1] for row in records),
            "deletable": sum(row[0] in owners and not row[-1] for row in records),
            "history_token": token,
            "can_reuse": bool(reuse),
            "layout_id": layout,
            "runs": list(owners),
            "excluded": len(ranges),
        }


def prepare(store, db, config):
    videos, runs = store.library_data(db, config["channel_id"], config.get("twitch_channel"))
    prior = history(db, videos, runs, store.path.parent, config["video"])
    reuse = config["reprocess_mode"] == "rediscover"
    if prior["incomplete"]:
        raise ValueError("A previous clip is missing its source times. Check the recording before retrying.")
    if reuse and not prior["reuse"]:
        raise ValueError("This source has no saved transcript and audio. Choose full processing.")
    if config["replace_previous"] and config["history_token"] != prior["token"]:
        raise ValueError("Previous results changed. Refresh the library and check the selection again.")
    if any(s in {"running", "queued", "paused"} for s in prior["runs"].values()):
        raise ValueError("This recording already has an active run. Finish or cancel it first.")
    if not prior["ranges"] and not reuse and not config["replace_previous"]:
        return config
    return {
        **config,
        "prior_shorts": {
            "ranges": prior["ranges"],
            "reuse": prior["reuse"] if reuse else None,
            "replace": {rid: preview(db, rid)["token"] for rid in prior["runs"]}
            if config["replace_previous"]
            else {},
        },
    }


def copy_stage(settings, old_id, folder, stage):
    """Never borrow files from another run by reference. It may be deleted later."""
    root = settings.work / "runs" / old_id
    try:
        checkpoint = json.loads(checked_path(root / f"{stage}.checkpoint.json", settings.work).read_bytes())
        (artifact,) = checkpoint["artifacts"]
        path = Path(artifact["path"])
        subdir = "audio" if stage == "audio" else "asr"
        original = checked_path(root / subdir / path.name, settings.work)
        if (
            path.resolve() != original.resolve()
            or not original.is_file()
            or original.name in {".", ".."}
            or not original.resolve().is_relative_to((root / subdir).resolve())
        ):
            raise ValueError
        target = checked_path(folder / subdir / original.name, settings.work)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, target)
        if digest(target) != artifact["sha256"]:
            raise ValueError
        result = checkpoint["result"]
        if stage == "audio":
            result["path"] = str(target)
        else:
            result = json.loads(target.read_bytes())
        return result, [target]
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("Saved source files are missing or changed. Choose full processing.") from exc


def overlaps(ranges, a, b):
    return any(a < end and start < b for start, end in ranges)


def preview(db, run_id):
    run = db.execute("SELECT state,config FROM runs WHERE id=?", (run_id,)).fetchone()
    if not run:
        raise KeyError(run_id)
    if run["state"] not in {"completed", "failed", "cancelled"}:
        raise ValueError("Finish or cancel the run before deleting it.")
    rows = list(clip_rows(db, run_id))
    keep = sum(row[-1] for row in rows)
    # Check clip identity, source bounds, revision and review again on execution.
    # A new scheduling reservation always wins, even after the preview.
    return {
        "token": fingerprint([run_id, run["state"], [r[:-1] for r in rows]]),
        "keep": keep,
        "delete": len(rows) - keep,
        "approved": sum(r[3] in {"approved", "ready_to_post"} and not r[-1] for r in rows),
    }


def owned_paths(settings, kind, owner):
    # IDs come from SQLite, never from a path in a clip or request body.
    if not re.fullmatch(r"[a-f0-9]{32}", owner):
        raise ValueError("Cannot verify ownership of the saved recording files.")
    if kind == "run":
        return [settings.work / "runs" / owner, settings.ready / "runs" / f"{owner}.json"]
    return [settings.ready / owner, settings.ready / ".staging" / owner]


def remove_files(path, root):
    checked_path(path, root)
    if path.is_dir():
        for child in path.iterdir():
            remove_files(child, root)
        path.rmdir()
    elif path.exists():
        path.unlink()


def drain(settings, store):
    # Commit the removal list before touching files. Locked files can be retried.
    with store.connect() as db:
        pending = list(db.execute("SELECT kind,owner FROM pending_removals"))
    removed = []
    for kind, owner in pending:
        try:
            for path in owned_paths(settings, kind, owner):
                remove_files(path, settings.work)
        except (OSError, ValueError):
            continue
        removed.append((kind, owner))
    # A long VOD can have thousands of files. Don't hold the write lock while removing them.
    with store.connect() as db:
        db.executemany("DELETE FROM pending_removals WHERE kind=? AND owner=?", removed)
        return db.execute("SELECT COUNT(*) FROM pending_removals").fetchone()[0]


def retire(db, settings, run_id):
    analytics.archive(db, settings.work, run_id)
    run = db.execute("SELECT config,result FROM runs WHERE id=?", (run_id,)).fetchone()
    source = recording_id(json.loads(run["config"])["video"])
    keep = set()
    for _, cid, _, _, a, b, reserved in list(clip_rows(db, run_id)):
        if reserved:
            keep.add(cid)
            continue
        if a is None or b is None or a >= b:
            raise ValueError("A clip has missing source times. Its run was kept.")
        db.execute("INSERT OR IGNORE INTO skipped_moments VALUES(?,?,?)", (source, a, b))
        for path in owned_paths(settings, "clip", cid):
            checked_path(path, settings.work)
        db.execute("INSERT OR IGNORE INTO pending_removals VALUES('clip',?)", (cid,))
        db.execute("DELETE FROM clip_reviews WHERE clip_id=?", (cid,))
        db.execute("DELETE FROM clip_publishing_copy WHERE clip_id=?", (cid,))
        db.execute("DELETE FROM posting_plan WHERE clip_id=?", (cid,))
        db.execute("DELETE FROM buffer_publications WHERE clip_id=?", (cid,))
        db.execute("DELETE FROM clips WHERE id=?", (cid,))
    for path in owned_paths(settings, "run", run_id):
        checked_path(path, settings.work)
    db.execute("INSERT OR IGNORE INTO pending_removals VALUES('run',?)", (run_id,))
    if keep:
        result = json.loads(run["result"])
        saved = {
            "ready": [x for x in result.get("ready", []) if x["clip_id"] in keep],
            "outcome": "scheduled_only",
            "media_cleaned": True,
            "scheduled_only": True,
        }
        db.execute(
            "UPDATE runs SET result=?,message=? WHERE id=?",
            (json.dumps(saved), "Only clips reserved for posting remain.", run_id),
        )
    else:
        db.execute(
            "DELETE FROM request_usage WHERE request_id IN (SELECT id FROM requests WHERE run_id=?)",
            (run_id,),
        )
        db.execute("DELETE FROM requests WHERE run_id=?", (run_id,))
        db.execute("DELETE FROM runs WHERE id=?", (run_id,))


def delete_run(settings, store, run_id, token, keep):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        plan = preview(db, run_id)
        if plan["token"] != token or plan["keep"] != keep:
            raise ValueError("Clips or schedules changed. Preview the deletion again.")
        retire(db, settings, run_id)
    return {**plan, "remaining": drain(settings, store)}


def complete(settings, store, run_id, completion):
    """Commit old-run removal and successful completion together, then reclaim files."""
    result = completion["result"]
    run = store.get(run_id)
    targets = run["config"].get("prior_shorts", {}).get("replace", {})
    if not targets or "replacement" in run["result"]:
        return store.update(run_id, **completion)
    if result["coverage"] != "complete" or not result["ready"] or result["held"]:
        completion["message"] += (
            " Previous results kept because this run has no new clips or needs attention."
        )
        return store.update(run_id, **completion)
    try:
        with lock(settings.work / "buffer-publishing.lock"), store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT intent FROM runs WHERE id=?", (run_id,)).fetchone()[0]:
                raise ValueError
            for clip in result["ready"]:
                saved = db.execute(
                    "SELECT revision,body FROM clips WHERE run_id=? AND id=?", (run_id, clip["clip_id"])
                ).fetchone()
                if not saved:
                    raise ValueError
                path = settings.ready / clip["clip_id"] / str(saved["revision"]) / "short.mp4"
                body = json.loads(saved["body"])
                if (
                    body.get("status") != "ready"
                    or not path.is_file()
                    or not path.stat().st_size
                    or (body.get("video_sha256") and digest(path) != body["video_sha256"])
                ):
                    raise ValueError
            for rid, token in targets.items():
                if preview(db, rid)["token"] != token:
                    raise ValueError
            for rid in targets:
                retire(db, settings, rid)
            # Keep the ranges on the new source clock if its matching export expires later.
            db.executemany(
                "INSERT OR IGNORE INTO skipped_moments VALUES(?,?,?)",
                [(run["config"]["video"], a, b) for a, b in run["config"]["prior_shorts"]["ranges"]],
            )
            result["replacement"] = list(targets)
            completion["message"] += " Previous results replaced. Scheduled clips kept."
            store.write_update(db, run_id, completion)
    except (ValueError, KeyError, OSError, LockBusyError):
        completion["message"] += (
            " Previous results changed or could not be removed safely. Check Runs & clips."
        )
        return store.update(run_id, **completion)
    if drain(settings, store):
        store.update(run_id, message=completion["message"] + " Retry file removal in Cleanup.")
