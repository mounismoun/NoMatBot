from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from yt_dlp import YoutubeDL

from .models import SongQuestion


LOGGER = logging.getLogger(__name__)


def is_remote_audio_source(value: str | None) -> bool:
    if not value:
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


class AudioCacheManager:
    def __init__(
        self,
        assets_dir: Path,
        on_cached: Callable[[str, str], None] | None = None,
    ) -> None:
        self.assets_dir = assets_dir
        self.on_cached = on_cached
        self.assets_dir.mkdir(parents=True, exist_ok=True)

    def prepare_questions(self, questions: list[SongQuestion]) -> None:
        for question in questions:
            if question.cached_file_path and Path(question.cached_file_path).is_file():
                continue
            if not is_remote_audio_source(question.youtube_url):
                continue
            try:
                cached_path = str(self.ensure_download(question))
                if question.cached_file_path != cached_path:
                    question.cached_file_path = cached_path
                    if self.on_cached is not None:
                        self.on_cached(question.id, cached_path)
            except Exception as exc:
                LOGGER.exception("Failed to cache audio for %s", question.id, exc_info=exc)

    def ensure_download(self, question: SongQuestion) -> Path:
        existing = self._find_existing_file(question.questionid, question.id)
        if existing is not None:
            return existing

        download_dir = self._download_dir_for(question.questionid)
        output_template = str(download_dir / f"{question.id}.%(ext)s")
        options = {
            "format": "bestaudio/best",
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "outtmpl": output_template,
        }
        with YoutubeDL(options) as ydl:
            ydl.download([question.youtube_url])

        downloaded = self._find_existing_file(question.questionid, question.id)
        if downloaded is None:
            raise FileNotFoundError(f"Downloaded file for {question.id} was not found.")
        return downloaded

    def _download_dir_for(self, questionid: str) -> Path:
        download_dir = self.assets_dir / questionid / "downloads"
        download_dir.mkdir(parents=True, exist_ok=True)
        return download_dir

    def _find_existing_file(self, questionid: str, question_id: str) -> Path | None:
        download_dir = self._download_dir_for(questionid)
        matches = sorted(download_dir.glob(f"{question_id}.*"))
        for path in matches:
            if path.is_file():
                return path
        return None
