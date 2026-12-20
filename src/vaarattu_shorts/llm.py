from __future__ import annotations

import json
import base64
import hashlib
import os
import re
import secrets
import socket
import time
import queue
import threading
import math
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from typing import get_args

import httpx

from .contracts import ResponsesModel
from .models import model_path
from .processes import OwnedProcess, ToolError, waiting_lock
from .storage import atomic_json

PROVIDERS = {
    "local": {"model": "selected GGUF", "key": None},
    "gemini": {"model": "gemini-3.8-flash", "key": "GEMINI_API_KEY"},
    "openai": {"model": "gpt-6-luna", "key": "OPENAI_API_KEY"},
    "codex": {"model": "gpt-6-luna", "key": None},
    "zai": {"model": "glm-5.3-flash", "key": "ZAI_API_KEY"},
    "deepseek": {"model": "deepseek-v4-flash", "key": "DEEPSEEK_API_KEY"},
    "meta": {
        "model": "Muse Spark 1.3",
        "key": "META_API_KEY",
        "unavailable": "Meta's API contract is not yet verified; select another provider.",
    },
}
MAX_OUTPUT = 4096
ASTRA = "gpt-6.3-astra"
SERVICE_RETRY_DELAYS = (30, 60, 120, 240)
RETRYABLE_HTTP_STATUS = {408, 429, 500, 502, 503, 504, 520}


class ModelOutputError(ValueError):
    """A completed model response cannot be used; other work may continue."""


class ModelAnchorError(ValueError):
    """A fixed, safe explanation of an invalid source reference."""


class ModelRankingError(ValueError):
    """Validation feedback containing only application-supplied candidate IDs."""


def codex_settings(model=None):
    base_url = os.environ.get("CODEX_BASE_URL", "http://127.0.0.1:18080/v1").strip().rstrip("/")
    model = (model if model is not None else PROVIDERS["codex"]["model"]).strip()
    try:
        url = urlsplit(base_url)
        valid = (
            url.scheme in {"http", "https"}
            and url.hostname in {"127.0.0.1", "localhost", "::1"}
            and url.path == "/v1"
            and url.username is None
            and url.password is None
            and not url.query
            and not url.fragment
            and (url.port is None or 1 <= url.port <= 65535)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(
            "Set CODEX_BASE_URL to the local bridge's base URL, such as http://127.0.0.1:18080/v1."
        )
    if model not in get_args(ResponsesModel):
        raise ValueError("Select gpt-6-luna or gpt-6.1-terra for the Codex bridge.")
    return {"base_url": base_url, "model": model}


def rates(provider, now=None, *, model=None):
    now = now or datetime.now(timezone.utc)
    if provider == "gemini":
        return (0.75, 3.75) if now.year == 2026 else (1.50, 7.50)
    if provider == "openai":
        if model == ASTRA:
            return 8.00, 40.00
        return (1.00, 5.00) if model == "gpt-6.1-terra" else (0.10, 0.50)
    if provider == "zai":
        return (0.075, 0.25) if now < datetime(2026, 9, 9, 16, tzinfo=timezone.utc) else (0.15, 0.50)
    if provider == "deepseek":
        # Use peak rates for both reservations and conservative cost estimates.
        return 0.44, 1.32
    return 0, 0


def token_usage(provider, result):
    def count(value):
        return value if type(value) is int and value >= 0 else None

    usage = result.get("usageMetadata" if provider == "gemini" else "usage") or {}
    if provider == "gemini":
        input_tokens = count(usage.get("promptTokenCount"))
        output_tokens = count(usage.get("candidatesTokenCount"))
        reasoning = count(usage.get("thoughtsTokenCount"))
        total = count(usage.get("totalTokenCount"))
        if total is not None and input_tokens is not None:
            output_tokens = count(total - input_tokens)
        elif output_tokens is not None:
            output_tokens += reasoning or 0
        cached = count(usage.get("cachedContentTokenCount"))
    else:
        responses = provider in {"openai", "codex"}
        input_tokens = count(usage.get("input_tokens" if responses else "prompt_tokens"))
        output_tokens = count(usage.get("output_tokens" if responses else "completion_tokens"))
        cached = count(
            (usage.get("input_tokens_details" if responses else "prompt_tokens_details") or {}).get(
                "cached_tokens"
            )
        )
        if cached is None and provider == "deepseek":
            cached = count(usage.get("prompt_cache_hit_tokens"))
        reasoning = count(
            (usage.get("output_tokens_details" if responses else "completion_tokens_details") or {}).get(
                "reasoning_tokens"
            )
        )
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_input_tokens": cached,
        "reasoning_tokens": reasoning,
    }


