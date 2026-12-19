from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from contextlib import ExitStack
from pathlib import Path

from .config import load_settings


def serve_web(settings):
    import uvicorn

    from .web import create_app

    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host="127.0.0.1",
            port=settings.port,
            log_level="info",
            access_log=False,
            timeout_graceful_shutdown=5,
        )
    )
    # Python's Windows proactor can fail before detaching a reset connection,
    # leaving server.wait_closed() stuck. The UI needs only socket-based I/O;
    # media subprocesses run separately in the owned worker.
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    try:
        with asyncio.Runner(loop_factory=loop_factory) as runner:
            runner.run(server.serve())
    except KeyboardInterrupt:
        pass
    if not server.started:
        raise SystemExit(3)


def main():
    parser = argparse.ArgumentParser(description="Vaarattu's local single-video shorts pipeline")
    parser.add_argument("--project", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="Start local UI and a separate durable worker")
    sub.add_parser("web", help="Start only the local UI")
    worker = sub.add_parser("worker", help="Start only the worker")
    worker.add_argument("--once", action="store_true")
    sub.add_parser("status", help="Show local setup and saved runs without processing")
    models = sub.add_parser("models", help="Explicitly prepare a model inside this project's .cache/models")
    models.add_argument("model", choices=["turbo", "large-v3", "gemma4-31b", "gemma4-26b-a4b"])
    sub.add_parser("backup", help="Back up state and durable project artifacts")
    review_all = sub.add_parser("review-all", help="Queue fresh ranking and render all saved suggestions for review")
    review_all.add_argument("run_ids", nargs="+")
    compare = sub.add_parser(
        "compare-reasoning", help="Compare low/medium on saved speech; makes model requests, no videos"
    )
    compare.add_argument("run_id")
    compare.add_argument(
        "--section",
        type=int,
        action="append",
        required=True,
        help="Zero-based six-minute section; repeat for more sections",
    )
    compare.add_argument("--stage", choices=["discovery", "verification"], default="discovery")
    compare.add_argument(
        "--budget", type=float, help="Combined API dollar limit for both efforts; defaults to saved limit"
    )
    sub.add_parser("evaluate-shorts", help="Summarize saved reviews and dialogue flags offline")
    benchmark = sub.add_parser(
        "benchmark-render", help="Render isolated CPU/NVIDIA comparison copies of a saved clip"
    )
    benchmark.add_argument("clip_id")
    args = parser.parse_args()
    settings = load_settings(args.project)
    os.environ.update(settings.environment())
    os.environ["VAARATTU_PROJECT"] = str(settings.root)
    # Tool paths in config.toml are interpreted relative to the project, never a job directory.
    from dataclasses import replace

    settings = replace(
        settings,
        **{
            name: str((settings.root / getattr(settings, name)).resolve())
            for name in ("ffmpeg", "ffprobe", "llama_server")
            if "/" in getattr(settings, name) or "\\" in getattr(settings, name)
        },
    )
    if args.command == "models":
        from .models import prepare

        print(prepare(settings, args.model))
        return
    if args.command == "evaluate-shorts":
        from .evaluation import review_history

        print(json.dumps(review_history(settings), indent=2))
        return
    settings.initialize()
    if args.command == "review-all":
        from .storage import Store

        store = Store(settings.work / "state.sqlite3")
        for run_id in args.run_ids:
            run = store.get(run_id)
            if run["state"] != "completed" or not (settings.work / "runs" / run_id / "selection.checkpoint.json").is_file():
                raise ValueError("Choose completed runs with saved selection before requesting all suggestions.")
        for run_id in args.run_ids:
            store.control(run_id, "review-all")
            print(f"Queued ranking and all suggestions for {run_id}")
        return
    if args.command in {"compare-reasoning", "benchmark-render"}:
        from .evaluation import benchmark_render, compare_reasoning

        print(
            compare_reasoning(settings, args.run_id, args.section, args.stage, args.budget)
            if args.command == "compare-reasoning"
            else benchmark_render(settings, args.clip_id)
        )
        return
    if args.command == "status":
        from .models import CATALOG, model_path
        from .storage import Store

        status = {}
        for key in CATALOG:
            try:
                status[key] = str(model_path(settings, key))
            except ValueError:
                status[key] = "not prepared"
        print(
            json.dumps(
                {
                    "models": status,
                    "cache": str(settings.cache),
                    "runs": Store(settings.work / "state.sqlite3").runs(),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    if args.command == "backup":
        from .maintenance import backup

        print(backup(settings))
        return
    if args.command == "worker":
        from .worker import work

        work(settings, args.once)
        return
    if args.command == "web":
        serve_web(settings)
        return
    from .processes import LockBusyError, OwnedProcess, lock

    with ExitStack() as stack:
        try:
            stack.enter_context(lock(settings.work / "launcher.lock"))
        except LockBusyError:
            print(
                f"Vaarattu Shorts is already running for this project. Open http://127.0.0.1:{settings.port}"
            )
            return
        with OwnedProcess(
            [sys.executable, "-m", "vaarattu_shorts", "--project", settings.root, "worker"],
            cwd=settings.root,
            env=settings.environment(),
            log=settings.work / "logs" / "worker.log",
        ):
            serve_web(settings)


if __name__ == "__main__":
    main()
