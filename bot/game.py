from __future__ import annotations

import asyncio
import math
import random
import re
import secrets
import time
from dataclasses import dataclass

import discord

from .models import AnswerMode, GameMode, GameSettings, GuildSession, RoundState, SongQuestion
from .storage import JsonStorage


NORMALIZE_RE = re.compile(r"[^0-9a-zA-Z가-힣]+")
SKIP_REVEAL_SECONDS = 5
POST_REVEAL_DELAY_SECONDS = 3
RESULT_DISPLAY_SECONDS = 10
HINT_REVEAL_REMAINING_SECONDS = 15
CHOSEONG_TABLE = [
    "ㄱ",
    "ㄲ",
    "ㄴ",
    "ㄷ",
    "ㄸ",
    "ㄹ",
    "ㅁ",
    "ㅂ",
    "ㅃ",
    "ㅅ",
    "ㅆ",
    "ㅇ",
    "ㅈ",
    "ㅉ",
    "ㅊ",
    "ㅋ",
    "ㅌ",
    "ㅍ",
    "ㅎ",
]


def normalize_answer(value: str) -> str:
    return NORMALIZE_RE.sub("", value).lower().strip()


def is_valid_answer_input(value: str) -> bool:
    if any(char.isspace() for char in value):
        return False
    return not any("A" <= char <= "Z" for char in value)