def check_provider(provider):
    spec = PROVIDERS[provider]
    if spec.get("unavailable"):
        raise ValueError(spec["unavailable"])
    if spec["key"] and not os.environ.get(spec["key"]):
        raise ValueError(f"Configure {spec['key']} in the backend environment first.")
    if provider == "codex":
        codex_settings()


def full_offload(log: str) -> bool:
    reports = re.findall(r"offloaded\s+(\d+)/(\d+)\s+layers to GPU", log)
    return bool(reports) and all(int(a) == int(b) and int(b) > 0 for a, b in reports)


@contextmanager
def local_server(settings, config, folder, check):
    model = model_path(settings, config["local_model"], verify=True)
    with waiting_lock(settings.work / "gpu.lock", "Local\\VaarattuShortsGpu", check):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        token = secrets.token_urlsafe(32)
        url = f"http://127.0.0.1:{port}"
        args = [
            settings.llama_server,
            "--model",
            model,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--ctx-size",
            str(config["context_size"]),
            "--parallel",
            "1",
            "--n-gpu-layers",
            "all",
            "--fit",
            "off",
            "--flash-attn",
            "on",
            "--cache-type-k",
            "q8_0",
            "--cache-type-v",
            "q8_0",
            "--no-mmproj",
            "--offline",
            "--verbosity",
            "4",
            "--api-key",
            token,
        ]
        with OwnedProcess(args, cwd=folder, env=settings.environment(), log=folder / "llama.log") as process:
            with httpx.Client(
                base_url=url,
                headers={"Authorization": f"Bearer {token}"},
                timeout=httpx.Timeout(900, connect=5),
                trust_env=False,
            ) as client:
                deadline = time.monotonic() + 600
                while True:
                    check()
                    if process.proc.poll() is not None or time.monotonic() > deadline:
                        raise ToolError("The selected LLM did not become ready. Check its local runtime log.")
                    try:
                        if client.get("/health", timeout=2).status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.5)
                log = (folder / "llama.log").read_text("utf-8", errors="replace")
                if not full_offload(log):
                    raise ValueError("Full GPU residency was not confirmed. No CPU fallback was used.")
                props = client.get("/props").raise_for_status().json()
                actual = props.get("default_generation_settings", {}).get("n_ctx", props.get("n_ctx", 0))
                if int(actual) < config["context_size"]:
                    raise ValueError("The model server did not allocate the requested context.")
                atomic_json(
                    folder / "runtime.json",
                    {"context": actual, "model": model.name, "full_gpu": True, "props": props},
                )
                yield client


