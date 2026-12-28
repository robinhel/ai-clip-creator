"""Pydantic configuration schema models — no I/O, no environment access."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class ClipConfig(BaseModel):
    min_seconds: int = 150
    max_seconds: int = 150
    preroll_s: int = 25
    postroll_s: int = 10
    min_clip_gap_s: int = 120  # minimum seconds between candidates sent to LLM
    min_picks: int = 0  # force-accept top candidates if the LLM accepts fewer than this
    ask_without_speech: bool = False  # ask the LLM about moments with no transcript (trailers, music)
    # v2: part grades, cuts on whole sentences and one calibration call per VOD. legacy: as before.
    selection_mode: Literal["legacy", "v2"] = "v2"
    select: Literal["llm", "signals"] = "llm"  # signals = the top candidates become clips, no LLM call
    signals_top_n: int = 15  # how many clips signals mode makes per run
    # LLM pick calls at the same time; 1 = one by one, as in the original
    parallel_picks: int = Field(default=1, ge=1, le=8)


class CandidatesConfig(BaseModel):
    density_window_s: int = 15
    density_peak_multiplier: float = 4.0
    existing_clip_boost: float = 100.0  # cap: a Twitch clip scores 25 × log10(1 + views)
    clip_command_boost: float = 25.0
    dedupe_window_s: int = 60
    transcript_hype_score: float = 12.0
    audio_energy_enabled: bool = True
    audio_energy_window_s: float = 2.0
    audio_energy_peak_multiplier: float = 2.0
    audio_energy_boost: float = 15.0
    # Chat messages with one of these words (whole word, any case) add reaction_weight to a chat peak.
    reaction_words: list[str] = []
    reaction_weight: float = 0.0
    # One sender adds at most this much to a chat window (None: no cap). A spammer is not a hot chat.
    density_author_cap: float | None = None
    # The rise over the previous chat window counts this much extra: a sudden jump beats a slow rise.
    density_surge_gain: float = 0.0
    # Chat reacts some seconds after the moment: a chat peak moves back this much (never below 0).
    chat_lag_s: float = 0.0
    scene_enabled: bool = False  # picture cuts as candidates, for video without speech (trailers)
    scene_threshold: float = 0.3  # ffmpeg scene score 0-1
    scene_boost: float = 30.0
    scene_max: int = 12  # keep only the strongest cuts per video
    hype_keywords: list[str] = [
        "jaja",
        "jeje",
        "jajaj",
        "jajaja",
        "lmao",
        "lol",
        "xd",
        "xdd",
        "omg",
        "wow",
        "nooo",
        "noooo",
        "increíble",
        "increible",
        "tremendo",
        "brutal",
        "dios",
        "wtf",
        "carajo",
        "caray",
        "bestia",
        "monstro",
    ]


class TranscribeConfig(BaseModel):
    model: str = "medium"
    compute_type: str = "int8"
    language: str = "auto"  # "auto" → language=None to faster-whisper (auto-detect)
    chunk_minutes: int = 0  # 0 = disabled; >0 splits audio into N-minute chunks
    chunk_overlap_s: int = 30  # overlap between adjacent chunks to avoid boundary word loss
    max_workers: int = 4  # ThreadPoolExecutor concurrency for parallel transcription


class RetryConfig(BaseModel):
    max_attempts: int = 3
    wait_min_s: float = 1.0
    wait_max_s: float = 30.0
    multiplier: float = 2.0
    jitter: bool = True


class LLMConfig(BaseModel):
    provider: Literal["openai", "anthropic", "ollama"] = "anthropic"
    model_anthropic: str = "claude-sonnet-4-6"
    model_openai: str = "gpt-4.1"
    model_ollama: str = "llama3.1:8b"
    retry: RetryConfig = RetryConfig()
    instructions: str = ""  # replaces the Twitch intro of the system prompt (Anthropic); "" = unchanged
    frames: int = 0  # frames from the candidate's window sent with each question (Anthropic); 0 = none


class CaptionConfig(BaseModel):
    enabled: bool = False
    font: str = "Arial"
    font_size: int = 72  # ASS pts at 1080×1920; 72 ≈ TikTok-style captions
    outline: int = 3
    position: str = "bottom"
    # "box": bold capitals, up to 3 words, a coloured box behind the word being said, above the bottom
    # safe zone or on the seam when stacked. "outline": the old karaoke look and placement (MarginV 80).
    style: Literal["box", "outline"] = "box"
    # ASS &HAABBGGRR; default gold
    box_colour: str = Field(default="&H0000D7FF", pattern=r"^&H[0-9A-Fa-f]{8}$")


class ReframeConfig(BaseModel):
    # fit: whole frame, blurred fill. zoom: 1000 px high, sides cut, on black (clipper.ZOOM_TOP)
    # square: a centred 1080x1080 square on black (clipper.SQUARE_TOP)
    # split: a 2:1 picture on black (clipper.SQUARE_TOP), room for a background video below it
    mode: Literal[
        "center", "webcam", "face", "none", "stacked", "fit", "zoom", "square", "split"
    ] = "center"
    background: str | None = None  # split: the file in campaign's background library
    webcam_rect: list[int] | None = None
    # Several camera positions: each clip uses the one where faces are found. The first is the default.
    webcam_rects: list[list[int]] | None = None
    gameplay_rect: list[int] | None = None
    split_ratio: float = Field(default=0.4, ge=0.01, le=0.99)
    # The video encoder's ffmpeg arguments for the cut clip. None: libx264 fast crf 23.
    video_args: list[str] | None = None


class CloudConfig(BaseModel):
    resource_group: str = (
        "clipsmith-rg"  # used by `status` command; runs get their own ephemeral rg
    )
    location: str = "eastus"
    aci_cpu: float = 4.0
    aci_memory_gb: float = 16.0
    docker_image: str = ""
    gpu_sku: str = ""  # e.g. "V100" — empty means CPU-only
    acr_login_server: str = ""
    acr_username: str = ""
    acr_password: str = ""
    key_vault_uri: str = ""
    secret_names: list[str] = []


class CheckpointConfig(BaseModel):
    enabled: bool = True
    dir: str = ".checkpoints"


class PublishConfig(BaseModel):
    youtube_credentials: str = "credentials.json"
    youtube_token: str = ".youtube_token.json"
    youtube_privacy: Literal["private", "unlisted", "public"] = "private"
    youtube_category: int = 20  # 20 = Gaming


class AppConfig(BaseModel):
    channels: list[str] = Field(default_factory=list)
    poll_interval_s: int = 120
    work_dir: Path = Path("./work")
    out_dir: Path = Path("./out")
    clip: ClipConfig = ClipConfig()
    candidates: CandidatesConfig = CandidatesConfig()
    transcribe: TranscribeConfig = TranscribeConfig()
    llm: LLMConfig = LLMConfig()
    caption: CaptionConfig = CaptionConfig()
    reframe: ReframeConfig = ReframeConfig()
    cloud: CloudConfig = CloudConfig()
    checkpoint: CheckpointConfig = CheckpointConfig()
    publish: PublishConfig = PublishConfig()
