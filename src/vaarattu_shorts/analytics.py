"""Local usage history. A run has one live or archived contribution, never both."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from functools import lru_cache
import json
import re
import sqlite3
import time
from zoneinfo import ZoneInfo

from .contracts import source_url
from .library import matches
from .storage import REVIEW_STATUS_SQL

ZONE = ZoneInfo("Europe/Helsinki")


def day(timestamp):
    return datetime.fromtimestamp(timestamp, ZONE).date().isoformat()


def phase(step, listen):
    for prefixes, name in (
        (("discovery-", "scan-", "chat-peak-", "second-look-"), "Discovery"),
        (("verify-",), "Candidate checks"),
        (("review-priority", "episode-screen", "shortlist-"), "Shortlisting"),
        (("gpt-transcribe",), "Transcript refinement"),
        (("shorts-editor",), "Final edit with audio" if listen else "Final edit from text"),
        (("word-correction", "caption"), "Caption corrections"),
        (("episode-edit",), "Scene editing"),
        (("episode-rank",), "Edited ranking"),
        (("episode-", "critic-"), "Pacing review"),
        (("highlight-copy", "publishing-copy"), "Title and description"),
        (("thumbnail", "highlight-thumbnail"), "Thumbnail"),
        (("tighten", "speech-"), "Speech cuts"),
        (("revise-", "edit-", "instructed-"), "Revisions"),
        (("context",), "Context review"),
    ):
        if step.startswith(prefixes):
            return name
    return "Other"


def catalog(db):
    videos = {}
    for provider in ("youtube", "twitch"):
        for (body,) in db.execute(f"SELECT body FROM {provider}_videos"):
            video = json.loads(body)
            if video.get("url") and video.get("title"):
                videos[video["url"]] = dict(video, provider=provider)
    pairs, _ = matches(list(videos.values()))
    groups = {part["url"]: vod["url"] for vod, parts in pairs for part in parts}
    return videos, groups


def source(config, identity, videos, work):
    if "manifest" in config:
        manifest = config["manifest"]
        duration = sum((x["end_us"] - x["start_us"]) / 1e6 for x in config.get("segments", []))
        return (
            config.get("manifest_id") or identity,
            (config.get("project_title") or manifest.get("title") or identity),
            duration or manifest.get("duration"),
        )
    try:
        _, _, url = source_url(config.get("video") or "")
    except ValueError:
        return identity, identity, None
    video = videos.get(url)
    if not video:
        try:
            video = json.loads((work / "runs" / identity / "metadata.checkpoint.json").read_bytes())["result"]
        except (OSError, ValueError, KeyError):
            video = {}
    return url, video.get("title") or url, video.get("duration")


def reviews(db, identity):
    rows = db.execute(
        f"""SELECT clips.run_id, {REVIEW_STATUS_SQL}, COUNT(*)
            FROM clips LEFT JOIN clip_reviews ON clip_reviews.clip_id=clips.id
            WHERE (? IS NULL OR clips.run_id=?) AND json_extract(clips.body,'$.status')='ready'
            GROUP BY 1,2""",
        (identity, identity),
    )
    counts = defaultdict(Counter)
    for run_id, status, count in rows:
        counts[run_id][status] = count
    return counts


@lru_cache(maxsize=2048)
def local_metric(path, mtime):
    # Checkpoints can be replaced on resume. Cache only the small derived value.
    if path.suffix == ".json":
        return json.loads(path.read_bytes()).get("version")
    elapsed = re.findall(rb"chunk-\d+: [\d.]+s audio in ([\d.]+)s", path.read_bytes())
    return sum(map(float, elapsed)) if elapsed else None


def recorded(path):
    try:
        return local_metric(path, path.stat().st_mtime_ns)
    except (OSError, ValueError):
        return None


def live(db, work, pipeline, videos, identity=None):
    """Read a consistent snapshot. Only retain source metadata, settings and numeric usage."""
    counts = reviews(db, identity)
    runs = {}
    timers = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='processing_time'").fetchone():
        for key, elapsed, started in db.execute("SELECT run_id,elapsed,started FROM processing_time"):
            timers[key] = elapsed + (max(0, time.time() - started) if started else 0)
    for row in db.execute(
        "SELECT id,config,created,state,stage,request_key,json_extract(result,'$.scheduled_only') AS kept "
        "FROM runs WHERE ? IS NULL OR id=?",
        (identity, identity),
    ):
        key = row["id"]
        cfg = json.loads(row["config"])
        url, title, duration = source(cfg, key, videos, work)
        folder = work / "runs" / key
        shorts = pipeline == "Shorts"
        version = recorded(folder / "selection.checkpoint.json") if shorts else None
        votes = counts[key]
        provider = cfg.get("provider", "unknown")
        batch = row["request_key"].split(":", 2)
        runs[key] = dict(
            id=key,
            pipeline=pipeline,
            title=title,
            source=url,
            duration=duration,
            state=row["state"],
            stage=row["stage"],
            created=row["created"],
            date=day(row["created"]),
            worker=timers.get(key),
            provider=provider,
            version=version,
            asr_seconds=recorded(folder / "asr" / "asr.log") if shorts else None,
            model=cfg.get(provider + "_model"),
            effort=cfg.get("reasoning_effort") or cfg.get("discovery_reasoning"),
            editor=("Audio" if cfg.get("astra_audio") else "Text") if cfg.get("shorts_editor") else "Off",
            mode=cfg.get("reprocess_mode") or "fresh",
            cap=cfg.get("budget_usd"),
            generated=votes.total(),
            approved=votes["approved"] + votes["ready_to_post"],
            rejected=votes["not_approved"],
            scheduled_only=bool(row["kept"]),
            batch=batch[1] if len(batch) == 3 and batch[0] == "batch" else None,
            usage=[],
            asr=cfg.get("asr"),
        )
    totals = defaultdict(Counter)
    for run_id, actual, amount, status, body in db.execute(
        "SELECT run_id,actual,amount,status,body FROM requests LEFT JOIN request_usage ON request_id=id "
        "WHERE ? IS NULL OR run_id=?",
        (identity, identity),
    ):
        run = runs[run_id]
        b = json.loads(body or "{}")
        provider = b.get("provider") or run["provider"]
        model = b.get("model") or "Unknown model"
        label = phase(b.get("step") or "", run["editor"] == "Audio")
        if label == "Discovery":
            run["model"] = model
            run["effort"] = b.get("reasoning_effort") or run["effort"]
        group = totals[run_id, day(b.get("created") or run["created"]), provider, model, label]
        group["calls"] += 1
        group["cost"] += actual or 0
        group["pending"] += amount if status == "reserved" else 0
        for field in (
            "input_tokens",
            "output_tokens",
            "cached_input_tokens",
            "reasoning_tokens",
            "elapsed_seconds",
            "audio_seconds",
            "audio_cost",
        ):
            if b.get(field) is not None:
                group[field] += b[field]
    for (run_id, date, provider, model, label), values in totals.items():
        runs[run_id]["usage"].append(dict(date=date, provider=provider, model=model, phase=label, **values))
    return runs


def merge_history(run, saved):
    # A scheduled-only remnant still receives usage, but its deleted clips no
    # longer contribute to live review counts. Keep the pre-deletion totals.
    run["batch"] = run.get("batch") or saved.get("batch")
    if run["scheduled_only"]:
        for field in ("generated", "approved", "rejected", "version", "asr_seconds"):
            run[field] = saved.get(field)
        run["archived"] = True


def save(work, snapshots):
    # Commit before the source transaction may delete anything. If it rolls back,
    # live data still wins. The unique key also makes repeat imports harmless.
    with closing(sqlite3.connect(work / "usage-history.sqlite3")) as ledger, ledger:
        ledger.execute("CREATE TABLE IF NOT EXISTS history(id TEXT PRIMARY KEY, body TEXT NOT NULL)")
        for run in snapshots:
            prior = ledger.execute("SELECT body FROM history WHERE id=?", (run["id"],)).fetchone()
            if prior:
                merge_history(run, json.loads(prior[0]))
        ledger.executemany(
            "INSERT INTO history VALUES(?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
            [(r["id"], json.dumps(r, separators=(",", ":"), allow_nan=False)) for r in snapshots],
        )


def archive(db, work, run_id):
    run = live(db, work, "Shorts", catalog(db)[0], run_id)[run_id]
    try:
        save(work, [run])
    except sqlite3.Error as exc:
        raise ValueError("Couldn’t save usage history. The previous run was kept.") from exc


def report(work, store, highlights):
    with store.connect() as db:
        db.execute("BEGIN")
        videos, groups = catalog(db)
        runs = live(db, work, "Shorts", videos)
    with highlights.connect() as db:
        db.execute("BEGIN")
        runs.update(live(db, work, "Highlights", videos))
    path = work / "usage-history.sqlite3"
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as ledger:
            for key, body in ledger.execute("SELECT id,body FROM history"):
                if key not in runs:
                    runs[key] = dict(json.loads(body), archived=True)
                else:
                    merge_history(runs[key], json.loads(body))
    for run in runs.values():
        run["group"] = groups.get(run["source"], run["source"])
    now = time.time()
    return dict(today=day(now), updated=now, runs=sorted(runs.values(), key=lambda r: -r["created"]))
