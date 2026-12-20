import base64
import binascii
import json
import os
import secrets
import threading
from tempfile import TemporaryDirectory
import uuid
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

from fastapi import Body, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BeforeValidator, Field, TypeAdapter

from . import analytics, buffer, caption_correction, clip_trim, catalog, delivery, discover, highlight_sources, highlights, r2, recordings, stream_data, tighten, twitch_catalog
from .context_repair import ContextRequest
from . import reprocess
from .contracts import REASONING_EFFORTS, ReasoningEffort, MIN_CLIP_US, ClipAnalysisOptions, EditRequest, LayoutSave, RunRequest, Word, clip_duration_limit, source_url
from .llm import PROVIDERS, check_provider, codex_settings
from .model_choices import preference, profiles, save_preference, with_override
from .models import CATALOG, model_path
from .pipeline import preflight
from .storage import BusyError, Store, atomic_json


def public_clip(clip):
    body = clip["body"]
    return {
        "id": clip["id"],
        "revision": clip["revision"],
        "run_id": clip["run_id"],
        "review_status": clip.get("review_status", "unreviewed"),
        "review_note": clip.get("review_note", ""),
        **{
            k: body.get(k)
            for k in (
                "status",
                "title",
                "start_us",
                "end_us",
                "flags",
                "review_notes",
                "review_rank",
                "review_selected",
                "audit_caption_warning",
                "caption_warning",
                "caption_correction_warning",
                "caption_check",
                "caption_corrections",
                "tighten_check",
                "speech_cuts",
                "speech_cut_history",
                "words",
                "source_url",
                "selection",
                "layout",
                "trim_silence",
                "video_encoder",
                "output_duration_us",
                "pacing",
                "previous_revision",
                "context_request",
                "context_expanded",
            )
        },
        "has_preview": bool(body.get("folder") and (Path(body["folder"]) / "short.mp4").exists()),
        "has_source": bool(body.get("section") and Path(body["section"]).exists()),
        "section_origin_us": body.get("mapping", {}).get("origin_us", 0),
        "caption_coverage": (
            {k: body["caption_transcript"][k] for k in ("profile", "start_us", "end_us")}
            if body.get("caption_transcript") else None
        ),
    }