class Evaluator:
    def __init__(
        self,
        provider,
        store,
        run_id,
        folder,
        cap,
        check,
        client=None,
        context_size=16384,
        *,
        codex_config=None,
        model=None,
        reasoning_override=None,
        discovery_reasoning="low",
        verification_reasoning="low",
    ):
        self.provider, self.store, self.run_id = provider, store, run_id
        self.folder, self.cap, self.check, self.client = folder, cap, check, client
        self.context_size = context_size
        self.reasoning_override = reasoning_override
        self.discovery_reasoning = reasoning_override or discovery_reasoning
        self.verification_reasoning = reasoning_override or verification_reasoning
        self.codex = (codex_config or codex_settings()) if provider == "codex" else None
        # Retired models in historical snapshots continue to fall back to the provider default.
        requested = self.codex.get("model") if self.codex else model
        self.model = PROVIDERS[provider]["model"]
        if provider == "local" and model:
            self.model = model
        elif provider == "openai" and requested == ASTRA:
            self.model = ASTRA
        elif provider in {"openai", "codex"} and requested in get_args(ResponsesModel):
            self.model = requested
        self.output_limit = 1536 if self.model == ASTRA else MAX_OUTPUT
        if provider == "openai" and self.model == "gpt-6-luna":
            # Reasoning and the structured response share the same token allowance.
            self.output_limit = 12288
        # API input_size is a UTF-8 byte bound; local input_size uses llama.cpp's tokenizer.
        self.discovery_budget = context_size - MAX_OUTPUT - 2048 if provider == "local" else 48000
        self.verification_budget = self.discovery_budget

    def post(self, client, url, headers, body):
        mailbox = queue.Queue(maxsize=1)

        def send():
            try:
                mailbox.put((True, client.post(url, headers=headers, json=body)))
            except Exception as exc:
                mailbox.put((False, exc))

        thread = threading.Thread(target=send, daemon=True)
        thread.start()
        deadline = time.monotonic() + (
            900 if self.provider == "local" else 330 if self.provider == "codex" else 180
        )
        while True:
            self.check()
            try:
                ok, result = mailbox.get(timeout=0.2)
                if not ok:
                    raise result
                return result
            except queue.Empty:
                if time.monotonic() > deadline:
                    raise ValueError("The model request exceeded its time limit. Completed work is saved.")

    def input_size(self, system, prompt):
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        if self.provider == "local":
            template = (
                self.post(self.client, "/apply-template", {}, {"messages": messages}).raise_for_status().json()
            )
            result = self.post(self.client, "/tokenize", {}, {"content": template["prompt"], "add_special": True})
            return len(result.raise_for_status().json()["tokens"])
        # UTF-8 bytes give a deliberately conservative request bound, not a measured token count.
        return len((system + prompt).encode("utf-8")) + 2048

    def request_system(self, system, schema):
        if self.provider in {"zai", "deepseek"}:
            return (
                system + "\nReturn JSON only matching this schema: " + json.dumps(schema, ensure_ascii=False)
            )
        return system

    def request_size(self, system, prompt, response_type):
        schema = response_type.model_json_schema()
        prepared = self.request_system(system, schema)
        # Include the native structured-output schema in the bound without duplicating it in the prompt.
        if self.provider not in {"zai", "deepseek"}:
            prepared += "\n" + json.dumps(schema, ensure_ascii=False)
        return self.input_size(prepared, prompt)

    def report(self, message):
        self.store.update(self.run_id, message=message)

    def wait_for_retry(self, reason, delay, retry, total=None):
        previous = self.store.get(self.run_id)["message"]
        deadline = time.monotonic() + delay
        next_update = 0
        while True:
            self.check()
            now = time.monotonic()
            remaining = deadline - now
            if remaining <= 0:
                break
            if now >= next_update:
                self.report(
                    f"{reason} Retrying in {math.ceil(remaining)} seconds "
                    f"(retry {retry} of {len(SERVICE_RETRY_DELAYS) if total is None else total})."
                )
                next_update = now + 5
            time.sleep(min(0.2, remaining))
        self.report(previous)

    def _request(self, system, prompt, schema, reasoning_effort="none"):
        p = self.provider
        model = self.model
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        shape = {
            "type": "json_schema",
            "json_schema": {"name": "selection", "strict": True, "schema": schema},
        }
        if p == "local":
            return (
                "/v1/chat/completions",
                {},
                {
                    "model": "local",
                    "messages": messages,
                    "response_format": shape,
                    "max_tokens": MAX_OUTPUT,
                    "temperature": 1,
                    "top_p": 0.95,
                    "top_k": 64,
                    "stream": False,
                },
            )
        key = os.environ.get("CODEX_API_KEY", "") if p == "codex" else os.environ[PROVIDERS[p]["key"]]
        if p == "gemini":
            return (
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                {"x-goog-api-key": key},
                {
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "responseJsonSchema": schema,
                        "maxOutputTokens": MAX_OUTPUT,
                        "thinkingConfig": {"thinkingLevel": self.reasoning_override or "low"},
                    },
                },
            )
        if p in {"openai", "codex"}:
            body = {
                "model": model,
                "instructions": system,
                "input": prompt,
                "store": False,
                "service_tier": "default",
                "max_output_tokens": self.output_limit,
                "reasoning": {"effort": reasoning_effort},
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "selection",
                        "strict": True,
                        "schema": schema,
                    }
                },
            }
            if p == "codex":
                # The bridge removes max_output_tokens upstream; it cannot enforce that cap.
                body.pop("max_output_tokens")
                body.pop("service_tier")
                body["stream"] = False
                return (
                    self.codex["base_url"] + "/responses",
                    {"Authorization": f"Bearer {key}"} if key else {},
                    body,
                )
            return "https://api.openai.com/v1/responses", {"Authorization": f"Bearer {key}"}, body
        endpoints = {
            "zai": "https://api.z.ai/api/paas/v4/chat/completions",
            "deepseek": "https://api.deepseek.com/chat/completions",
        }
        body = {
            "model": model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "max_tokens": MAX_OUTPUT,
            "stream": False,
            "thinking": {"type": "enabled" if p == "zai" else "disabled"},
        }
        return endpoints[p], {"Authorization": f"Bearer {key}"}, body

    def _parse(self, result):
        if self.provider == "gemini":
            candidate = (result.get("candidates") or [{}])[0]
            if candidate.get("finishReason") != "STOP":
                raise ValueError("The API refused or truncated the selection response.")
            text = "".join(
                p.get("text", "")
                for p in candidate.get("content", {}).get("parts", [])
                if not p.get("thought")
            )
            return text
        if self.provider in {"openai", "codex"}:
            if result.get("status") != "completed":
                raise ValueError("The API refused or truncated the selection response.")
            text = "".join(
                part.get("text", "")
                for item in result.get("output", [])
                for part in item.get("content", [])
                if part.get("type") == "output_text"
            )
            return text
        choice = (result.get("choices") or [{}])[0]
        if choice.get("finish_reason") != "stop":
            raise ValueError("The model refused or truncated the selection response.")
        return choice.get("message", {}).get("content", "")

    def request_fingerprint(self, system, prompt, response_type, reasoning_effort="none"):
        schema = response_type.model_json_schema()
        fingerprint = hashlib.sha256(
            json.dumps(
                [
                    self.provider,
                    self.model,
                    system,
                    prompt,
                    schema,
                    f"thinkingLevel:{self.reasoning_override}" if self.provider == "gemini" and self.reasoning_override
                    else self.reasoning_override or reasoning_effort,
                    self.output_limit,
                    self.context_size,
                    *([self.codex["base_url"]] if self.codex else []),
                ],
                ensure_ascii=False,
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        return fingerprint

    def cached(self, system, prompt, response_type, key, reasoning_effort="none"):
        """Read an exact previous response without issuing a request or changing its cache."""
        self.check()
        fingerprint = self.request_fingerprint(system, prompt, response_type, reasoning_effort)
        cache = self.folder / f"{key}-{fingerprint[:16]}.json"
        if cache.exists():
            try:
                return response_type.model_validate_json(cache.read_text("utf-8"))
            except ValueError:
                return None
        return None

    def call(self, system, prompt, response_type, key, *, validate=None, reasoning_effort="none",
             output_retry_delays=None, repair_instruction=None, audio=()):
        self.check()
        schema = response_type.model_json_schema()
        fingerprint = self.request_fingerprint(system, prompt, response_type, reasoning_effort)
        # Shorts send only 16 kHz mono PCM WAVs. Keep inline media out of saved requests.
        if audio:
            if self.provider != "openai" or self.model != ASTRA:
                raise ValueError("Clip audio requires Astra.")
            hashes = [(clip, hashlib.sha256(wav).hexdigest()) for clip, wav in audio]
            fingerprint = hashlib.sha256((fingerprint + json.dumps(hashes)).encode()).hexdigest()
        cache = self.folder / f"{key}-{fingerprint[:16]}.json"
        if cache.exists():
            try:
                parsed = response_type.model_validate_json(cache.read_text("utf-8"))
                if validate:
                    validate(parsed)
                return parsed
            except ValueError as exc:
                if output_retry_delays is None:
                    raise ModelOutputError("The model's suggestion could not be verified.") from exc
                # Highlights can regenerate an obsolete or invalid cached suggestion.
        attempt = 0
        service_retries = 0
        output_retries = 1 if output_retry_delays is None else len(output_retry_delays)
        reasoning_effort = self.reasoning_override or reasoning_effort
        original_prompt = prompt
        while attempt <= output_retries:
            self.check()
            size = self.request_size(system, prompt, response_type)
            # The audio multiplier is already included in the 20 billed tokens per second.
            size += sum(20 * math.ceil(len(wav) / 32000) + 32 for _, wav in audio)
            limit = self.context_size - MAX_OUTPUT - 256 if self.provider == "local" else 60000
            if size > limit:
                raise ValueError(
                    "The request exceeds the safe context budget. No transcript text was truncated."
                )
            url, headers, body = self._request(
                self.request_system(system, schema), prompt, schema, reasoning_effort
            )
            input_rate, output_rate = rates(self.provider, model=self.model)
            reserve = 0
            if self.provider != "local":
                write_rate = input_rate * 1.25 if self.model == ASTRA else input_rate
                reserve = (size * write_rate + self.output_limit * output_rate) / 1e6
            log_body = body
            if audio:
                log_body = {**body, "audio_sha256": hashes}
                content = [{"type": "input_text", "text": prompt}]
                for clip, wav in audio:
                    content.append({"type": "input_text", "text": f"Clip {clip}"})
                    content.append({"type": "input_audio", "audio_url":
                                    "data:audio/wav;base64," + base64.b64encode(wav).decode("ascii")})
                body = {**body, "input": [{"role": "user", "content": content}]}
            model = self.model
            if self.provider == "local" and model == PROVIDERS["local"]["model"]:
                model = self.store.get(self.run_id)["config"].get("local_model", "local")
            request_id = self.store.reserve(
                self.run_id,
                reserve,
                self.cap,
                {
                    "provider": self.provider,
                    "model": model,
                    "step": key,
                    "attempt": attempt + 1,
                    "service_retries": service_retries,
                    "input_usd_per_million": None if self.codex else input_rate,
                    "output_usd_per_million": None if self.codex else output_rate,
                    "budget_usd": self.cap,
                    "pricing_checked": "2026-12-19" if model == ASTRA else "2026-11-11" if model == "gpt-6.1-terra" else "2026-09-22" if self.provider == "openai" else "2026-09-06",
                    "prompt_sha256": fingerprint,
                    "request_sha256": hashlib.sha256(
                        json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")
                    ).hexdigest(),
                    "reasoning_effort": self.reasoning_override or (reasoning_effort if self.provider in {"openai", "codex"} else None),
                    **(
                        {"pricing_basis": "codex_subscription", "output_token_limit_enforced": False}
                        if self.codex
                        else {}
                    ),
                },
            )
            response = None
            started = time.monotonic()
            # Save only the request body: URLs/headers can contain credentials.
            atomic_json(self.folder / f"{key}-{request_id}.request.json", log_body)
            try:
                if self.client:
                    response = self.post(self.client, url, headers, body)
                else:
                    with httpx.Client(
                        timeout=httpx.Timeout(300 if self.codex else 120, connect=15), trust_env=False
                    ) as client:
                        response = self.post(client, url, headers, body)
                if response.status_code >= 400:
                    response.raise_for_status()
                try:
                    raw = response.json()
                except ValueError as exc:
                    raise ModelOutputError("The model returned an unreadable response.") from exc
                atomic_json(self.folder / f"{key}-{request_id}.response.json", raw)
                measured = token_usage(self.provider, raw)
                measured["elapsed_seconds"] = round(time.monotonic() - started, 3)
                input_tokens, output_tokens = measured["input_tokens"], measured["output_tokens"]
                actual = 0 if self.provider in {"local", "codex"} else None
                if input_tokens is not None and output_tokens is not None:
                    actual = (input_tokens * input_rate + output_tokens * output_rate) / 1e6
                    if self.provider == "openai" and self.model == ASTRA:
                        details = raw["usage"].get("input_tokens_details") or {}
                        if audio:
                            measured["audio_seconds"] = sum(len(wav) / 32000 for _, wav in audio)
                            if type(details.get("audio_tokens")) is int:
                                measured["audio_cost"] = details["audio_tokens"] * input_rate / 1e6
                        writes = details.get("cache_write_tokens") or 0
                        hits = measured["cached_input_tokens"] or 0
                        actual += (writes * 2 - hits * 7.6) / 1e6
                # Record billed work even when its content is truncated, refused or invalid JSON.
                self.store.settle(request_id, actual, measured)
                atomic_json(
                    self.folder / f"{key}-{request_id}.usage.json",
                    {
                        "usage": raw.get("usageMetadata" if self.provider == "gemini" else "usage"),
                        **measured,
                        "rates": None if self.codex else [input_rate, output_rate],
                        "provider": self.provider,
                        "request_id": request_id,
                        "estimated_cost_usd": None if self.codex else actual,
                    },
                )
                try:
                    text = self._parse(raw)
                    if not text:
                        raise ValueError("The model returned an empty response.")
                    parsed = response_type.model_validate_json(text)
                    if validate:
                        validate(parsed)
                except ValueError as exc:
                    raise ModelOutputError(
                        str(exc)
                        if isinstance(exc, (ModelAnchorError, ModelRankingError))
                        else "The model's response could not be validated."
                    ) from exc
                atomic_json(cache, parsed.model_dump())
                return parsed
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                reason = (
                    f"The model service returned HTTP {status}." if status is not None
                    else "The model service could not complete the request."
                )
                # A failed response may still have been billed. Preserve its reservation
                # and reserve each retry separately, under the same spending limit.
                self.store.settle(request_id, None, {
                    "http_status": status,
                    "transport_error": type(exc).__name__ if status is None else None,
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                })
                retryable = status in RETRYABLE_HTTP_STATUS if status is not None else isinstance(
                    exc, (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError)
                )
                if not retryable:
                    raise ValueError(
                        f"{reason} Check the model service settings and access. Completed work is saved."
                    ) from exc
                if service_retries >= len(SERVICE_RETRY_DELAYS):
                    raise ValueError(
                        f"{reason} Automatic retries exhausted. Completed work is saved; try again later."
                    ) from exc
                delay = SERVICE_RETRY_DELAYS[service_retries]
                if status is not None:
                    retry_after = exc.response.headers.get("Retry-After", "")
                    try:
                        seconds = float(retry_after)
                    except ValueError:
                        try:
                            seconds = parsedate_to_datetime(retry_after).timestamp() - time.time()
                        except (ValueError, TypeError, OverflowError):
                            seconds = 0
                    if math.isfinite(seconds):
                        delay = max(delay, seconds)
                if delay > 900:
                    raise ValueError(
                        f"{reason} The service requested a wait longer than 15 minutes. "
                        "Completed work is saved; try again later."
                    ) from exc
                service_retries += 1
                self.store.settle(request_id, None, {"retry_delay_seconds": delay})
                self.wait_for_retry(reason, delay, service_retries)
            except ModelOutputError as exc:
                if attempt >= output_retries or response is None or response.status_code >= 400:
                    raise
                prompt = original_prompt + (
                    f"\nValidation problem: {exc} Return valid JSON matching the schema. "
                    + (repair_instruction or (
                        "Return only the supplied candidate IDs, each exactly once in ranked order."
                        if isinstance(exc.__cause__, ModelRankingError)
                        else "Use only supplied anchors in their original order and keep the proposed idea inside the clip."))
                )
                if output_retry_delays is not None:
                    delay = output_retry_delays[attempt]
                    self.wait_for_retry("The model returned an invalid suggestion.", delay,
                                        attempt + 1, total=output_retries)
                attempt += 1
        raise AssertionError("Unreachable")