def extract_korean_initial_hint(title: str) -> str:
    initials: list[str] = []
    for char in title:
        if "가" <= char <= "힣":
            offset = ord(char) - ord("가")
            initials.append(CHOSEONG_TABLE[offset // 588])
    return "".join(initials)


def format_mode_label(mode: GameMode) -> str:
    labels = {
        GameMode.SOLO: "개인전",
        GameMode.SPEED: "개인전",
    }
    return labels.get(mode, mode.value)


def format_answer_mode_label(answer_mode: AnswerMode) -> str:
    labels = {
        AnswerMode.SINGLE: "1인정답",
        AnswerMode.MULTI: "다인정답",
    }
    return labels.get(answer_mode, answer_mode.value)


@dataclass(slots=True)
class AnswerResult:
    accepted: bool
    reveal_now: bool = False
    skip_vote_canceled: bool = False
    already_answered: bool = False
    invalid_format: bool = False
    points_awarded: int = 0
    answered_count: int = 0
    total_players: int = 0


@dataclass(slots=True)
class SkipVoteResult:
    accepted: bool
    should_skip: bool = False
    already_voted: bool = False
    already_answered: bool = False
    votes: int = 0
    required_votes: int = 0
    eligible_voters: int = 0


@dataclass(slots=True)
class ReadyResult:
    accepted: bool
    already_ready: bool = False
    should_start: bool = False
    ready_count: int = 0
    required_count: int = 0


@dataclass(slots=True)
class LeaveResult:
    accepted: bool
    user_removed: bool = False
    session_closed: bool = False
    remaining_players: int = 0
    should_start: bool = False


class QuestionRepository:
    def __init__(self, storage: JsonStorage) -> None:
        self.storage = storage
        self._questions: list[SongQuestion] = []

    def load(self) -> None:
        self._questions = self.storage.load_questions()

    def list_question_packs(self) -> list[tuple[str, int]]:
        return self.storage.list_question_packs()

    def next_question(
        self,
        settings: GameSettings,
        asked_question_ids: set[str],
    ) -> SongQuestion | None:
        candidates = [
            question for question in self._questions if question.id not in asked_question_ids
        ]
        if settings.questionid:
            candidates = [
                question for question in candidates if question.questionid == settings.questionid
            ]
        if settings.mode == GameMode.SOLO:
            candidates = list(candidates)
        if not candidates:
            return None
        return random.choice(candidates)


class GameManager:
    def __init__(self, question_repository: QuestionRepository, storage: JsonStorage) -> None:
        self.question_repository = question_repository
        self.storage = storage
        self.sessions: dict[int, GuildSession] = {}

    def get_session(self, guild_id: int) -> GuildSession:
        session = self.sessions.get(guild_id)
        if session is None:
            session = GuildSession(guild_id=guild_id)
            self.storage.apply_guild_settings(session)
            self.sessions[guild_id] = session
        return session

    def configure(
        self,
        guild_id: int,
        *,
        mode: GameMode | None = None,
        rounds: int | None = None,
        answer_mode: AnswerMode | None = None,
        questionid: str | None = None,
    ) -> GuildSession:
        session = self.get_session(guild_id)
        if mode is not None:
            session.settings.mode = mode
        if rounds is not None:
            session.settings.rounds = rounds
        if answer_mode is not None:
            session.settings.answer_mode = answer_mode
        if questionid is not None:
            session.settings.questionid = questionid.strip()
        self.storage.save_guild_settings(session)
        return session

    def join(self, guild_id: int, user_id: int) -> GuildSession:
        session = self.get_session(guild_id)
        session.add_player(user_id)
        self.ensure_web_player_token(session, user_id)
        return session

    def leave(self, guild_id: int, user_id: int) -> LeaveResult:
        session = self.get_session(guild_id)
        if user_id not in session.players:
            return LeaveResult(accepted=False)

        if session.current_round is not None:
            session.current_round.answered_users.discard(user_id)
            session.current_round.skip_voters.discard(user_id)

        session.remove_player(user_id)
        if session.host_user_id == user_id:
            session.host_user_id = next(iter(session.players), None)

        if not session.players:
            self.close_session(guild_id)
            return LeaveResult(
                accepted=True,
                user_removed=True,
                session_closed=True,
                remaining_players=0,
            )

        should_start = bool(
            session.pending_start
            and session.players
            and session.ready_players >= session.players
        )
        return LeaveResult(
            accepted=True,
            user_removed=True,
            remaining_players=len(session.players),
            should_start=should_start,
        )

    def ensure_web_player_token(self, session: GuildSession, user_id: int) -> str:
        token = session.web_player_tokens.get(user_id)
        if token is None:
            token = secrets.token_urlsafe(12)
            session.web_player_tokens[user_id] = token
        return token

    def prepare_start_lobby(
        self,
        guild_id: int,
        *,
        text_channel_id: int,
        voice_channel_id: int | None,
        host_user_id: int,
    ) -> GuildSession:
        session = self.get_session(guild_id)
        self.cancel_round_task(session)
        session.text_channel_id = text_channel_id
        session.voice_channel_id = voice_channel_id
        session.host_user_id = host_user_id
        session.asked_question_ids.clear()
        session.current_round = None
        session.scores = {player_id: 0 for player_id in session.players}
        session.stats_recorded = False
        session.game_running = False
        session.pending_start = True
        session.finished_at = None
        session.ready_token = session.ready_token or secrets.token_urlsafe(16)
        for user_id in session.players:
            self.ensure_web_player_token(session, user_id)
        session.intro_started_at = None
        session.ready_players.clear()
        session.ready_required_players = set(session.players)
        return session

    def activate_ready_game(self, guild_id: int) -> GuildSession | None:
        session = self.get_session(guild_id)
        if not session.pending_start:
            return None
        session.pending_start = False
        session.game_running = True
        session.intro_started_at = asyncio.get_running_loop().time()
        session.ready_players.clear()
        session.ready_required_players.clear()
        return session

    def finalize_game(self, guild_id: int) -> GuildSession:
        session = self.get_session(guild_id)
        if not session.stats_recorded and session.players:
            self.storage.record_completed_game(session)
            session.stats_recorded = True
        return session

    def end_game(self, guild_id: int) -> GuildSession:
        session = self.finalize_game(guild_id)
        self.cancel_round_task(session)
        session.game_running = False
        session.pending_start = False
        session.current_round = None
        session.intro_started_at = None
        session.finished_at = time.monotonic()
        session.ready_players.clear()
        session.ready_required_players.clear()
        return session

    def reopen_ready_lobby(self, guild_id: int) -> GuildSession:
        session = self.get_session(guild_id)
        self.cancel_round_task(session)
        session.current_round = None
        session.game_running = False
        session.pending_start = True
        session.intro_started_at = None
        session.finished_at = None
        session.asked_question_ids.clear()
        session.scores = {player_id: 0 for player_id in session.players}
        session.ready_players.clear()
        session.ready_required_players = set(session.players)
        session.stats_recorded = False
        return session

    def maybe_reopen_ready_lobby(self, guild_id: int) -> GuildSession:
        session = self.get_session(guild_id)
        if session.game_running or session.pending_start or session.finished_at is None:
            return session
        if time.monotonic() - session.finished_at < RESULT_DISPLAY_SECONDS:
            return session
        return self.reopen_ready_lobby(guild_id)

    def close_session(self, guild_id: int) -> GuildSession:
        session = self.end_game(guild_id)
        session.text_channel_id = None
        session.voice_channel_id = None
        session.host_user_id = None
        session.players.clear()
        session.scores.clear()
        session.asked_question_ids.clear()
        session.ready_token = None
        session.web_player_tokens.clear()
        session.stats_recorded = False
        return session

    def stop_game(self, guild_id: int) -> GuildSession:
        return self.close_session(guild_id)

    def cancel_round_task(self, session: GuildSession) -> None:
        task = session.round_task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        session.round_task = None

    def mark_player_ready(self, guild_id: int, user_id: int) -> ReadyResult:
        session = self.get_session(guild_id)
        if not session.pending_start or user_id not in session.players:
            return ReadyResult(accepted=False)

        if user_id in session.ready_players:
            return ReadyResult(
                accepted=True,
                already_ready=True,
                ready_count=len(session.ready_players),
                required_count=len(session.players),
            )

        session.ready_players.add(user_id)
        should_start = session.ready_players >= session.players
        return ReadyResult(
            accepted=True,
            should_start=should_start,
            ready_count=len(session.ready_players),
            required_count=len(session.players),
        )

    def create_round(self, guild_id: int) -> RoundState | None:
        session = self.get_session(guild_id)
        round_number = len(session.asked_question_ids) + 1
        if round_number > session.settings.rounds:
            return None

        question = self.question_repository.next_question(
            settings=session.settings,
            asked_question_ids=session.asked_question_ids,
        )
        if question is None:
            return None

        session.asked_question_ids.add(question.id)
        session.current_round = RoundState(
            question=question,
            round_number=round_number,
            started_at=time.monotonic(),
        )
        session.intro_started_at = None
        return session.current_round

    def build_round_hint(self, round_state: RoundState) -> tuple[str, str]:
        title_hint = extract_korean_initial_hint(round_state.question.title)

        if title_hint:
            return "title", f"초성 - {title_hint}"

        composer = round_state.question.composer.strip() or "미상"
        return "composer", f"작곡가 - {composer}"

    def record_wrong_answer(self, guild_id: int, user_id: int, content: str) -> None:
        session = self.get_session(guild_id)
        round_state = session.current_round
        if round_state is None:
            return

        answer_text = content.strip()
        if not answer_text:
            return

        round_state.wrong_answers.append(
            {
                "user_id": user_id,
                "answer": answer_text,
            }
        )
        if len(round_state.wrong_answers) > 20:
            round_state.wrong_answers = round_state.wrong_answers[-20:]

    def record_chat_notice(self, guild_id: int, text: str, *, name: str = "시스템") -> None:
        session = self.get_session(guild_id)
        round_state = session.current_round
        if round_state is None:
            return

        message_text = text.strip()
        if not message_text:
            return

        round_state.wrong_answers.append(
            {
                "name": name,
                "answer": message_text,
            }
        )
        if len(round_state.wrong_answers) > 20:
            round_state.wrong_answers = round_state.wrong_answers[-20:]

    def get_accepted_answers(self, round_state: RoundState) -> set[str]:
        return {
            normalize_answer(round_state.question.title),
            *[normalize_answer(alias) for alias in round_state.question.aliases],
        }

    def is_correct_answer_text(self, round_state: RoundState, content: str) -> bool:
        normalized = normalize_answer(content)
        if not normalized:
            return False
        return normalized in self.get_accepted_answers(round_state)

    def submit_answer(self, guild_id: int, user_id: int, content: str) -> AnswerResult:
        session = self.get_session(guild_id)
        round_state = session.current_round
        if (
            not session.game_running
            or round_state is None
            or round_state.revealed
            or round_state.ending
            or user_id not in session.players
        ):
            return AnswerResult(accepted=False)

        if not is_valid_answer_input(content):
            return AnswerResult(accepted=False, invalid_format=True)

        if not self.is_correct_answer_text(round_state, content):
            return AnswerResult(accepted=False)

        if user_id in round_state.answered_users:
            return AnswerResult(accepted=False, already_answered=True)

        if round_state.hint_revealed:
            points_awarded = 1
        elif not round_state.answered_users:
            points_awarded = 3
        else:
            points_awarded = 2

        round_state.answered_users.add(user_id)
        skip_vote_canceled = user_id in round_state.skip_voters
        round_state.skip_voters.discard(user_id)
        session.scores[user_id] = session.scores.get(user_id, 0) + points_awarded

        if session.settings.answer_mode == AnswerMode.SINGLE:
            round_state.ending = True
            return AnswerResult(
                accepted=True,
                reveal_now=True,
                skip_vote_canceled=skip_vote_canceled,
                points_awarded=points_awarded,
                answered_count=1,
                total_players=len(session.players),
            )

        return AnswerResult(
            accepted=True,
            reveal_now=False,
            skip_vote_canceled=skip_vote_canceled,
            points_awarded=points_awarded,
            answered_count=len(round_state.answered_users),
            total_players=len(session.players),
        )

    def register_skip_vote(self, guild_id: int, user_id: int) -> SkipVoteResult:
        session = self.get_session(guild_id)
        round_state = session.current_round
        if (
            not session.game_running
            or round_state is None
            or round_state.revealed
            or round_state.ending
            or user_id not in session.players
        ):
            return SkipVoteResult(accepted=False)

        allow_answered_skip = self.all_players_answered(session)

        if user_id in round_state.answered_users and not allow_answered_skip:
            return SkipVoteResult(accepted=False, already_answered=True)

        if user_id in round_state.skip_voters:
            return SkipVoteResult(
                accepted=True,
                already_voted=True,
                votes=len(round_state.skip_voters),
                required_votes=self.required_skip_votes(session),
                eligible_voters=self.eligible_skip_voter_count(session),
            )

        round_state.skip_voters.add(user_id)
        votes = len(round_state.skip_voters)
        required_votes = self.required_skip_votes(session)
        eligible_voters = self.eligible_skip_voter_count(session)
        should_skip = (
            votes >= required_votes
            or (eligible_voters > 0 and votes >= eligible_voters)
            or self.all_players_answered_or_skipped(session)
        )
        if should_skip:
            round_state.ending = True

        return SkipVoteResult(
            accepted=True,
            should_skip=should_skip,
            votes=votes,
            required_votes=required_votes,
            eligible_voters=eligible_voters,
        )

    def required_skip_votes(self, session: GuildSession) -> int:
        return max(1, math.ceil(len(session.players) * 0.7))

    def eligible_skip_voter_count(self, session: GuildSession) -> int:
        round_state = session.current_round
        if round_state is None:
            return 0
        if self.all_players_answered(session):
            return len(session.players)
        return len(session.players - round_state.answered_users)

    def all_players_answered(self, session: GuildSession) -> bool:
        round_state = session.current_round
        if round_state is None or not session.players:
            return False
        return session.players <= round_state.answered_users

    def all_players_answered_or_skipped(self, session: GuildSession) -> bool:
        round_state = session.current_round
        if round_state is None or not session.players:
            return False
        resolved_users = round_state.answered_users | round_state.skip_voters
        return session.players <= resolved_users

    def format_scoreboard(self, guild: discord.Guild) -> str:
        session = self.get_session(guild.id)
        if not session.scores:
            return "아직 점수가 없습니다."

        sorted_scores = sorted(session.scores.items(), key=lambda item: (-item[1], item[0]))
        lines = ["## 현재 점수"]
        for index, (user_id, score) in enumerate(sorted_scores, start=1):
            member = guild.get_member(user_id)
            name = member.display_name if member else f"User {user_id}"
            lines.append(f"{index}. {name} - {score}점")
        return "\n".join(lines)

    def build_lobby_message(self, session: GuildSession, ready_url: str) -> str:
        return "\n".join(
            [
                "# 노래맞추기 by moun",
                "",
                f"- 모드: `{format_mode_label(session.settings.mode)}`",
                f"- 정답 방식: `{format_answer_mode_label(session.settings.answer_mode)}`",
                f"- 문제 수: `{session.settings.rounds}`문제",
                f"- 준비 인원: `{len(session.ready_players)} / {len(session.players)}`",
                "",
                "아래 버튼으로 준비 페이지를 열고 각자 준비를 눌러 주세요.",
                f"링크: {ready_url}",
            ]
        )

    def build_intro_screen(self, session: GuildSession) -> str:
        return "\n".join(
            [
                "# 노래맞추기 by moun",
                "",
                f"- 모드: `{format_mode_label(session.settings.mode)}`",
                f"- 정답 방식: `{format_answer_mode_label(session.settings.answer_mode)}`",
                f"- 문제 수: `{session.settings.rounds}`문제",
                f"- 제한 시간: `{session.settings.answer_time_limit}`초",
                "",
                "10초 후 첫 문제가 시작됩니다.",
            ]
        )

    def build_round_announcement(self, session: GuildSession, round_state: RoundState) -> str:
        return "\n".join(
            [
                f"## {round_state.round_number} / {session.settings.rounds} 문제",
                f"- 모드: `{format_mode_label(session.settings.mode)}`",
                f"- 정답 방식: `{format_answer_mode_label(session.settings.answer_mode)}`",
                f"- 참가 인원: `{len(session.players)}명`",
                f"- 제한 시간: `{session.settings.answer_time_limit}초`",
                "",
                "채팅이나 웹페이지에서 정답을 입력해 주세요.",
            ]
        )

    def build_reveal_message(
        self,
        guild: discord.Guild,
        session: GuildSession,
        *,
        prefix: str,
    ) -> str:
        round_state = session.current_round
        if round_state is None:
            return prefix

        question = round_state.question
        answered_names = self.format_answered_names(guild, round_state.answered_users)
        lines = [
            prefix,
            f"정답: **{question.title}**",
            f"작곡가: **{question.composer or '미등록'}**",
        ]
        if answered_names:
            lines.append(f"정답자: {answered_names}")
        else:
            lines.append("정답자: 없음")
        return "\n".join(lines)

    def build_result_screen(self, guild: discord.Guild) -> str:
        scoreboard = self.format_scoreboard(guild)
        return "\n".join(
            [
                "# 게임 종료",
                "",
                scoreboard,
            ]
        )

    def format_answered_names(self, guild: discord.Guild, answered_users: set[int]) -> str:
        if not answered_users:
            return ""
        names = []
        for user_id in sorted(answered_users):
            member = guild.get_member(user_id)
            names.append(member.display_name if member else f"User {user_id}")
        return ", ".join(names)

    async def reveal_round_hint(
        self,
        bot: discord.Client,
        guild_id: int,
        *,
        round_number: int,
    ) -> None:
        session = self.get_session(guild_id)
        round_state = session.current_round
        if (
            not session.game_running
            or round_state is None
            or round_state.round_number != round_number
            or round_state.revealed
            or round_state.ending
            or round_state.hint_revealed
        ):
            return

        hint_kind, hint_text = self.build_round_hint(round_state)
        round_state.hint_kind = hint_kind
        round_state.hint_text = hint_text
        round_state.hint_revealed = True

        channel = bot.get_channel(session.text_channel_id) if session.text_channel_id else None
        if isinstance(channel, discord.TextChannel):
            hint_message = await channel.send(hint_text)
            if hasattr(bot, "record_round_message"):
                bot.record_round_message(session, hint_message)

    async def run_round_timer(
        self,
        bot: discord.Client,
        guild_id: int,
        *,
        round_number: int,
    ) -> None:
        session = self.get_session(guild_id)
        hint_delay = max(0, session.settings.answer_time_limit - HINT_REVEAL_REMAINING_SECONDS)
        if hint_delay > 0:
            await asyncio.sleep(hint_delay)
            await self.reveal_round_hint(bot, guild_id, round_number=round_number)
            await asyncio.sleep(HINT_REVEAL_REMAINING_SECONDS)
        else:
            await self.reveal_round_hint(bot, guild_id, round_number=round_number)
            await asyncio.sleep(session.settings.answer_time_limit)

        session = self.get_session(guild_id)
        if not session.game_running or session.current_round is None:
            return
        if session.current_round.round_number != round_number:
            return
        if session.current_round.revealed or session.current_round.ending:
            return

        session.current_round.ending = True
        session.current_round.reveal_reason = "시간 종료. 정답을 공개합니다."
        guild = bot.get_guild(guild_id)
        if guild is None:
            return

        reveal_text = self.build_reveal_message(
            guild,
            session,
            prefix="시간 종료. 정답을 공개합니다.",
        )
        await self.reveal_current_round(
            bot,
            guild_id,
            reveal_text=reveal_text,
            linger_seconds=POST_REVEAL_DELAY_SECONDS,
            keep_audio_during_linger=True,
        )

    async def reveal_current_round(
        self,
        bot: discord.Client,
        guild_id: int,
        *,
        reveal_text: str,
        linger_seconds: int,
        keep_audio_during_linger: bool,
    ) -> None:
        session = self.get_session(guild_id)
        round_state = session.current_round
        if round_state is None or round_state.revealed:
            return

        round_state.revealed = True
        self.cancel_round_task(session)

        channel = bot.get_channel(session.text_channel_id) if session.text_channel_id else None
        if isinstance(channel, discord.TextChannel):
            reveal_message = await channel.send(reveal_text)
            if hasattr(bot, "record_round_message"):
                bot.record_round_message(session, reveal_message)

        if not keep_audio_during_linger:
            await bot.stop_round_audio(guild_id)

        if linger_seconds > 0:
            await asyncio.sleep(linger_seconds)

        await bot.stop_round_audio(guild_id)
        round_message_ids = list(round_state.message_ids)
        round_state.message_ids.clear()
        if hasattr(bot, "cleanup_round_messages_async") and round_message_ids:
            await bot.cleanup_round_messages_async(
                session.text_channel_id,
                round_message_ids,
            )
        await self.advance_or_finish(bot, guild_id)

    async def advance_or_finish(self, bot: discord.Client, guild_id: int) -> None:
        session = self.get_session(guild_id)
        if not session.game_running:
            return

        channel = bot.get_channel(session.text_channel_id) if session.text_channel_id else None
        if not isinstance(channel, discord.TextChannel):
            return

        next_round = self.create_round(guild_id)
        if next_round is None:
            self.end_game(guild_id)
            await bot.stop_round_audio(guild_id)
            await channel.send(self.build_result_screen(channel.guild))
            return

        announcement = self.build_round_announcement(session, next_round)
        if hasattr(bot, "send_round_message"):
            await bot.send_round_message(channel, session, announcement)
        else:
            await channel.send(announcement)
        if hasattr(bot, "play_round_audio"):
            await bot.play_round_audio(guild_id, next_round.question)

        task = asyncio.create_task(
            self.run_round_timer(bot, guild_id, round_number=next_round.round_number),
            name=f"guild-{guild_id}-round-{next_round.round_number}",
        )
        session.round_task = task
