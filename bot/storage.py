from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .models import AnswerMode, GameMode, GameSettings, GuildSession, SongQuestion


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JsonStorage:
    def __init__(
        self,
        guild_settings_file: Path,
        player_stats_file: Path,
        questions_root_dir: Path,
    ) -> None:
        self.guild_settings_file = guild_settings_file
        self.player_stats_file = player_stats_file
        self.questions_root_dir = questions_root_dir

        self.guild_settings_file.parent.mkdir(parents=True, exist_ok=True)
        self.player_stats_file.parent.mkdir(parents=True, exist_ok=True)
        self.questions_root_dir.mkdir(parents=True, exist_ok=True)

        self.guild_settings: dict[str, dict[str, object]] = self._load_dict(self.guild_settings_file)
        self.player_stats: dict[str, dict[str, dict[str, object]]] = self._load_dict(
            self.player_stats_file
        )
        self.questions_payload: list[dict[str, object]] = []
        self.question_file_map: dict[str, Path] = {}
        self._reload_questions_payload()

    def _load_dict(self, path: Path) -> dict:
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
        return payload if isinstance(payload, dict) else {}

    def _load_question_document(self, path: Path) -> tuple[str, list[dict[str, object]], bool]:
        folder_questionid = path.parent.name
        if not path.exists():
            return folder_questionid, [], False

        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return folder_questionid, [], False

        if isinstance(payload, list):
            # Legacy format: plain array of questions.
            items = [item for item in payload if isinstance(item, dict)]
            return folder_questionid, items, True

        if not isinstance(payload, dict):
            return folder_questionid, [], False

        raw_questionid = str(payload.get("questionid") or folder_questionid).strip() or folder_questionid
        raw_items = payload.get("questions")
        if not isinstance(raw_items, list):
            raw_items = []
        items = [item for item in raw_items if isinstance(item, dict)]
        return raw_questionid, items, False

    def _save_json(self, path: Path, payload: dict | list) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(path.suffix + ".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(path)

    def _save_question_document(
        self,
        path: Path,
        questionid: str,
        questions: list[dict[str, object]],
    ) -> None:
        payload = {
            "questionid": questionid,
            "questions": questions,
        }
        self._save_json(path, payload)

    def _canonicalize_question_item(self, item: dict[str, object]) -> dict[str, object]:
        return {
            "id": str(item.get("id", "")).strip(),
            "composer": str(item.get("composer", "")).strip(),
            "title": str(item.get("title", "")).strip(),
            "aliases": [
                str(alias).strip()
                for alias in (item.get("aliases") or [])
                if str(alias).strip()
            ],
            "youtube_url": str(item.get("youtube_url", "")).strip(),
            "cached_file_path": str(item.get("cached_file_path", "")).strip(),
        }

    def _reload_questions_payload(self) -> None:
        payload: list[dict[str, object]] = []
        file_map: dict[str, Path] = {}

        for path in sorted(self.questions_root_dir.glob("*/questions.json")):
            questionid, items, migrated_from_legacy = self._load_question_document(path)
            changed = migrated_from_legacy
            normalized_items: list[dict[str, object]] = []

            for item in items:
                normalized = self._canonicalize_question_item(item)
                if normalized != item:
                    changed = True
                question_id = normalized["id"]
                if not question_id:
                    continue
                normalized_items.append(normalized)
                file_map[question_id] = path
                payload.append({"questionid": questionid, **normalized})

            if changed:
                self._save_question_document(path, questionid, normalized_items)

        self.questions_payload = payload
        self.question_file_map = file_map

    def load_questions(self) -> list[SongQuestion]:
        self._reload_questions_payload()
        return [SongQuestion(**item) for item in self.questions_payload]

    def list_question_packs(self) -> list[tuple[str, int]]:
        self._reload_questions_payload()
        counts: dict[str, int] = {}
        for item in self.questions_payload:
            questionid = str(item.get("questionid", "")).strip()
            if not questionid:
                continue
            counts[questionid] = counts.get(questionid, 0) + 1
        return sorted(counts.items())

    def update_question_cached_file(self, question_id: str, cached_file_path: str) -> None:
        target_path = self.question_file_map.get(question_id)
        if target_path is None:
            return

        questionid, items, _ = self._load_question_document(target_path)
        updated = False
        normalized_items: list[dict[str, object]] = []
        for item in items:
            normalized = self._canonicalize_question_item(item)
            if normalized["id"] == question_id and normalized["cached_file_path"] != cached_file_path:
                normalized["cached_file_path"] = cached_file_path
                updated = True
            normalized_items.append(normalized)

        if updated:
            self._save_question_document(target_path, questionid, normalized_items)
            self._reload_questions_payload()

    def apply_guild_settings(self, session: GuildSession) -> None:
        raw = self.guild_settings.get(str(session.guild_id))
        if raw is None:
            return

        session.settings = GameSettings(
            mode=GameMode(str(raw.get("mode", GameMode.SOLO.value))),
            rounds=int(raw.get("rounds", 10)),
            answer_mode=AnswerMode(str(raw.get("answer_mode", AnswerMode.SINGLE.value))),
            answer_time_limit=int(raw.get("answer_time_limit", 40)),
            questionid=str(raw.get("questionid", "")).strip(),
        )
        if session.settings.answer_time_limit == 25:
            session.settings.answer_time_limit = 40
        session.silence_test_enabled = bool(raw.get("silence_test_enabled", True))

    def save_guild_settings(self, session: GuildSession) -> None:
        self.guild_settings[str(session.guild_id)] = {
            "mode": session.settings.mode.value,
            "rounds": session.settings.rounds,
            "answer_mode": session.settings.answer_mode.value,
            "answer_time_limit": session.settings.answer_time_limit,
            "questionid": session.settings.questionid,
            "silence_test_enabled": session.silence_test_enabled,
        }
        self._save_json(self.guild_settings_file, self.guild_settings)

    def record_completed_game(self, session: GuildSession) -> None:
        guild_key = str(session.guild_id)
        guild_bucket = self.player_stats.setdefault(guild_key, {})
        if not session.players:
            return

        high_score = max(session.scores.values(), default=0)
        winners = {
            user_id for user_id, score in session.scores.items() if score == high_score and score > 0
        }
        played_at = utc_now_iso()

        for user_id in session.players:
            user_key = str(user_id)
            stat_line = guild_bucket.setdefault(
                user_key,
                {
                    "games_played": 0,
                    "total_correct_answers": 0,
                    "wins": 0,
                    "last_played_at": None,
                },
            )
            stat_line["games_played"] = int(stat_line["games_played"]) + 1
            stat_line["total_correct_answers"] = int(stat_line["total_correct_answers"]) + int(
                session.scores.get(user_id, 0)
            )
            if user_id in winners:
                stat_line["wins"] = int(stat_line["wins"]) + 1
            stat_line["last_played_at"] = played_at

        self._save_json(self.player_stats_file, self.player_stats)

    def format_player_summary(self, guild_id: int, user_id: int) -> str | None:
        guild_bucket = self.player_stats.get(str(guild_id))
        if guild_bucket is None:
            return None

        stat_line = guild_bucket.get(str(user_id))
        if stat_line is None:
            return None

        return (
            f"플레이 {stat_line['games_played']}회 "
            f"정답 {stat_line['total_correct_answers']}개 "
            f"우승 {stat_line['wins']}회"
        )