def create_app(settings):
    settings.initialize()
    store = Store(settings.work / "state.sqlite3")
    token = secrets.token_urlsafe(32)
    catalog_lock = threading.Lock()
    app = FastAPI(title="Vaarattu Shorts", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    from .publishing_jobs import FillJob
    publishing_fill = FillJob(settings)
    highlights_store = highlights.store_for(settings)
    app.state.highlights_store = highlights_store
    static = Path(__file__).parent / "static"

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        host = request.headers.get("host", "")
        parsed = urlparse("http://" + host)
        if parsed.hostname not in {"127.0.0.1", "localhost"}:
            return JSONResponse({"detail": "This app is available only on this computer."}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin not in {
            f"http://127.0.0.1:{settings.port}",
            f"http://localhost:{settings.port}",
        }:
            return JSONResponse({"detail": "Request origin is not allowed."}, status_code=403)
        if request.method not in {"GET", "HEAD"}:
            if not secrets.compare_digest(request.headers.get("x-local-token", ""), token):
                return JSONResponse({"detail": "Reload this page before making changes."}, status_code=403)
            size = request.headers.get("content-length", "0")
            if not size.isdigit() or int(size) > 2_000_000:
                return JSONResponse({"detail": "This request is too large."}, status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: data: https://i.ytimg.com https://*.ttvnw.net https://*.jtvnw.net; media-src 'self'; "
            "style-src 'self'; script-src 'self'; frame-src https://www.youtube.com https://player.twitch.tv; "
            "frame-ancestors 'none'; base-uri 'none'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(BusyError)
    async def busy(_, exc):
        return JSONResponse(
            {"detail": "Finish or cancel this clip's run before editing it.", "run_id": str(exc)}, status_code=409
        )

    @app.exception_handler(KeyError)
    async def missing(_, exc):
        return JSONResponse({"detail": "This item was not found."}, status_code=404)

    @app.exception_handler(ValueError)
    async def invalid(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.get("/")
    def index():
        return FileResponse(static / "index.html")

    @app.get("/api/status")
    def status():
        models = {}
        for name in CATALOG:
            try:
                model_path(settings, name)
                models[name] = True
            except (ValueError, OSError, KeyError):
                models[name] = False
        return {
            "token": token,
            "max_concurrent_jobs": store.concurrency(),
            "models": models,
            "llm_profiles": profiles(),
            "llm_preference": preference(settings),
            "providers": {
                key: {
                    "model": spec["model"],
                    "reasoning_efforts": REASONING_EFFORTS.get(key, ()),
                    "configured": not spec["key"] or bool(os.environ.get(spec["key"])),
                    "available": not spec.get("unavailable"),
                    "reason": spec.get("unavailable", ""),
                }
                for key, spec in PROVIDERS.items()
            },
            "output": str(settings.ready),
            "model_cache": str(settings.models),
            "asr": {"batch_size": settings.asr_batch_size, "flash_attention": settings.asr_flash_attention},
        }

    @app.post("/api/llm-preference")
    def select_workspace_model(
        choice: str = Body(max_length=100),
        budget_usd: float | None = Body(default=None, gt=0, le=100, allow_inf_nan=False),
        reasoning_effort: ReasoningEffort | None = Body(default=None),
    ):
        return save_preference(settings, choice, budget_usd, reasoning_effort)

    @app.post("/api/concurrency")
    def concurrency(max_concurrent_jobs: int = Body(embed=True, ge=1, le=4)):
        store.set_concurrency(max_concurrent_jobs)
        return {"max_concurrent_jobs": store.concurrency()}

    @app.get("/api/videos")
    def videos():
        channel = store.channel(settings.youtube_channel_id)
        twitch = store.twitch_channel(settings.twitch_channel)
        return {
            "prepared_batch": reprocess.prepared_batch(settings),
            "channel_id": settings.youtube_channel_id,
            "channel_title": channel["title"] if channel else "",
            "configured": bool(os.environ.get("YOUTUBE_API_KEY", "").strip()),
            "fetched_at": channel["fetched_at"] if channel else None,
            "has_older": bool(channel and channel.get("next_page_token")),
            "twitch": {"channel": settings.twitch_channel, "configured": twitch_catalog.configured(),
                       "fetched_at": twitch["fetched_at"] if twitch else None},
            "videos": store.library_videos(settings.youtube_channel_id, settings.twitch_channel),
        }

    @app.post("/api/videos/{action}")
    def fetch_videos(action: str):
        if action not in {"refresh", "older", "twitch"}:
            raise HTTPException(404, "Action not found.")
        if not catalog_lock.acquire(blocking=False):
            raise HTTPException(409, "Channel videos are already being fetched.")
        try:
            if action == "twitch":
                twitch_catalog.fetch(settings, store)
            else:
                catalog.fetch_page(settings, store, older=action == "older")
            return videos()
        finally:
            catalog_lock.release()

    @app.get("/api/streams/search")
    def search_streams(video: str, q: str = ""):
        provider, vod_id, url = source_url(video)
        if len(q) > 300:
            raise ValueError("Use a VOD title of at most 300 characters.")
        saved = next((v for v in store.library_videos(settings.youtube_channel_id, settings.twitch_channel)
                      if v["url"] == url), {})
        title = q.strip() or saved.get("title", "")
        if provider == "twitch" and not title:
            with TemporaryDirectory(prefix="clip-source-") as folder:
                title = recordings.metadata(settings, url, Path(folder))["title"]
        return {**stream_data.search({"id": vod_id, "title": title, "provider": provider}), "recording_title": title}


    @app.get("/api/streams/{stream_id}")
    def get_stream(stream_id: int):
        if not 0 < stream_id <= 2147483647:
            raise ValueError("Enter a valid vaarattu.tv stream ID.")
        return stream_data.stream_detail(stream_id)

    @app.post("/api/highlights/resolve")
    def resolve_highlight(urls: list[str] = Body(embed=True, min_length=1, max_length=30),
                          collection: bool = Body(default=False), match_parts: bool = Body(default=True)):
        if any(len(url) > 500 for url in urls):
            raise ValueError("Use video URLs of at most 500 characters.")
        identity = uuid.uuid4().hex
        folder = settings.work / "highlights" / "manifests" / identity
        if not catalog_lock.acquire(blocking=False):
            raise HTTPException(409, "Channel videos are already being fetched. Try again shortly.")
        try:
            manifest = highlight_sources.resolve(settings, store, urls, folder, collection=collection, match_parts=match_parts)
        finally:
            catalog_lock.release()
        atomic_json(folder / "manifest.json", manifest)
        return {"id": identity, **manifest}

    limit = TypeAdapter(Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)])

    def resolve_requested_model(raw):
        pref = preference(settings)
        if pref["choice"] == "default" or not isinstance(raw, dict):
            return raw
        # Apply the effective route before its budget and local-model requirements are checked.
        return with_override({**raw, "budget_usd": limit.validate_python(raw.get("budget_usd", 0))}, pref)

    workspace_choice = BeforeValidator(resolve_requested_model)

    @app.post("/api/highlights", status_code=202)
    def start_highlight(body: Annotated[highlights.Start, workspace_choice], idempotency_key: str = Header(min_length=8, max_length=100)):
        path = settings.work / "highlights" / "manifests" / body.manifest_id / "manifest.json"
        if not path.is_file():
            raise ValueError("Load the recordings before starting.")
        manifest = highlight_sources.select_manifest(json.loads(path.read_text("utf-8")),
                    [s.model_dump() for s in body.segments] if body.segments is not None else None, body.project_title)
        manifests = preflight(settings, body)
        config = {**body.model_dump(), "manifest": manifest, "model_manifests": manifests,
                  "channel_id": settings.youtube_channel_id, "asr_batch_size": settings.asr_batch_size,
                  "asr_flash_attention": settings.asr_flash_attention,
                  **({"codex": codex_settings(body.codex_model)} if body.provider == "codex" else {})}
        return {"id": highlights_store.admit(config, idempotency_key)}

    @app.get("/api/analytics")
    def analytics_report():
        return analytics.report(settings.work, store, highlights_store)

    @app.get("/api/highlights")
    def list_highlights():
        return [highlights.public(settings, highlights_store, run) for run in highlights_store.runs()]

    @app.get("/api/highlights/{run_id}/plan")
    def highlight_plan(run_id: str, revision: int):
        run = highlights_store.get(run_id)
        if revision not in [r["revision"] for r in run["result"].get("history", [])]:
            raise HTTPException(404, "This edit is not ready yet.")
        return FileResponse(highlights.revision_folder(settings, run_id, revision) / "plan.json",
                            media_type="application/json", filename=f"highlight-{run_id}-{revision}.json")

    @app.get("/api/highlights/{run_id}/video")
    def highlight_video(run_id: str, revision: int, quality: Literal["draft", "final"] = "draft"):
        run = highlights_store.get(run_id)
        saved = next((r for r in run["result"].get("history", []) if r["revision"] == revision), None)
        path = highlights.revision_folder(settings, run_id, revision) / f"{quality}.mp4"
        if not saved or not saved.get(f"has_{quality}") or not path.is_file():
            raise HTTPException(404, "This video is not ready yet.")
        return FileResponse(path, media_type="video/mp4")

    @app.get("/api/highlights/{run_id}/selection")
    def preview_highlight_selection(run_id: str, revision: int):
        from . import highlight_selection
        return highlight_selection.preview(settings, highlights_store, run_id, revision)

    @app.post("/api/highlights/{run_id}/selection", status_code=202)
    def render_highlight_selection(run_id: str, revision: int = Body(ge=1),
                                   score_floor: int = Body(ge=0, le=100),
                                   plan_hash: str = Body(pattern=r"^[a-f0-9]{64}$")):
        from . import highlight_selection
        return highlight_selection.queue(settings, highlights_store, run_id, revision, score_floor, plan_hash)

    @app.post("/api/highlights/{run_id}/copy/generate")
    def generate_highlight_copy(run_id: str, revision: int = Body(ge=1),
                                note: str = Body(default="", max_length=2000),
                                expected_id: str | None = Body(default=None, max_length=100)):
        from . import highlight_copy
        return highlight_copy.generate(settings, highlights_store, run_id, revision,
                                       note=note, expected_id=expected_id)

    @app.post("/api/highlights/{run_id}/copy")
    def save_highlight_copy(run_id: str, revision: int = Body(ge=1),
                            title: str = Body(min_length=1, max_length=100),
                            caption: str = Body(min_length=1, max_length=2200),
                            expected_id: str | None = Body(default=None, max_length=100)):
        from . import highlight_copy
        return highlight_copy.save(settings, highlights_store, run_id, revision,
                                   {"title": title, "caption": caption}, expected_id=expected_id)

    @app.post("/api/highlights/{run_id}/thumbnail/frame")
    def capture_highlight_frame(run_id: str, revision: int = Body(ge=1),
                                seconds: float = Body(ge=0, allow_inf_nan=False)):
        from . import highlight_thumbnails
        return highlight_thumbnails.capture(settings, highlights_store, run_id, revision, seconds)

    @app.post("/api/highlights/{run_id}/thumbnail/generate")
    def generate_highlight_thumbnail(run_id: str, revision: int = Body(ge=1),
                                      frame_id: str | None = Body(default=None, pattern=r"^[a-f0-9]{32}$"),
                                      frame_ids: list[str] | None = Body(default=None, min_length=1, max_length=16),
                                      request_id: str = Body(pattern=r"^[a-f0-9]{32}$"),
                                      note: str = Body(default="", max_length=2000),
                                      quality: Literal["low", "medium", "high"] = Body(default="medium")):
        from . import highlight_thumbnails
        if frame_id is not None and frame_ids is not None:
            raise ValueError("Choose one frame selection for this thumbnail.")
        return highlight_thumbnails.generate(settings, highlights_store, run_id, revision,
                                             frame_ids if frame_ids is not None else frame_id, request_id, note, quality)

    @app.get("/api/highlights/{run_id}/thumbnail/{item_id}")
    def highlight_thumbnail(run_id: str, item_id: str, revision: int, download: bool = False):
        from . import highlight_thumbnails
        path = highlight_thumbnails.image_path(settings, highlights_store, run_id, revision, item_id)
        return FileResponse(path, media_type="image/jpeg",
                            filename=f"thumbnail-{run_id}-{revision}-{item_id}.jpg" if download else None)

    @app.post("/api/highlights/{run_id}/{action}", status_code=202)
    def control_highlight(run_id: str, action: str, revision: int = Body(ge=1),
                          guidance: str = Body(default="", max_length=2000), restore: int | None = Body(default=None, ge=1)):
        highlights.control(highlights_store, run_id, action, revision, guidance, restore)
        return {"id": run_id}

    @app.get("/api/layouts")
    def layouts():
        return store.layouts()

    @app.post("/api/layouts", status_code=201)
    def add_layout(layout: LayoutSave):
        screenshot = None
        if layout.screenshot is not None:
            try:
                image = base64.b64decode(layout.screenshot.data.split(",", 1)[1], validate=True)
            except (ValueError, binascii.Error):
                raise ValueError("This screenshot could not be saved. Choose it again.") from None
            if not image.startswith(b"\xff\xd8\xff") or not image.endswith(b"\xff\xd9"):
                raise ValueError("This screenshot could not be saved. Choose it again.")
            screenshot = (layout.screenshot.name, image, layout.screenshot.width, layout.screenshot.height)
        return {"id": store.add_layout(layout.model_dump(exclude={"screenshot"}), screenshot)}

    @app.get("/api/layouts/{layout_id}/screenshot")
    def layout_screenshot(layout_id: str):
        return Response(store.layout_frame(layout_id), media_type="image/jpeg")

    @app.delete("/api/layouts/{layout_id}")
    def delete_layout(layout_id: str):
        store.delete_layout(layout_id)
        return {"deleted": layout_id}

    @app.get("/api/runs")
    def runs():
        return store.runs()

    @app.post("/api/runs", status_code=202)
    def start_run(body: Annotated[RunRequest, workspace_choice], idempotency_key: str = Header(min_length=8, max_length=100)):
        manifests = preflight(settings, body)
        layout = store.layout(body.layout_id)
        config = {
            **body.model_dump(),
            "layout": layout,
            "model_manifests": manifests,
            "pipeline_version": 1,
            "channel_id": settings.youtube_channel_id,
            "asr_batch_size": settings.asr_batch_size,
            "twitch_channel": settings.twitch_channel,
            "asr_flash_attention": settings.asr_flash_attention,
            **({"codex": codex_settings(body.codex_model)} if body.provider == "codex" else {}),
        }
        return {"id": store.admit(config, idempotency_key)}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        usage = store.usage(run_id)
        run = store.get(run_id)
        return {
            **run,
            "can_recheck": run["state"] == "completed"
            and run["result"].get("recovery_version") != discover.VERSION
            and (settings.work / "runs" / run_id / "selection.checkpoint.json").is_file(),
            "usage": {k: v for k, v in usage.items() if k != "requests"},
            "clips": sorted(
                [public_clip(c) for c in store.clips(run_id)],
                key=lambda c: (c["review_selected"] is False, c["review_rank"] or float("inf")),
            ),
        }

    @app.get("/api/runs/{run_id}/usage")
    def get_usage(run_id: str):
        report = store.usage(run_id)
        return JSONResponse(
            report, headers={"Content-Disposition": f'attachment; filename="usage-{report["run_id"]}.json"'}
        )

    @app.post("/api/runs/{run_id}/{action}")
    def control(run_id: str, action: str):
        if action not in {"pause", "resume", "cancel", "recheck"}:
            raise HTTPException(404, "Action not found.")
        if action == "recheck":
            if not (settings.work / "runs" / run_id / "selection.checkpoint.json").is_file():
                raise ValueError("This run has no saved selection to recheck.")
            if store.get(run_id)["result"].get("recovery_version") == discover.VERSION:
                raise ValueError("Saved exclusions have already been rechecked with these selection rules.")
        store.control(run_id, action)
        return {"ok": True}

    @app.get("/api/clips")
    def clip_gallery():
        clips = []
        for clip in store.clips():
            if clip["body"].get("status") not in {"ready", "held"}:
                continue
            item = public_clip(clip)
            if item["has_preview"]:
                clips.append({k: v for k, v in item.items() if k not in {"words", "layout", "selection"}})
        return clips

    @app.get("/api/delivery")
    def get_delivery():
        with store.connect() as db:
            pending = db.execute("SELECT COUNT(*) FROM pending_removals").fetchone()[0]
        return {"recordings": delivery.recordings(store), "plan": delivery.posting_plan(store),
                "pending_removals": pending}

    @app.post("/api/delivery/retry-removals")
    def retry_removals():
        return {"remaining": reprocess.drain(settings, store)}

    @app.get("/api/runs/{run_id}/deletion")
    def preview_deletion(run_id: str):
        with store.connect() as db:
            db.execute("BEGIN")
            return reprocess.preview(db, run_id)

    @app.delete("/api/runs/{run_id}")
    def delete_shorts_run(run_id: str, token: str = Body(min_length=64, max_length=64), keep: int = Body(ge=0)):
        return publishing_action(reprocess.delete_run, settings, store, run_id, token, keep)

    @app.get("/api/publishing/storage")
    def publishing_storage():
        return r2.status(settings)

    def publishing_action(function, *args):
        from .processes import LockBusyError, lock

        try:
            with lock(settings.work / "buffer-publishing.lock"):
                return function(*args)
        except LockBusyError:
            raise ValueError("Another publishing action is in progress. Wait for it to finish.") from None

    @app.get("/api/publishing/buffer")
    def get_buffer():
        return {**buffer.status(settings, store), "analysis_available": True, "fill_job": publishing_fill.status()}

    @app.post("/api/publishing/copy/{clip_id}")
    def save_publishing_copy(clip_id: str, revision: int = Body(ge=1),
                             title: str = Body(min_length=1, max_length=100),
                             caption: str = Body(min_length=1, max_length=2200),
                             note: str = Body(default="", max_length=2000),
                             expected_id: str | None = Body(default=None, max_length=100)):
        from . import publishing_copy

        def save():
            clip = store.clip(clip_id)
            if clip["revision"] != revision:
                raise ValueError("This clip changed. Refresh before saving its posting copy.")
            return publishing_copy.save(store, clip, {"title": title, "caption": caption},
                                        note=note, expected_id=expected_id)

        return publishing_action(save)

    @app.post("/api/publishing/copy/{clip_id}/generate")
    def generate_publishing_copy(clip_id: str, revision: int = Body(ge=1),
                                 note: str = Body(default="", max_length=2000),
                                 expected_id: str | None = Body(default=None, max_length=100),
                                 analysis: ClipAnalysisOptions | None = Body(default=None)):
        from . import publishing_copy

        def generate():
            clip = store.clip(clip_id)
            if clip["revision"] != revision:
                raise ValueError("This clip changed. Refresh before generating its posting copy.")
            return publishing_copy.generate(settings, store, clip, note=note,
                                            regenerate=True, expected_id=expected_id,
                                            analysis=analysis_options(None, analysis or ClipAnalysisOptions(provider="openai", budget_usd=5)))

        return publishing_action(generate)

    @app.post("/api/publishing/buffer/connect")
    async def connect_buffer(request: Request):
        from starlette.concurrency import run_in_threadpool

        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            raise ValueError("Paste your personal Buffer API key.") from None
        if not isinstance(body, dict):
            raise ValueError("Paste your personal Buffer API key.")
        return await run_in_threadpool(publishing_action, buffer.connect, settings, body.get("api_key"))

    @app.post("/api/publishing/buffer/channels")
    def configure_buffer(organization_id: str = Body(max_length=100), mapping: dict[str, str] = Body()):
        return publishing_action(buffer.configure, settings, organization_id, mapping)

    @app.post("/api/publishing/buffer/refresh")
    def refresh_buffer():
        return publishing_action(buffer.refresh, settings, store)

    @app.post("/api/publishing/buffer/fill")
    def fill_buffer(analysis: ClipAnalysisOptions | None = Body(default=None, embed=True)):
        from .publishing_queue import fill

        selected = analysis_options(None, analysis or ClipAnalysisOptions(provider="openai", budget_usd=5))
        return publishing_action(lambda: publishing_fill.run(lambda **options: fill(settings, store, **options), selected))

    @app.get("/api/publishing/buffer/fill/status")
    def fill_buffer_status():
        return publishing_fill.status()

    @app.post("/api/publishing/buffer/fill/stop")
    def stop_buffer_fill(job_id: str = Body(embed=True, max_length=100)):
        return publishing_fill.stop(job_id)

    @app.post("/api/publishing/buffer/preview")
    def preview_buffer(request: buffer.PreviewRequest):
        return publishing_action(buffer.preview, settings, store,
                                 [i.model_dump(exclude_none=True) for i in request.items], request.mode,
                                 request.timezone, request.local_time)

    @app.post("/api/publishing/buffer/send/{preview_id}/{clip_id}")
    def send_buffer(preview_id: str, clip_id: str):
        return publishing_action(buffer.send, settings, store, preview_id, clip_id)

    @app.post("/api/publishing/buffer/resolve/{clip_id}/{platform}")
    def resolve_buffer(clip_id: str, platform: str, post_id: str = Body(default="", max_length=200),
                       absent_confirmed: bool = Body(default=False)):
        return publishing_action(buffer.resolve, settings, store, clip_id, platform, post_id, absent_confirmed)

    @app.post("/api/publishing/buffer/confirm-published/{clip_id}/{platform}")
    def confirm_buffer_published(clip_id: str, platform: str, url: str = Body(max_length=2000),
                                post_id: str = Body(default="", max_length=200)):
        return publishing_action(buffer.confirm_published, store, clip_id, platform, url, post_id)

    @app.delete("/api/publishing/buffer/requests/{clip_id}")
    def discard_buffer_request(clip_id: str):
        publishing_action(buffer.discard_unsubmitted, store, clip_id)
        return {"discarded": True}

    @app.post("/api/publishing/buffer/media-cleanup")
    def cleanup_buffer_media():
        from .processes import lock

        def remove():
            with lock(settings.work / "r2-upload.lock"):
                return buffer.remove_all_published_media(settings, store)

        return publishing_action(remove)

    @app.delete("/api/publishing/buffer/media/{clip_id}")
    def remove_buffer_media(clip_id: str):
        from .processes import lock

        def remove():
            with lock(settings.work / "r2-upload.lock"):
                return buffer.remove_published_media(settings, store, clip_id)

        return publishing_action(remove)

    @app.post("/api/publishing/storage/connect")
    async def connect_publishing_storage(request: Request):
        # Parse secrets here so validation responses cannot echo submitted credentials.
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            raise ValueError("Enter the Cloudflare S3 credentials.") from None
        if not isinstance(body, dict):
            raise ValueError("Enter the Cloudflare S3 credentials.")
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(r2.connect, settings, body.get("access_key"), body.get("secret_key"))

    @app.post("/api/publishing/storage/clips/{clip_id}")
    def upload_publishing_clip(clip_id: str, revision: int = Body(embed=True, ge=1)):
        from .processes import LockBusyError

        try:
            return r2.upload(settings, store, clip_id, revision)
        except LockBusyError:
            raise ValueError("Another video is uploading. Wait for it to finish first.") from None

    @app.get("/api/delivery/cleanup/{run_id}")
    def preview_cleanup(run_id: str):
        with store.connect() as db:
            plan = delivery.cleanup_plan(settings, store, db, run_id)
        return {k: v for k, v in plan.items() if k != "clips"}

    @app.post("/api/delivery/cleanup/{run_id}")
    def clean_media(run_id: str, fingerprint: str = Body(embed=True, min_length=64, max_length=64)):
        return delivery.cleanup(settings, store, run_id, fingerprint)

    @app.post("/api/delivery/schedule")
    def schedule_posts(run_ids: list[str] = Body(max_length=1000), start_date: str = Body(max_length=10),
                       local_time: str = Body(max_length=5), timezone: str = Body(max_length=100)):
        return delivery.schedule(store, run_ids, start_date, local_time, timezone)

    @app.post("/api/delivery/posts/{post_id}/{platform}")
    def record_post(post_id: str, platform: str, url: str = Body(embed=True, max_length=2000)):
        delivery.record_post(store, post_id, platform, url)
        return {"ok": True}

    @app.delete("/api/delivery/posts/{post_id}")
    def unschedule_post(post_id: str):
        delivery.unschedule(store, post_id)
        return {"ok": True}

    @app.post("/api/clips/{clip_id}/review")
    def review_clip(
        clip_id: str,
        expected_revision: int = Body(ge=1),
        status: Literal["unreviewed", "approved", "not_approved", "ready_to_post"] = Body(),
        note: str | None = Body(default=None, max_length=2000),
    ):
        store.review_clip(clip_id, expected_revision, status, note)
        return public_clip(store.clip(clip_id))

    @app.get("/api/clips/{clip_id}")
    def get_clip(clip_id: str):
        clip = store.clip(clip_id)
        run = store.get(clip["run_id"])
        config = run["config"]
        return {**public_clip(clip), "context_recovery_available": True,
                "tighten_job": {key: run[key] for key in ("state", "message")}
                if run["result"].get("tighten_requested") == clip_id else None,
                "context_job": {key: run[key] for key in ("state", "intent", "message")}
                if (clip["body"].get("context_request") or {}).get("status") == "pending" else None,
                "analysis_defaults": {
            "provider": config.get("provider", "local"),
            **{k: config[k] for k in ("openai_model", "codex_model") if config.get(k)},
            "budget_usd": config.get("budget_usd", 0),
            "local_model": config.get("local_model", "gemma4-31b"),
        }}

    def analysis_options(clip_id, options):
        pref = preference(settings)
        if options is None and pref["choice"] == "default":
            return None
        config = store.get(store.clip(clip_id)["run_id"])["config"] if clip_id is not None else {}
        options = ClipAnalysisOptions.model_validate(with_override(
            options.model_dump() if options else {"budget_usd": config.get("budget_usd")}, pref
        ))
        provider = options.provider
        check_provider(provider)
        selected = {"provider": provider}
        if options.reasoning_effort:
            selected["reasoning_effort"] = options.reasoning_effort
        if provider == "local":
            selected["local_model"] = options.local_model or config.get("local_model", "gemma4-31b")
            model_path(settings, selected["local_model"])
            selected["context_size"] = config.get("context_size", 16384)
        elif provider == "codex":
            selected["codex"] = codex_settings(options.codex_model)
        else:
            if provider == "openai" and options.openai_model:
                selected["openai_model"] = options.openai_model
            limit = options.budget_usd if options.budget_usd is not None else config.get("budget_usd", 0)
            if limit <= 0:
                raise ValueError("Set an API run spending limit above zero for this action.")
            selected["budget_usd"] = limit
        return selected

    def queue_render(clip_id, expected_revision, layout_id=None, trim_silence=None, video_encoder=None):
        clip = store.clip(clip_id)
        if clip["body"]["status"] not in {"held", "ready"}:
            raise ValueError("Wait for this clip to finish before rendering it again.")
        body = {**clip["body"], "status": "pending", "flags": [], "folder": None}
        if public_clip(clip)["has_preview"]:
            body["previous_revision"] = clip["revision"]
        if layout_id is not None:
            body["layout"] = store.layout(layout_id)
        if trim_silence is not None:
            body["trim_silence"] = trim_silence
        if video_encoder is not None:
            body["video_encoder"] = video_encoder
        revision = store.queue_edit(clip_id, expected_revision, body)
        return {"revision": revision, "run_id": clip["run_id"]}

    @app.post("/api/clips/{clip_id}/retry", status_code=202)
    def retry_clip(clip_id: str, expected_revision: int = Body(embed=True, ge=1)):
        return queue_render(clip_id, expected_revision)

    @app.post("/api/clips/{clip_id}/context", status_code=202)
    def request_context(clip_id: str, request: ContextRequest):
        clip = store.clip(clip_id)
        if clip["body"].get("speech_cuts"):
            raise ValueError("Undo the speech cuts before requesting a longer excerpt, so their original word timing is preserved.")
        if not (settings.work / "runs" / clip["run_id"] / "asr" / "transcript.json").is_file():
            raise ValueError("The saved recording transcript is missing; restore it before requesting context.")
        return store.queue_context(clip_id, {**request.model_dump(exclude_none=True),
                                           "analysis": analysis_options(clip_id, request.analysis)})

    @app.post("/api/clips/{clip_id}/context-recovery")
    def recover_context(clip_id: str, expected_revision: int = Body(ge=1),
                        request_id: str = Body(min_length=1, max_length=100),
                        action: Literal["stop", "retry", "discard"] = Body(),
                        analysis: ClipAnalysisOptions | None = Body(default=None)):
        options = analysis_options(clip_id, analysis) if action == "retry" else None
        store.recover_context(clip_id, expected_revision, request_id, action, options)
        return get_clip(clip_id)

    @app.post("/api/clips/{clip_id}/rerender", status_code=202)
    def rerender_clip(
        clip_id: str,
        expected_revision: int = Body(ge=1),
        layout_id: str | None = Body(default=None, min_length=1, max_length=100),
        trim_silence: bool | None = Body(default=None),
        video_encoder: Literal["libx264", "h264_nvenc"] | None = Body(default=None),
    ):
        return queue_render(clip_id, expected_revision, layout_id, trim_silence, video_encoder)

    @app.post("/api/clips/{clip_id}/tighten", status_code=202)
    def request_tighter_edit(clip_id: str, expected_revision: int = Body(ge=1),
                             note: str = Body(default="", max_length=2000),
                             analysis: ClipAnalysisOptions | None = Body(default=None)):
        return store.queue_clip_analysis(clip_id, {"expected_revision": expected_revision, "note": note,
                                                  "analysis": analysis_options(clip_id, analysis)},
                                         "tighten_check", "tighten_requested", "tighten")

    @app.post("/api/clips/{clip_id}/instructed-edit", status_code=202)
    def request_instructed_edit(clip_id: str, expected_revision: int = Body(ge=1),
                                note: str = Body(min_length=1, max_length=2000),
                                analysis: ClipAnalysisOptions | None = Body(default=None)):
        if not note.strip():
            raise ValueError("Describe how you want this clip edited.")
        return store.queue_clip_analysis(
            clip_id, {"expected_revision": expected_revision, "note": note, "mode": "instructed",
                      "analysis": analysis_options(clip_id, analysis)},
            "tighten_check", "tighten_requested", "tighten",
        )

    @app.post("/api/clips/{clip_id}/tighten-recovery")
    def recover_tighten(clip_id: str, expected_revision: int = Body(ge=1),
                        request_id: str = Body(min_length=1, max_length=100),
                        action: Literal["retry", "discard"] = Body(),
                        note: str | None = Body(default=None, max_length=2000)):
        store.recover_tighten(clip_id, expected_revision, request_id, action, note)
        return get_clip(clip_id)

    @app.post("/api/clips/{clip_id}/speech-cuts", status_code=202)
    def apply_speech_cuts(clip_id: str, expected_revision: int = Body(ge=1),
                          check_id: str = Body(min_length=1, max_length=100),
                          indices: list[int] = Body(max_length=6)):
        clip = store.clip(clip_id)
        if (clip["body"].get("tighten_check") or {}).get("id") != check_id:
            raise ValueError("This edit proposal changed. Reload it before applying cuts.")
        body = tighten.apply(clip["body"], indices)
        body.update(status="pending", folder=None, flags=[], previous_revision=clip["revision"])
        revision = store.queue_edit(clip_id, expected_revision, body)
        return {"revision": revision, "run_id": clip["run_id"]}

    @app.post("/api/clips/{clip_id}/speech-cuts-undo", status_code=202)
    def undo_speech_cuts(clip_id: str, expected_revision: int = Body(embed=True, ge=1)):
        clip = store.clip(clip_id)
        body = tighten.undo(clip["body"])
        body.update(status="pending", folder=None, flags=[], previous_revision=clip["revision"])
        revision = store.queue_edit(clip_id, expected_revision, body)
        return {"revision": revision, "run_id": clip["run_id"]}

    @app.post("/api/clips/{clip_id}/caption-check", status_code=202)
    def check_captions(clip_id: str, expected_revision: int = Body(ge=1),
                       note: str = Body(default="", max_length=2000),
                       analysis: ClipAnalysisOptions | None = Body(default=None)):
        clip = store.clip(clip_id)
        if not (settings.work / "runs" / clip["run_id"] / "asr" / "transcript.json").is_file():
            raise ValueError("Restore the saved transcript before checking captions.")
        return store.queue_clip_analysis(clip_id, {"expected_revision": expected_revision, "note": note,
                                                  "analysis": analysis_options(clip_id, analysis)},
                                         "caption_check", "caption_check_requested", "caption-check")

    @app.post("/api/clips/{clip_id}/caption-corrections", status_code=202)
    def apply_captions(clip_id: str, expected_revision: int = Body(ge=1),
                       check_id: str = Body(min_length=1, max_length=100),
                       word_ids: list[str] = Body(max_length=12)):
        clip = store.clip(clip_id)
        body = clip["body"]
        checked = body.get("caption_check") or {}
        if (checked.get("status") != "complete" or checked.get("id") != check_id
                or checked.get("fingerprint") != caption_correction.fingerprint(body)):
            raise ValueError("These suggestions no longer match the captions. Check them again.")
        selected = [c for c in checked["changes"] if c["word_id"] in word_ids]
        if not word_ids or len(set(word_ids)) != len(word_ids) or len(selected) != len(word_ids):
            raise ValueError("Select one or more saved caption suggestions.")
        revised = caption_correction.apply(body, selected)
        revised.update(status="pending", folder=None, flags=[], previous_revision=clip["revision"])
        revision = store.queue_edit(clip_id, expected_revision, revised)
        return {"revision": revision, "run_id": clip["run_id"]}

    @app.post("/api/clips/{clip_id}/caption-undo", status_code=202)
    def undo_captions(clip_id: str, expected_revision: int = Body(embed=True, ge=1)):
        clip = store.clip(clip_id)
        body = caption_correction.undo(clip["body"])
        body.update(status="pending", folder=None, flags=[], previous_revision=clip["revision"])
        revision = store.queue_edit(clip_id, expected_revision, body)
        return {"revision": revision, "run_id": clip["run_id"]}

    def trim_inputs(clip):
        body = clip["body"]
        if body["status"] != "ready" or not public_clip(clip)["has_preview"]:
            raise ValueError("Wait for a finished clip before trimming it.")
        section = Path(body.get("section") or "__missing__").resolve()
        if not section.is_relative_to(settings.work.resolve()) or not section.is_file():
            raise ValueError("The original source preview is unavailable. Re-render the clip before trimming.")
        transcript_path = settings.work / "runs" / clip["run_id"] / "asr" / "transcript.json"
        if not transcript_path.is_file():
            raise ValueError("Restore the saved recording transcript before trimming.")
        return clip_trim.context(body, json.loads(transcript_path.read_text("utf-8")))

    @app.get("/api/clips/{clip_id}/trim")
    def trim_context(clip_id: str):
        clip = store.clip(clip_id)
        return {"clip": public_clip(clip), **trim_inputs(clip)}

    @app.post("/api/clips/{clip_id}/trim", status_code=202)
    def trim_clip(clip_id: str, expected_revision: int = Body(ge=1),
                  start_us: int = Body(ge=0), end_us: int = Body(gt=0), snap_to_words: bool = Body(True)):
        clip = store.clip(clip_id)
        if clip["revision"] != expected_revision:
            raise ValueError("This clip changed. Reopen Trim clip before saving.")
        body = clip_trim.apply(clip["body"], trim_inputs(clip), start_us, end_us, snap_to_words=snap_to_words)
        body["previous_revision"] = clip["revision"]
        revision = store.queue_edit(clip_id, expected_revision, body)
        return {"revision": revision, "run_id": clip["run_id"]}

    @app.post("/api/clips/{clip_id}/edit", status_code=202)
    def edit(clip_id: str, edit: EditRequest):
        clip = store.clip(clip_id)
        original = clip["body"]
        if original.get("speech_cuts") and (edit.start_us != original["start_us"] or edit.end_us != original["end_us"]):
            raise ValueError("Undo speech cuts before changing the excerpt boundaries. Caption and layout edits can keep the cuts.")
        transcript_path = settings.work / "runs" / clip["run_id"] / "asr" / "transcript.json"
        transcript = json.loads(transcript_path.read_text("utf-8"))
        if (
            not MIN_CLIP_US <= edit.end_us - edit.start_us <= clip_duration_limit(original)
            or edit.end_us > transcript["duration_us"]
        ):
            raise ValueError("Choose an interval of at least 3 seconds within this VOD and this clip's duration limit.")
        captions = original.get("caption_transcript", transcript)
        if original.get("caption_transcript") and not (
            captions["start_us"] <= edit.start_us and edit.end_us <= captions["end_us"]
        ):
            raise ValueError(
                f"Keep this edit within its transcribed section "
                f"({captions['start_us'] / 1e6:.2f}–{captions['end_us'] / 1e6:.2f} seconds)."
            )
        canonical = [Word.model_validate(w) for w in captions["words"]]
        if any(
            (edit.start_us != original["start_us"] and w.start_us < edit.start_us < w.end_us)
            or (edit.end_us != original["end_us"] and w.start_us < edit.end_us < w.end_us)
            for w in canonical
        ):
            raise ValueError("Move the boundary into a pause so no spoken word is cut.")
        selected = clip_trim.words_in_range(canonical, edit.start_us, edit.end_us)
        submitted = {w.id: w for w in edit.words}
        known = {w.id: w for w in canonical}
        if len(submitted) != len(edit.words) or not submitted.keys() <= known.keys():
            raise ValueError("Caption edits must reference original word IDs.")
        for key, word in submitted.items():
            old = known[key]
            if not clip_trim.matches_source_timing(old, word.start_us, word.end_us, original) or not word.text.strip():
                raise ValueError("Edit caption text without changing its source timing or omitting words.")
        words = [{**w.model_dump(), "text": submitted.get(w.id, w).text} for w in selected]
        if not words:
            raise ValueError("The chosen interval contains no caption words.")
        if (
            edit.start_us != original["start_us"]
            or edit.end_us != original["end_us"]
            or words != original["words"]
        ) and not edit.reviewed:
            raise ValueError("Confirm the edited excerpt preserves the original meaning before rerendering.")
        original_text = {w["id"]: w["text"].strip() for w in original["words"]}
        body = {
            **original,
            "start_us": edit.start_us,
            "end_us": edit.end_us,
            "title": edit.title,
            "words": words,
            "caption_locked_word_ids": sorted(set(original.get("caption_locked_word_ids", [])) | {
                w["id"] for w in words
                if w["text"].strip() != original_text.get(w["id"], known[w["id"]].text.strip())
            }),
            "caption_check": None,
            "tighten_check": None,
            "caption_correction_pass": original.get("caption_correction_pass") or "manual-edit",
            "layout": store.layout(edit.layout_id) if edit.layout_id else original["layout"],
            "reviewed": edit.reviewed,
            "status": "pending",
            "flags": [],
            "folder": None,
            "trim_silence": edit.trim_silence if edit.trim_silence is not None else original.get("trim_silence", False),
            "video_encoder": edit.video_encoder or original.get("video_encoder", "libx264"),
            "previous_revision": clip["revision"] if public_clip(clip)["has_preview"] else original.get("previous_revision"),
        }
        revision = store.queue_edit(clip_id, edit.expected_revision, body)
        return {"revision": revision, "run_id": clip["run_id"]}

    @app.get("/api/artifacts/{clip_id}/{kind}")
    def artifact(clip_id: str, kind: str, revision: int | None = None):
        clip = store.clip(clip_id)
        body = clip["body"]
        if revision is not None and revision != clip["revision"]:
            if not 1 <= revision < clip["revision"]:
                raise HTTPException(404, "This preview is not available.")
            folder = settings.ready / clip_id / str(revision)
            if not (folder / "metadata.json").is_file():
                folder = settings.ready / ".staging" / clip_id / str(revision)
            metadata = folder / "metadata.json"
            if not metadata.is_file():
                raise HTTPException(404, "This preview is not available.")
            body = {**json.loads(metadata.read_text("utf-8")), "folder": str(folder)}
        names = {"video": "short.mp4", "captions": "captions.srt", "contact": "contact.jpg"}
        if kind == "source":
            path = Path(body.get("section") or "__missing__").resolve()
        elif kind in names and body.get("folder"):
            path = (Path(body["folder"]) / names[kind]).resolve()
        else:
            raise HTTPException(404, "This preview is not available.")
        if not path.is_relative_to(settings.work.resolve()) or not path.is_file():
            raise HTTPException(404, "This preview is not available.")
        return FileResponse(path)

    @app.post("/api/output/open")
    def open_output():
        if os.name != "nt":
            return {"path": str(settings.ready)}
        os.startfile(settings.ready)
        return {"ok": True}

    app.mount("/static", StaticFiles(directory=static), name="static")
    return app
