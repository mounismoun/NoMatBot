from __future__ import annotations

import json
import math
import random
import shutil
import subprocess
from pathlib import Path

import discord
from mutagen import File as MutagenFile


QUIZ_CLIP_SECONDS = 40
_AUDIO_DURATION_CACHE: dict[str, float] = {}


def resolve_binary(explicit_env_name: str, default_name: str) -> str | None:
    from .config import get_env

    explicit = get_env(explicit_env_name)
    if explicit:
        explicit_path = Path(explicit)
        if explicit_path.is_file():
            return str(explicit_path)
        resolved = shutil.which(explicit)
        if resolved:
            return resolved

    resolved_default = shutil.which(default_name)
    if resolved_default:
        return resolved_default
    return None


class SilenceAudioSource(discord.AudioSource):
    """A tiny PCM source that emits silence for a fixed duration."""

    def __init__(self, duration_seconds: float, *, sample_rate: int = 48000) -> None:
        self.sample_rate = sample_rate
        self.frame_duration_ms = 20
        self.frame_size = int(sample_rate * (self.frame_duration_ms / 1000))
        self.total_frames = math.ceil((duration_seconds * 1000) / self.frame_duration_ms)
        self.sent_frames = 0
        self._chunk = b"\x00\x00" * 2 * self.frame_size

    def read(self) -> bytes:
        if self.sent_frames >= self.total_frames:
            return b""
        self.sent_frames += 1
        return self._chunk

    def is_opus(self) -> bool:
        return False


def _get_duration_with_mutagen(file_path: str) -> float | None:
    audio = MutagenFile(file_path)
    if audio is None or audio.info is None or not hasattr(audio.info, "length"):
        return None
    return float(audio.info.length)


def _get_duration_with_ffprobe(file_path: str) -> float | None:
    ffprobe_executable = resolve_binary("FFPROBE_PATH", "ffprobe")
    if ffprobe_executable is None:
        return None

    command = [
        ffprobe_executable,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        file_path,
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None

    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return None

    format_info = payload.get("format", {})
    format_duration = format_info.get("duration")
    if format_duration is not None:
        try:
            return float(format_duration)
        except (TypeError, ValueError):
            pass

    for stream in payload.get("streams", []):
        duration = stream.get("duration")
        if duration is None:
            continue
        try:
            return float(duration)
        except (TypeError, ValueError):
            continue
    return None


def get_audio_duration_seconds(file_path: str) -> float:
    cached_duration = _AUDIO_DURATION_CACHE.get(file_path)
    if cached_duration is not None:
        return cached_duration

    duration_seconds = _get_duration_with_mutagen(file_path)
    if duration_seconds is None:
        duration_seconds = _get_duration_with_ffprobe(file_path)
    if duration_seconds is None:
        raise ValueError(
            f"Could not determine duration for {file_path}. "
            "Install ffprobe or set FFPROBE_PATH in .env."
        )
    _AUDIO_DURATION_CACHE[file_path] = duration_seconds
    return duration_seconds


def choose_random_middle_offset(duration_seconds: float, clip_seconds: int = QUIZ_CLIP_SECONDS) -> float:
    if duration_seconds <= clip_seconds:
        return 0.0

    latest_start = max(duration_seconds - clip_seconds, 0.0)
    if duration_seconds <= clip_seconds * 3:
        return random.uniform(0.0, latest_start)

    lower_bound = clip_seconds
    upper_bound = max(duration_seconds - (clip_seconds * 2), lower_bound)
    return random.uniform(lower_bound, upper_bound)


def build_quiz_audio_source(file_path: str, *, clip_seconds: int = QUIZ_CLIP_SECONDS) -> discord.AudioSource:
    ffmpeg_executable = resolve_binary("FFMPEG_PATH", "ffmpeg")
    if ffmpeg_executable is None:
        raise RuntimeError("ffmpeg was not found. Install ffmpeg or set FFMPEG_PATH in .env.")

    duration_seconds = get_audio_duration_seconds(file_path)
    start_offset = choose_random_middle_offset(duration_seconds, clip_seconds=clip_seconds)
    before_options = f"-ss {start_offset:.3f}"
    options = f"-vn -t {clip_seconds}"
    return discord.FFmpegPCMAudio(
        executable=ffmpeg_executable,
        source=str(Path(file_path)),
        before_options=before_options,
        options=options,
    )
