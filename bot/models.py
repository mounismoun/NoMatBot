from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import Enum


class GameMode(str, Enum):
    SOLO = "solo"
    SPEED = "speed"


class AnswerMode(str, Enum):
    SINGLE = "single"
    MULTI = "multi"


@dataclass(slots=True)
class SongQuestion:
    questionid: str
    id: str
    composer: str
    title: str
    aliases: list[str]
    youtube_url: str
    cached_file_path: str = ""


@dataclass(slots=True)
class GameSettings:
    mode: GameMode = GameMode.SOLO
    rounds: int = 10
    answer_mode: AnswerMode = AnswerMode.SINGLE
    answer_time_limit: int = 40
    questionid: str = ""


@dataclass(slots=True)
class RoundState:
    question: SongQuestion
    round_number: int
    started_at: float = 0.0
    answered_users: set[int] = field(default_factory=set)
    skip_voters: set[int] = field(default_factory=set)
    message_ids: list[int] = field(default_factory=list)
    wrong_answers: list[dict[str, object]] = field(default_factory=list)
    hint_text: str = ""
    hint_kind: str = ""
    hint_revealed: bool = False
    revealed: bool = False
    ending: bool = False
    reveal_reason: str = ""


@dataclass(slots=True)
class GuildSession:
    guild_id: int
    text_channel_id: int | None = None
    voice_channel_id: int | None = None
    host_user_id: int | None = None
    settings: GameSettings = field(default_factory=GameSettings)
    players: set[int] = field(default_factory=set)
    scores: dict[int, int] = field(default_factory=dict)
    asked_question_ids: set[str] = field(default_factory=set)
    current_round: RoundState | None = None
    game_running: bool = False
    pending_start: bool = False
    ready_token: str | None = None
    web_player_tokens: dict[int, str] = field(default_factory=dict)
    ready_players: set[int] = field(default_factory=set)
    ready_required_players: set[int] = field(default_factory=set)
    round_task: asyncio.Task[None] | None = None
    intro_started_at: float | None = None
    finished_at: float | None = None
    silence_test_enabled: bool = True
    stats_recorded: bool = False

    def add_player(self, user_id: int) -> None:
        self.players.add(user_id)
        self.scores.setdefault(user_id, 0)
        if self.pending_start:
            self.ready_required_players.add(user_id)

    def remove_player(self, user_id: int) -> None:
        self.players.discard(user_id)
        self.scores.pop(user_id, None)
        self.ready_players.discard(user_id)
        self.ready_required_players.discard(user_id)
        self.web_player_tokens.pop(user_id, None)
