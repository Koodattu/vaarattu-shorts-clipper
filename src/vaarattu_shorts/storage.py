from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


REVIEW_STATUS_SQL = (
    "CASE WHEN clip_reviews.revision=clips.revision THEN clip_reviews.status "
    "WHEN clip_reviews.status IN ('approved','ready_to_post') THEN 'approved' ELSE 'unreviewed' END"
)
REVIEW_WORK_SQL = "(" + " OR ".join(
    f"COALESCE(json_extract(result, '$.{key}'), 0) != 0"
    for key in ("caption_check_requested", "tighten_requested", "context_repair_requested", "rerender_requested")
) + " OR stage='rerender')"


def atomic_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temp.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, allow_nan=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


class BusyError(Exception):
    pass


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL,
                    config TEXT NOT NULL, state TEXT NOT NULL, stage TEXT NOT NULL DEFAULT 'queued',
                    message TEXT NOT NULL DEFAULT '', intent TEXT NOT NULL DEFAULT '',
                    progress REAL NOT NULL DEFAULT 0, created REAL NOT NULL, updated REAL NOT NULL,
                    spent REAL NOT NULL DEFAULT 0, reserved REAL NOT NULL DEFAULT 0,
                    result TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS processing_time(
                    run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
                    elapsed REAL NOT NULL DEFAULT 0, started REAL
                );
                CREATE TRIGGER IF NOT EXISTS start_processing AFTER UPDATE OF state ON runs
                WHEN NEW.state='running' AND OLD.state!='running'
                BEGIN
                    INSERT INTO processing_time(run_id,started) VALUES(NEW.id,NEW.updated)
                    ON CONFLICT(run_id) DO UPDATE SET started=NEW.updated;
                END;
                CREATE TRIGGER IF NOT EXISTS stop_processing AFTER UPDATE OF state ON runs
                WHEN OLD.state='running' AND NEW.state!='running'
                BEGIN
                    UPDATE processing_time SET elapsed=elapsed+MAX(0,NEW.updated-started),started=NULL
                    WHERE run_id=NEW.id AND started IS NOT NULL;
                END;
                DROP INDEX IF EXISTS one_active;
                CREATE TABLE IF NOT EXISTS preferences(key TEXT PRIMARY KEY, value INTEGER NOT NULL);
                INSERT OR IGNORE INTO preferences VALUES('max_concurrent_jobs', 1);
                CREATE TABLE IF NOT EXISTS layouts(id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS layout_frames(
                    layout_id TEXT PRIMARY KEY REFERENCES layouts(id) ON DELETE CASCADE,
                    name TEXT NOT NULL, image BLOB NOT NULL, width INTEGER, height INTEGER
                );
                CREATE TABLE IF NOT EXISTS skipped_moments(
                    video TEXT NOT NULL, start_us INTEGER NOT NULL, end_us INTEGER NOT NULL,
                    PRIMARY KEY(video,start_us,end_us)
                );
                CREATE TABLE IF NOT EXISTS pending_removals(
                    kind TEXT NOT NULL, owner TEXT NOT NULL, PRIMARY KEY(kind,owner)
                );
                CREATE TABLE IF NOT EXISTS clips(
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
                    revision INTEGER NOT NULL, body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS clip_reviews(
                    clip_id TEXT PRIMARY KEY REFERENCES clips(id),
                    revision INTEGER NOT NULL, status TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS requests(
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
                    amount REAL NOT NULL, actual REAL, status TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS posting_plan(
                    id TEXT PRIMARY KEY, clip_id TEXT UNIQUE NOT NULL REFERENCES clips(id),
                    revision INTEGER NOT NULL, scheduled_at TEXT NOT NULL,
                    local_date TEXT UNIQUE NOT NULL, timezone TEXT NOT NULL,
                    deliveries TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS buffer_publications(
                    clip_id TEXT PRIMARY KEY REFERENCES clips(id), body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS clip_publishing_copy(
                    clip_id TEXT PRIMARY KEY REFERENCES clips(id), body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS buffer_previews(
                    id TEXT PRIMARY KEY, expires REAL NOT NULL, body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS request_usage(
                    request_id TEXT PRIMARY KEY REFERENCES requests(id), body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS youtube_channels(id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS youtube_videos(
                    id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, published TEXT NOT NULL, body TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS youtube_channel_date ON youtube_videos(channel_id, published);
                CREATE TABLE IF NOT EXISTS twitch_channels(id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS twitch_videos(
                    id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, published TEXT NOT NULL, body TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS twitch_channel_date ON twitch_videos(channel_id, published);
                PRAGMA user_version=1;
            """)
            db.execute("BEGIN IMMEDIATE")
            frame_columns = {row["name"] for row in db.execute("PRAGMA table_info(layout_frames)")}
            for column in ("width", "height"):
                if column not in frame_columns:
                    db.execute(f"ALTER TABLE layout_frames ADD COLUMN {column} INTEGER")
            review_columns = {row["name"] for row in db.execute("PRAGMA table_info(clip_reviews)")}
            if "note" not in review_columns:
                db.execute("ALTER TABLE clip_reviews ADD COLUMN note TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def unpack(row):
        if row is None:
            raise KeyError("Not found")
        value = dict(row)
        for field in ("config", "result", "body"):
            if field in value:
                value[field] = json.loads(value[field])
        return value

    def get(self, run_id):
        with self.connect() as db:
            return self.unpack(db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())

    def runs(self):
        with self.connect() as db:
            return [self.unpack(r) for r in db.execute("SELECT * FROM runs ORDER BY created DESC LIMIT 100")]

    def channel(self, channel_id):
        with self.connect() as db:
            row = db.execute("SELECT body FROM youtube_channels WHERE id=?", (channel_id,)).fetchone()
            return json.loads(row["body"]) if row else None

    def save_video_page(self, channel, videos):
        with self.connect() as db:
            for video in videos:
                db.execute(
                    "INSERT INTO youtube_videos VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                    "channel_id=excluded.channel_id,published=excluded.published,body=excluded.body",
                    (video["id"], channel["id"], video["published"], json.dumps(video, ensure_ascii=False)),
                )
            db.execute(
                "INSERT INTO youtube_channels VALUES(?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                (channel["id"], json.dumps(channel, ensure_ascii=False)),
            )

    def twitch_channel(self, channel_id):
        with self.connect() as db:
            row = db.execute("SELECT body FROM twitch_channels WHERE id=?", (channel_id,)).fetchone()
            return json.loads(row["body"]) if row else None

    def save_twitch_catalog(self, channel, videos):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE twitch_videos SET body=json_set(body,'$.available',json('false')) WHERE channel_id=?",
                       (channel["id"],))
            for video in videos:
                db.execute(
                    "INSERT INTO twitch_videos VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                    "channel_id=excluded.channel_id,published=excluded.published,body=excluded.body",
                    (video["id"], channel["id"], video["published"], json.dumps(video, ensure_ascii=False)),
                )
            db.execute("INSERT INTO twitch_channels VALUES(?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                       (channel["id"], json.dumps(channel, ensure_ascii=False)))

    def remember_twitch_video(self, channel_id, video):
        with self.connect() as db:
            # Preserve fetched thumbnails and availability. Processing may resume from
            # an old metadata checkpoint after Twitch has already removed the VOD.
            db.execute("INSERT INTO twitch_videos VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                       "body=json_patch(twitch_videos.body,json_remove(excluded.body,'$.available')),"
                       "published=excluded.published WHERE twitch_videos.channel_id=excluded.channel_id",
                       (video["id"], channel_id, video["published"], json.dumps(video, ensure_ascii=False)))

    def videos(self, channel_id):
        return self.library_videos(channel_id)

    def library_videos(self, channel_id, twitch_channel=None):
        with self.connect() as db:
            db.execute("BEGIN")
            from .reprocess import history
            videos, runs = self.library_data(db, channel_id, twitch_channel)
            history(db, videos, runs, self.path.parent)
            return videos

    def library_data(self, db, channel_id, twitch_channel):
        from .library import with_history

        videos = [{**json.loads(r["body"]), "provider": "youtube"} for r in db.execute(
            "SELECT body FROM youtube_videos WHERE channel_id=?", (channel_id,))]
        if twitch_channel:
            videos.extend({**json.loads(r["body"]), "provider": "twitch"} for r in db.execute(
                "SELECT body FROM twitch_videos WHERE channel_id=?", (twitch_channel,)))
        runs = [self.unpack(r) for r in db.execute(
            "SELECT id,state,config,result FROM runs ORDER BY created DESC,rowid DESC")]
        for video in videos:
            if video["provider"] == "youtube":
                video.setdefault("url", f"https://www.youtube.com/watch?v={video['id']}")
                video.setdefault("title", "")
        videos.sort(key=lambda v: v["url"])
        videos.sort(key=lambda v: v["published"], reverse=True)
        return with_history(videos, runs), runs

    def admit(self, config: dict, request_key: str) -> str:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT id,config FROM runs WHERE request_key=?", (request_key,)).fetchone()
            if old:
                original = json.loads(old["config"])
                if "prior_shorts" not in config:
                    original.pop("prior_shorts", None)
                if original != config:
                    raise ValueError("This request key belongs to a different run.")
                return old["id"]
            if "reprocess_mode" in config and "prior_shorts" not in config:
                from .reprocess import prepare
                config = prepare(self, db, config)
            run_id = uuid.uuid4().hex
            db.execute(
                "INSERT INTO runs(id,request_key,config,state,created,updated) VALUES(?,?,?,'queued',?,?)",
                (run_id, request_key, json.dumps(config), time.time(), time.time()),
            )
            return run_id

    def update(self, run_id, **fields):
        with self.connect() as db:
            self.write_update(db, run_id, fields)

    @staticmethod
    def write_update(db, run_id, fields):
        fields = dict(fields)
        allowed = {"state", "stage", "message", "intent", "progress", "result"}
        if not fields.keys() <= allowed:
            raise ValueError("Invalid update")
        fields["updated"] = time.time()
        if "result" in fields:
            fields["result"] = json.dumps(fields["result"], ensure_ascii=False)
        db.execute(
            "UPDATE runs SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=?",
            (*fields.values(), run_id),
        )

    def control(self, run_id, action):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = self.unpack(db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())
            if self.media_cleaned(run):
                raise ValueError("Source media was cleaned up. Start a new run to process this recording again.")
            state, intent = run["state"], run["intent"]
            stage, result = run["stage"], run["result"]
            if action == "review-all" and state == "completed":
                state, intent, stage = "queued", "", "review-priority"
                result = {**result, "review_all_requested": True}
            elif action == "recheck" and state == "completed":
                state, intent, stage = "queued", "", "recheck"
                result = {**result, "selection_recheck_requested": True}
            elif action == "resume" and state in {"paused", "failed", "cancelled"}:
                state, intent = "queued", ""
            elif action in {"pause", "cancel"} and state in {"queued", "running", "paused"}:
                if state == "running":
                    intent = action
                else:
                    state, intent = ("paused" if action == "pause" else "cancelled"), ""
            else:
                raise ValueError("This action is unavailable for the current run.")
            db.execute(
                "UPDATE runs SET state=?,intent=?,stage=?,result=?,updated=? WHERE id=?",
                (state, intent, stage, json.dumps(result), time.time(), run_id),
            )

    def recover(self):
        # Called only while holding the OS worker singleton; previous owned children have died.
        with self.connect() as db:
            db.execute(
                "UPDATE runs SET state=CASE intent WHEN 'cancel' THEN 'cancelled' "
                "WHEN 'pause' THEN 'paused' ELSE 'queued' END,intent='' WHERE state='running'"
            )

    def concurrency(self):
        with self.connect() as db:
            return db.execute("SELECT value FROM preferences WHERE key='max_concurrent_jobs'").fetchone()[0]

    def set_concurrency(self, value):
        if type(value) is not int or not 1 <= value <= 4:
            raise ValueError("Choose 1–4 concurrent jobs.")
        with self.connect() as db:
            db.execute("UPDATE preferences SET value=? WHERE key='max_concurrent_jobs'", (value,))

    def claim(self, *, review=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            limit = db.execute("SELECT value FROM preferences WHERE key='max_concurrent_jobs'").fetchone()[0]
            running = db.execute(
                f"SELECT COUNT(*) FROM runs WHERE state='running' AND NOT {REVIEW_WORK_SQL}"
            ).fetchone()[0]
            if review is True or running >= limit:
                if review is False:
                    return None
                eligible = REVIEW_WORK_SQL
            elif review is False:
                eligible = f"NOT {REVIEW_WORK_SQL}"
            else:
                eligible = "1"
            row = db.execute(
                f"SELECT id FROM runs WHERE state='queued' AND {eligible} ORDER BY created LIMIT 1"
            ).fetchone()
            if row:
                db.execute("UPDATE runs SET state='running',updated=? WHERE id=?", (time.time(), row["id"]))
                return row["id"]
        return None

    def reserve(self, run_id, amount, cap, metadata=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT spent,reserved FROM runs WHERE id=?", (run_id,)).fetchone()
            if amount > 0 and row["spent"] + row["reserved"] + amount > cap + 1e-10:
                raise ValueError("Spending limit reached. Completed work is saved.")
            request_id = uuid.uuid4().hex
            db.execute("INSERT INTO requests VALUES(?,?,?,NULL,'reserved')", (request_id, run_id, amount))
            db.execute(
                "INSERT INTO request_usage VALUES(?,?)",
                (request_id, json.dumps({**(metadata or {}), "created": time.time()})),
            )
            db.execute("UPDATE runs SET reserved=reserved+? WHERE id=?", (amount, run_id))
            return request_id

    def settle(self, request_id, actual, usage=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            if row["status"] != "reserved":
                return
            if usage is not None:
                saved = db.execute(
                    "SELECT body FROM request_usage WHERE request_id=?", (request_id,)
                ).fetchone()
                body = {**(json.loads(saved["body"]) if saved else {}), **usage}
                db.execute(
                    "INSERT INTO request_usage VALUES(?,?) ON CONFLICT(request_id) DO UPDATE SET body=excluded.body",
                    (request_id, json.dumps(body)),
                )
            if actual is None:
                return
            db.execute(
                "UPDATE runs SET reserved=MAX(0,reserved-?),spent=spent+? WHERE id=?",
                (row["amount"], actual, row["run_id"]),
            )
            db.execute("UPDATE requests SET actual=?,status='settled' WHERE id=?", (actual, request_id))

    def usage(self, run_id):
        with self.connect() as db:
            db.execute("BEGIN")
            run = self.unpack(db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())
            requests = []
            for row in db.execute(
                "SELECT r.*,u.body FROM requests r LEFT JOIN request_usage u ON u.request_id=r.id "
                "WHERE r.run_id=? ORDER BY r.rowid",
                (run_id,),
            ):
                body = json.loads(row["body"] or "{}")
                requests.append(
                    {
                        **body,
                        "id": row["id"],
                        "status": row["status"],
                        "reserved_usd": None
                        if body.get("provider") == "codex"
                        else row["amount"]
                        if row["status"] == "reserved"
                        else 0,
                        "estimated_cost_usd": None if body.get("provider") == "codex" else row["actual"],
                    }
                )
        fields = ("input_tokens", "output_tokens", "cached_input_tokens", "reasoning_tokens")
        totals = {field: sum(r.get(field) or 0 for r in requests) for field in fields}
        paid = [r for r in requests if r.get("provider") not in {None, "local", "codex"}]
        providers = {r["provider"] for r in requests if r.get("provider")}
        codex = not (run["spent"] or run["reserved"]) and (
            providers == {"codex"} or (not providers and run["config"].get("provider") == "codex")
        )
        limit = paid[-1].get("budget_usd") if paid else None
        if limit is None:
            limit = run["config"].get("budget_usd", 0)
        return {
            "run_id": run_id,
            "currency": "USD",
            "models_used": sorted({r["model"] for r in requests if r.get("model")}),
            "pricing_basis": "codex_subscription" if codex else "standard_uncached_conservative",
            "estimated_cost_usd": None if codex else run["spent"],
            "reserved_usd": None if codex else run["reserved"],
            "budget_usd": None if codex else limit,
            "request_count": len(requests),
            "unreported_requests": sum(
                r.get("audio_seconds") is None and any(r.get(f) is None for f in fields[:2]) for r in requests
            ),
            "reported_counts": {field: sum(r.get(field) is not None for r in requests) for field in fields},
            **totals,
            "total_tokens": totals["input_tokens"] + totals["output_tokens"],
            "requests": requests,
        }

    def layouts(self):
        with self.connect() as db:
            return [self.unpack(r) for r in db.execute(
                "SELECT layouts.*, layout_frames.name AS screenshot_name, "
                "layout_frames.width AS screenshot_width, layout_frames.height AS screenshot_height FROM layouts "
                "LEFT JOIN layout_frames ON layouts.id=layout_frames.layout_id"
            )]

    def layout(self, layout_id):
        with self.connect() as db:
            return self.unpack(db.execute("SELECT * FROM layouts WHERE id=?", (layout_id,)).fetchone())[
                "body"
            ]

    def add_layout(self, body, screenshot=None):
        body = {**body, "name": body["name"].strip()}
        if not body["name"]:
            raise ValueError("Enter a preset name.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            matches = [r["id"] for r in db.execute("SELECT * FROM layouts ORDER BY rowid")
                       if json.loads(r["body"])["name"].strip().casefold() == body["name"].casefold()]
            layout_id = matches[0] if matches else uuid.uuid4().hex
            db.execute(
                "INSERT INTO layouts VALUES(?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                (layout_id, json.dumps(body)),
            )
            if screenshot is not None:
                db.execute(
                    "INSERT INTO layout_frames(layout_id,name,image,width,height) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(layout_id) DO UPDATE SET name=excluded.name, image=excluded.image, "
                    "width=excluded.width, height=excluded.height",
                    (layout_id, *screenshot),
                )
            for duplicate in matches[1:]:
                db.execute("DELETE FROM layouts WHERE id=?", (duplicate,))
        return layout_id

    def layout_frame(self, layout_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM layout_frames WHERE layout_id=?", (layout_id,)).fetchone()
            if row is None:
                raise KeyError(layout_id)
            return row["image"]

    def delete_layout(self, layout_id):
        with self.connect() as db:
            if not db.execute("DELETE FROM layouts WHERE id=?", (layout_id,)).rowcount:
                raise KeyError(layout_id)

    def clips(self, run_id=None):
        with self.connect() as db:
            return [self.unpack(r) for r in db.execute(
                f"SELECT clips.*, {REVIEW_STATUS_SQL} AS review_status, "
                "COALESCE(CASE WHEN clip_reviews.revision=clips.revision THEN clip_reviews.note END, '') AS review_note "
                "FROM clips JOIN runs ON runs.id=clips.run_id "
                "LEFT JOIN clip_reviews ON clip_reviews.clip_id=clips.id "
                + ("WHERE clips.run_id=? ORDER BY clips.rowid" if run_id is not None
                   else "ORDER BY runs.created DESC, clips.rowid DESC"),
                (run_id,) if run_id is not None else (),
            )]

    def media_cleaned(self, run):
        return run["result"].get("media_cleaned") or (
            self.path.parent / "runs" / run["id"] / "media-cleanup.json"
        ).is_file()

    def clip(self, clip_id):
        with self.connect() as db:
            return self.unpack(db.execute(
                f"SELECT clips.*, {REVIEW_STATUS_SQL} AS review_status, "
                "COALESCE(CASE WHEN clip_reviews.revision=clips.revision THEN clip_reviews.note END, '') AS review_note "
                "FROM clips LEFT JOIN clip_reviews ON clip_reviews.clip_id=clips.id "
                "WHERE clips.id=?", (clip_id,),
            ).fetchone())

    def review_clip(self, clip_id, expected_revision, status, note=None):
        if status not in {"unreviewed", "approved", "not_approved", "ready_to_post"}:
            raise ValueError("Choose Unreviewed, Approved, Not approved or Ready for posting.")
        if note is not None and (not isinstance(note, str) or len(note) > 2000):
            raise ValueError("Keep the review reason within 2,000 characters.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            clip = self.unpack(db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone())
            if clip["revision"] != expected_revision:
                raise ValueError("This clip changed. Reload it before reviewing.")
            body = clip["body"]
            if body.get("context_request", {}).get("status") == "pending":
                raise ValueError("Wait for the context review to finish before deciding on this clip.")
            reject_held = status == "not_approved" and body.get("status") == "held" and db.execute(
                "SELECT state FROM runs WHERE id=?", (clip["run_id"],)
            ).fetchone()["state"] == "completed"
            if not reject_held and (body.get("status") not in {"ready", "held"} or not body.get("folder")
                    or not (Path(body["folder"]) / "short.mp4").is_file()):
                raise ValueError("Wait for a rendered preview before reviewing this clip.")
            if status == "ready_to_post":
                run = self.unpack(db.execute("SELECT * FROM runs WHERE id=?", (clip["run_id"],)).fetchone())
                if body["status"] != "ready" or run["state"] != "completed":
                    raise ValueError("Finish this recording's work before marking the final video ready for posting.")
                if any((body.get(key) or {}).get("status") == "pending" for key in ("caption_check", "tighten_check")):
                    raise ValueError("Finish the pending clip check before marking it ready for posting.")
            if note is None:
                previous = db.execute(
                    "SELECT note FROM clip_reviews WHERE clip_id=? AND revision=?",
                    (clip_id, expected_revision),
                ).fetchone()
                note = previous["note"] if previous else ""
            db.execute(
                "INSERT INTO clip_reviews(clip_id,revision,status,note) VALUES(?,?,?,?) "
                "ON CONFLICT(clip_id) DO UPDATE SET "
                "revision=excluded.revision,status=excluded.status,note=excluded.note",
                (clip_id, expected_revision, status, note.strip()),
            )

    def save_clip(self, clip_id, run_id, revision, body):
        with self.connect() as db:
            db.execute(
                "INSERT INTO clips VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "revision=excluded.revision,body=excluded.body",
                (clip_id, run_id, revision, json.dumps(body)),
            )

    def queue_edit(self, clip_id, expected_revision, body):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            clip = self.unpack(db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone())
            if clip["revision"] != expected_revision:
                raise ValueError("This clip changed. Reload it before saving.")
            run = self.unpack(db.execute("SELECT * FROM runs WHERE id=?", (clip["run_id"],)).fetchone())
            if self.media_cleaned(run):
                raise ValueError("Source media was cleaned up. This final video is preserved, but editing requires a new run.")
            if clip["body"].get("context_request", {}).get("status") == "pending":
                raise ValueError("Finish or resume this clip's context review before editing it.")
            if (clip["body"].get("caption_check") or {}).get("status") == "pending":
                raise ValueError("Finish or resume this clip's caption check before editing it.")
            if (clip["body"].get("tighten_check") or {}).get("status") == "pending":
                raise ValueError("Finish or resume the tighter edit check before editing this clip.")
            active = db.execute(
                "SELECT id FROM runs WHERE id=? AND state IN ('queued','running','paused')", (clip["run_id"],)
            ).fetchone()
            if active:
                raise BusyError(active["id"])
            revision = expected_revision + 1
            db.execute("UPDATE clips SET revision=?,body=? WHERE id=?", (revision, json.dumps(body), clip_id))
            result = json.loads(db.execute("SELECT result FROM runs WHERE id=?", (clip["run_id"],)).fetchone()["result"])
            result["rerender_requested"] = True
            db.execute(
                "UPDATE runs SET state='queued',stage='rerender',intent='',message='',progress=0,result=? WHERE id=?",
                (json.dumps(result), clip["run_id"]),
            )
            return revision

    def queue_context(self, clip_id, request):
        return self.queue_clip_analysis(clip_id, request, "context_request", "context_repair_requested", "context-repair")

    def queue_clip_analysis(self, clip_id, request, body_key, result_key, stage):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            clip = self.unpack(db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone())
            if clip["revision"] != request["expected_revision"]:
                raise ValueError("This clip changed. Reload it before requesting a check.")
            run = self.unpack(db.execute("SELECT * FROM runs WHERE id=?", (clip["run_id"],)).fetchone())
            if self.media_cleaned(run):
                raise ValueError("Source media was cleaned up. Start a new run to edit this recording again.")
            if run["state"] != "completed":
                raise ValueError("Wait for this recording's current work to finish before requesting a check.")
            body = clip["body"]
            if body["status"] != "ready" or not body.get("folder") or not (Path(body["folder"]) / "short.mp4").is_file():
                raise ValueError("Choose a clip with a finished preview to request a check.")
            request = {**request, "id": uuid.uuid4().hex, "status": "pending", "note": request.get("note", "").strip()}
            db.execute("UPDATE clips SET body=? WHERE id=?", (json.dumps({**body, body_key: request}), clip_id))
            result = {**run["result"], result_key: clip_id}
            db.execute(
                "UPDATE runs SET state='queued',stage=?,intent='',message='',progress=0,result=?,updated=? WHERE id=?",
                (stage, json.dumps(result), time.time(), clip["run_id"]),
            )
            return {"run_id": clip["run_id"], "revision": clip["revision"], "request_id": request["id"]}

    def recover_tighten(self, clip_id, expected_revision, request_id, action, note):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            clip = self.unpack(db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone())
            run = self.unpack(db.execute("SELECT * FROM runs WHERE id=?", (clip["run_id"],)).fetchone())
            request = clip["body"].get("tighten_check") or {}
            result = run["result"]
            if (clip["revision"] != expected_revision or request.get("id") != request_id
                    or request.get("status") != "pending" or result.get("tighten_requested") != clip_id):
                raise ValueError("This editing check changed. Reopen the dialog to see the current check.")
            if run["state"] not in {"failed", "paused", "cancelled"}:
                raise ValueError("This editing check is already active. Reopen the dialog to follow it.")
            if action == "retry":
                if self.media_cleaned(run):
                    raise ValueError("Source media was cleaned up. Start a new run to edit this recording again.")
                note = request.get("note", "") if note is None else note.strip()
                if request.get("mode") == "instructed" and not note:
                    raise ValueError("Describe how you want this clip edited.")
                request = {**request, "id": uuid.uuid4().hex, "note": note}
                state, stage, progress, message = "queued", "tighten", 0, "Editing check queued again."
            elif action == "discard":
                request = None
                result.pop("tighten_requested")
                state, stage, progress, message = "completed", "complete", 1, "Current clip kept."
            else:
                raise ValueError("Choose retry or discard for this editing check.")
            db.execute("UPDATE clips SET body=? WHERE id=?",
                       (json.dumps({**clip["body"], "tighten_check": request}), clip_id))
            db.execute("UPDATE runs SET state=?,stage=?,progress=?,intent='',message=?,result=?,updated=? WHERE id=?",
                       (state, stage, progress, message, json.dumps(result), time.time(), clip["run_id"]))

    def start_context(self, clip_id, expected_revision, request_id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            clip = self.unpack(db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone())
            request = clip["body"].get("context_request", {})
            if (clip["revision"] != expected_revision or request.get("id") != request_id
                    or request.get("status") != "pending"):
                raise ValueError("This context request changed. Reload the clip before continuing.")
            started = request.get("started_at") or time.time()
            body = {**clip["body"], "context_request": {**request, "started_at": started}}
            db.execute("UPDATE clips SET body=? WHERE id=?", (json.dumps(body), clip_id))
            return started

    def recover_context(self, clip_id, expected_revision, request_id, action, analysis=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            clip = self.unpack(db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone())
            run = self.unpack(db.execute("SELECT * FROM runs WHERE id=?", (clip["run_id"],)).fetchone())
            body = clip["body"]
            request = body.get("context_request", {})
            if (clip["revision"] != expected_revision or request.get("id") != request_id
                    or request.get("status") != "pending"
                    or run["result"].get("context_repair_requested") != clip_id):
                raise ValueError("This context request changed. Refresh the clip before recovering it.")
            state, intent, stage = run["state"], run["intent"], run["stage"]
            result, progress = dict(run["result"]), run["progress"]
            if action == "stop" and state in {"queued", "running"}:
                if state == "running":
                    intent = "cancel"
                    message = "Stopping context search. Waiting for the worker to stop safely."
                else:
                    state, intent = "cancelled", ""
                    message = "Context search stopped. Retry or keep the current clip."
            elif action in {"retry", "discard"} and state in {"failed", "cancelled", "paused", "completed"}:
                intent = ""
                if action == "retry":
                    request = {**request, "id": uuid.uuid4().hex, "status": "pending", "analysis": analysis}
                    request.pop("started_at", None)
                    request.pop("reason", None)
                    state, stage, progress = "queued", "context-repair", 0
                    message = "Context search queued again."
                else:
                    request = {**request, "status": "cancelled", "reason": "Current clip kept by user."}
                    result.pop("context_repair_requested", None)
                    state, stage, progress = "completed", "complete", 1
                    message = "Current clip kept. The unfinished context search was discarded."
                db.execute("UPDATE clips SET body=? WHERE id=?",
                           (json.dumps({**body, "context_request": request}), clip_id))
            else:
                raise ValueError("Stop the context search and wait for it to finish stopping before recovering it.")
            db.execute("UPDATE runs SET state=?,intent=?,stage=?,progress=?,message=?,result=?,updated=? WHERE id=?",
                       (state, intent, stage, progress, message, json.dumps(result), time.time(), clip["run_id"]))

    def resolve_context(self, clip_id, expected_revision, request_id, reason, revised=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            clip = self.unpack(db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone())
            request = clip["body"].get("context_request", {})
            if clip["revision"] != expected_revision or request.get("id") != request_id or request.get("status") != "pending":
                raise ValueError("This context request changed. Reload the clip before continuing.")
            body = {**(revised if revised is not None else clip["body"]), "context_request": {
                **request, "status": "expanded" if revised is not None else "unchanged", "reason": reason,
            }}
            revision = expected_revision + int(revised is not None)
            if revised is not None:
                body["previous_revision"] = expected_revision
            db.execute("UPDATE clips SET revision=?,body=? WHERE id=?", (revision, json.dumps(body), clip_id))
            return revision
