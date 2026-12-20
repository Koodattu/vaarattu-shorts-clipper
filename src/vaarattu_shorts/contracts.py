from __future__ import annotations

import re
from typing import Literal, get_args
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel, ConfigDict, Field, model_validator

CHANNEL_ID = "UCUCV40VqBZqt83afjbbICvw"
MIN_CLIP_US = 3000000
MAX_CLIP_US = 90000000  # Retain support for saved clips and manual edits.


def clip_duration_limit(body):
    if body.get("context_expanded"):
        return float("inf")
    # Explicit audit previews preserve an original suggestion, including long ones.
    original = body.get("audit_original_bounds")
    if original:
        return max(MAX_CLIP_US, original["end_us"] - original["start_us"] + 1000000)
    return MAX_CLIP_US


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


def video_id(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", value):
        return value
    url = urlparse(value)
    if url.scheme not in {"http", "https"} or url.username or url.password:
        raise ValueError("Enter a YouTube video URL or its 11-character ID.")
    if url.hostname == "youtu.be":
        found = url.path.strip("/")
    elif url.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        found = parse_qs(url.query).get("v", [""])[0] if url.path == "/watch" else ""
    else:
        found = ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", found):
        raise ValueError("Select one YouTube video, not a channel or playlist.")
    return found


def source_url(value):
    value = value.strip()
    parsed = urlparse(value)
    if parsed.hostname in {"twitch.tv", "www.twitch.tv", "m.twitch.tv"}:
        match = re.fullmatch(r"/videos/(\d+)/?", parsed.path)
        if parsed.scheme not in {"https", "http"} or not match or parsed.username or parsed.password or parsed.port:
            raise ValueError("Use a completed Twitch VOD URL, such as https://www.twitch.tv/videos/123456.")
        return "twitch", match[1], f"https://www.twitch.tv/videos/{match[1]}"
    try:
        identity = video_id(value)
    except ValueError:
        raise ValueError("Enter a YouTube video or a completed Twitch VOD URL.") from None
    return "youtube", identity, f"https://www.youtube.com/watch?v={identity}"


def recording_id(value: str) -> str:
    provider, identity, url = source_url(value)
    return identity if provider == "youtube" else url


class Rect(Contract):
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def contained(self):
        if self.x + self.width > 1.000001 or self.y + self.height > 1.000001:
            raise ValueError("Crop must stay inside the source frame.")
        return self


class Layout(Contract):
    name: str = Field(min_length=1, max_length=80)
    camera: Rect
    gameplay: Rect
    calibrated: bool = False
    solo_host: bool = False
    camera_height: int = Field(default=608, ge=192, le=1728, multiple_of=2)
    camera_fit: Literal["cover", "contain"] = "cover"
    gameplay_fit: Literal["cover", "contain"] = "cover"
    camera_ratio: Literal["panel", "free", "16:9", "4:3", "1:1", "9:16"] = "panel"
    gameplay_ratio: Literal["panel", "free", "16:9", "4:3", "1:1", "9:16"] = "panel"

    @model_validator(mode="after")
    def named(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Enter a preset name.")
        return self


class LayoutScreenshot(Contract):
    name: str = Field(min_length=1, max_length=255)
    data: str = Field(max_length=1_800_000, pattern=r"^data:image/jpeg;base64,")
    width: int | None = Field(default=None, ge=32, le=100000)
    height: int | None = Field(default=None, ge=32, le=100000)

    @model_validator(mode="after")
    def dimensions(self):
        if (self.width is None) != (self.height is None):
            raise ValueError("Include both screenshot dimensions.")
        return self


class LayoutSave(Layout):
    screenshot: LayoutScreenshot | None = None


ResponsesModel = Literal["gpt-6-luna", "gpt-6.1-terra"]


ReasoningEffort = Literal["none", "low", "medium", "high", "xhigh", "max"]
REASONING_EFFORTS = {
    "openai": get_args(ReasoningEffort),
    "codex": get_args(ReasoningEffort),
    "gemini": ("low", "medium", "high"),
}
Provider = Literal["local", "gemini", "openai", "codex", "zai", "deepseek", "meta"]


class ModelSelection(Contract):
    provider: Provider
    reasoning_effort: ReasoningEffort | None = None
    openai_model: ResponsesModel | None = None
    codex_model: ResponsesModel | None = None

    @model_validator(mode="after")
    def supported_effort(self):
        if self.reasoning_effort is not None and self.reasoning_effort not in REASONING_EFFORTS.get(self.provider, ()):
            raise ValueError("Choose a reasoning effort supported by this model.")
        return self


class ClipAnalysisOptions(ModelSelection):
    budget_usd: float | None = Field(default=None, ge=0, le=100)
    local_model: Literal["gemma4-31b", "gemma4-26b-a4b"] | None = None


class RunRequest(ModelSelection):
    video: str
    reprocess_mode: Literal["fresh", "rediscover"] = "fresh"
    replace_previous: bool = False
    history_token: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    asr: Literal["turbo"] = "turbo"
    provider: Provider = "local"
    local_model: Literal["gemma4-31b", "gemma4-26b-a4b"] = "gemma4-31b"
    context_size: Literal[16384, 32768] = 16384
    budget_usd: float = Field(default=0, ge=0, le=100)
    layout_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    stream_id: int | None = Field(default=None, gt=0, le=2147483647)
    stream_offset_seconds: float | None = None
    alignment_confirmed: bool = False
    discovery_reasoning: Literal["none", "low", "medium", "high", "xhigh"] = "low"
    verification_reasoning: Literal["none", "low", "medium", "high", "xhigh"] = "low"
    video_encoder: Literal["libx264", "h264_nvenc"] = "h264_nvenc"
    trim_silence: bool = True
    final_transcription: bool = False
    correct_captions: bool = False
    shorts_editor: bool = False
    astra_audio: bool = False

    @model_validator(mode="after")
    def normalize(self):
        self.video = recording_id(self.video)
        if self.astra_audio and not self.shorts_editor:
            raise ValueError("Enable the Shorts editor before sending clip audio to Astra.")
        if self.shorts_editor and (self.provider != "openai" or self.final_transcription or self.correct_captions):
            raise ValueError("Use the OpenAI Shorts editor by itself for final captions.")
        if self.provider not in {"local", "codex"} and self.budget_usd <= 0:
            raise ValueError("Set a spending limit for the selected API provider.")
        if self.provider == "codex":
            self.budget_usd = 0
        if self.alignment_confirmed and (self.stream_id is None or self.stream_offset_seconds is None):
            raise ValueError("A confirmed chat mapping needs a stream and measured offset.")
        return self


class Word(Contract):
    id: str
    start_us: int = Field(ge=0)
    end_us: int = Field(ge=0)
    text: str
    probability: float | None = None

    @model_validator(mode="after")
    def ordered(self):
        if self.end_us <= self.start_us:
            raise ValueError("Word interval must have positive duration.")
        return self


class Scores(Contract):
    standalone: int = Field(ge=0, le=4)
    opening: int = Field(ge=0, le=4)
    substance: int = Field(ge=0, le=4)
    payoff: int = Field(ge=0, le=4)
    fidelity: int = Field(ge=0, le=4)

    def total(self) -> int:
        return sum(self.model_dump().values())

    def priority(self) -> tuple[int, ...]:
        return self.substance, self.payoff, self.standalone, self.fidelity, self.opening


class DiscoveryCandidate(Contract):
    outcome: Literal["accept", "reject", "needs_context"]
    start_word_id: str
    end_word_id: str
    idea_word_id: str
    category: Literal["opinion", "story", "observation", "joke", "explanation", "conversation"]
    scores: Scores
    flags: list[str]
    reason: str


class Candidate(DiscoveryCandidate):
    summary_fi: str
    title_fi: str


class Proposals(Contract):
    candidates: list[DiscoveryCandidate]
    feedback: str = Field(min_length=1, max_length=240, pattern=r"\S")


class EditRequest(Contract):
    expected_revision: int = Field(ge=1)
    start_us: int = Field(ge=0)
    end_us: int = Field(gt=0)
    title: str = Field(min_length=1, max_length=200)
    words: list[Word] = Field(max_length=1000)
    layout_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    reviewed: bool = False
    trim_silence: bool | None = None
    video_encoder: Literal["libx264", "h264_nvenc"] | None = None
