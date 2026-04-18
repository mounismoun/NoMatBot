from __future__ import annotations

import asyncio
import logging
import math
import sys
import time
from pathlib import Path

import discord
from discord import app_commands

try:
    from .config import (
        ASSETS_DIR,
        GUILD_SETTINGS_FILE,
        PLAYER_STATS_FILE,
        QUESTIONS_ROOT_DIR,
        get_web_base_url,
        get_web_host,
        get_web_port,
        is_web_base_url_explicit,
        load_token,
    )
    from .downloader import AudioCacheManager
    from .game import (
        SKIP_REVEAL_SECONDS,
        POST_REVEAL_DELAY_SECONDS,
        RESULT_DISPLAY_SECONDS,
        AnswerResult,
        GameManager,
        QuestionRepository,
        SkipVoteResult,
        format_answer_mode_label,
        format_mode_label,
    )
    from .models import AnswerMode, GuildSession, SongQuestion
    from .ready_web import ReadyWebConfig, ReadyWebServer
    from .storage import JsonStorage
    from .voice import QUIZ_CLIP_SECONDS, build_quiz_audio_source
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from bot.config import (
        ASSETS_DIR,
        GUILD_SETTINGS_FILE,
        PLAYER_STATS_FILE,
        QUESTIONS_ROOT_DIR,
        get_web_base_url,
        get_web_host,
        get_web_port,
        is_web_base_url_explicit,
        load_token,
    )
    from bot.downloader import AudioCacheManager
    from bot.game import (
        SKIP_REVEAL_SECONDS,
        POST_REVEAL_DELAY_SECONDS,
        RESULT_DISPLAY_SECONDS,
        AnswerResult,
        GameManager,
        QuestionRepository,
        SkipVoteResult,
        format_answer_mode_label,
        format_mode_label,
    )
    from bot.models import AnswerMode, GuildSession, SongQuestion
    from bot.ready_web import ReadyWebConfig, ReadyWebServer
    from bot.storage import JsonStorage
    from bot.voice import QUIZ_CLIP_SECONDS, build_quiz_audio_source


logging.basicConfig(level=logging.INFO)

ALL_QUESTION_PACKS_VALUE = "__all__"


async def ensure_voice_connection(
    guild: discord.Guild,
    voice_channel: discord.VoiceChannel,
) -> discord.VoiceClient:
    voice_client = guild.voice_client
    if voice_client is None:
        return await voice_channel.connect()
    if voice_client.channel != voice_channel:
        await voice_client.move_to(voice_channel)
    return voice_client


class ReadyLinkView(discord.ui.View):
    def __init__(self, external_url: str, local_url: str) -> None:
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label="게임페이지", url=external_url))
        if local_url != external_url:
            self.add_item(discord.ui.Button(label="moun", url=local_url))


class SettingsView(discord.ui.View):
    def __init__(self, bot: "NoMatBot", guild_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.guild_id = guild_id
        self._add_question_pack_select()

    def _add_question_pack_select(self) -> None:
        session = self.bot.game_manager.get_session(self.guild_id)
        current_questionid = session.settings.questionid
        pack_options = [
            discord.SelectOption(
                label="전체",
                value=ALL_QUESTION_PACKS_VALUE,
                description="모든 questionid에서 문제를 출제합니다.",
                default=not current_questionid,
            )
        ]
        for questionid, count in self.bot.game_manager.question_repository.list_question_packs():
            pack_options.append(
                discord.SelectOption(
                    label=questionid,
                    value=questionid,
                    description=f"{count}문제",
                    default=questionid == current_questionid,
                )
            )

        select = discord.ui.Select(
            placeholder="문제팩(questionid) 선택",
            custom_id="settings_question_pack",
            options=pack_options[:25],
        )
        select.callback = self.question_pack_select
        self.add_item(select)

    async def question_pack_select(self, interaction: discord.Interaction) -> None:
        select = interaction.data or {}
        values = select.get("values") or []
        raw_value = values[0] if values else ALL_QUESTION_PACKS_VALUE
        questionid = "" if raw_value == ALL_QUESTION_PACKS_VALUE else raw_value
        session = self.bot.game_manager.configure(self.guild_id, questionid=questionid)
        selected_label = "전체" if not session.settings.questionid else session.settings.questionid
        await interaction.response.send_message(
            f"문제팩을 `{selected_label}`으로 변경했습니다.",
            ephemeral=True,
        )

    @discord.ui.select(
        placeholder="정답 방식 선택",
        custom_id="settings_answer_mode",
        options=[
            discord.SelectOption(label="1인정답", value=AnswerMode.SINGLE.value),
            discord.SelectOption(label="다인정답", value=AnswerMode.MULTI.value),
        ],
    )
    async def answer_mode_select(
        self,
        interaction: discord.Interaction,
        select: discord.ui.Select,
    ) -> None:
        session = self.bot.game_manager.configure(
            self.guild_id,
            answer_mode=AnswerMode(select.values[0]),
        )
        await interaction.response.send_message(
            f"정답 방식을 `{format_answer_mode_label(session.settings.answer_mode)}`으로 변경했습니다.",
            ephemeral=True,
        )

    @discord.ui.select(
        placeholder="문제 수 선택",
        custom_id="settings_rounds",
        options=[
            discord.SelectOption(label="5문제", value="5"),
            discord.SelectOption(label="10문제", value="10"),
            discord.SelectOption(label="15문제", value="15"),
            discord.SelectOption(label="20문제", value="20"),
            discord.SelectOption(label="30문제", value="30"),
            discord.SelectOption(label="40문제", value="40"),
            discord.SelectOption(label="50문제", value="50"),
            discord.SelectOption(label="60문제", value="60"),
            discord.SelectOption(label="70문제", value="70"),
            discord.SelectOption(label="80문제", value="80"),
            discord.SelectOption(label="90문제", value="90"),
            discord.SelectOption(label="100문제", value="100"),
        ],
    )
    async def rounds_select(
        self,
        interaction: discord.Interaction,
        select: discord.ui.Select,
    ) -> None:
        session = self.bot.game_manager.configure(self.guild_id, rounds=int(select.values[0]))
        await interaction.response.send_message(
            f"문제 수를 `{session.settings.rounds}`으로 변경했습니다.",
            ephemeral=True,
        )


class NoMatBot(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.guilds = True
        intents.members = True
        super().__init__(intents=intents)

        self.tree = app_commands.CommandTree(self)
        self.storage = JsonStorage(GUILD_SETTINGS_FILE, PLAYER_STATS_FILE, QUESTIONS_ROOT_DIR)
        self.audio_cache_manager = AudioCacheManager(
            ASSETS_DIR,
            on_cached=self.storage.update_question_cached_file,
        )

        repository = QuestionRepository(self.storage)
        repository.load()
        self.audio_cache_manager.prepare_questions(repository._questions)
        self.game_manager = GameManager(repository, self.storage)
        self.ready_web = ReadyWebServer(
            self,
            ReadyWebConfig(
                host=get_web_host(),
                port=get_web_port(),
                base_url=get_web_base_url(),
                base_url_explicit=is_web_base_url_explicit(),
            ),
        )

    async def setup_hook(self) -> None:
        await self.ready_web.start()
        await self.tree.sync()

    async def close(self) -> None:
        await self.ready_web.stop()
        await super().close()

    async def on_ready(self) -> None:
        logging.info("Logged in as %s (%s)", self.user, self.user.id if self.user else "unknown")
        logging.info("Ready web lobby listening at %s", self.ready_web.config.base_url)

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        session = self.game_manager.get_session(message.guild.id)
        if (
            not session.game_running
            or session.text_channel_id != message.channel.id
            or session.current_round is None
        ):
            return

        session.current_round.message_ids.append(message.id)

        if message.author.id in session.current_round.answered_users:
            if not self.game_manager.is_correct_answer_text(session.current_round, message.content):
                self.game_manager.record_wrong_answer(
                    message.guild.id,
                    message.author.id,
                    message.content,
                )
            return

        result = self.game_manager.submit_answer(
            message.guild.id,
            message.author.id,
            message.content,
        )
        if not result.accepted:
            return

        await self.apply_answer_result(
            guild=message.guild,
            session=session,
            user_id=message.author.id,
            display_name=message.author.display_name,
            result=result,
        )

    def record_round_message(self, session: GuildSession, message: discord.Message | None) -> None:
        if message is None or session.current_round is None:
            return
        session.current_round.message_ids.append(message.id)

    async def send_round_message(
        self,
        channel: discord.TextChannel,
        session: GuildSession,
        content: str,
    ) -> discord.Message:
        message = await channel.send(content)
        self.record_round_message(session, message)
        return message

    async def cleanup_round_messages(self, guild_id: int) -> None:
        session = self.game_manager.maybe_reopen_ready_lobby(guild_id)
        round_state = session.current_round
        if round_state is None or not round_state.message_ids:
            return

        channel = self.get_channel(session.text_channel_id) if session.text_channel_id else None
        if not isinstance(channel, discord.TextChannel):
            round_state.message_ids.clear()
            return

        unique_ids: list[int] = []
        seen: set[int] = set()
        for message_id in round_state.message_ids:
            if message_id in seen:
                continue
            seen.add(message_id)
            unique_ids.append(message_id)

        round_state.message_ids.clear()
        messages: list[discord.Message] = []
        for message_id in unique_ids:
            try:
                messages.append(await channel.fetch_message(message_id))
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                continue

        if not messages:
            return

        if len(messages) == 1:
            try:
                await messages[0].delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return
            return

        try:
            await channel.delete_messages(messages)
        except (discord.Forbidden, discord.HTTPException):
            for message in messages:
                try:
                    await message.delete()
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    continue

    async def cleanup_round_messages_async(
        self,
        text_channel_id: int | None,
        message_ids: list[int],
    ) -> None:
        if not message_ids or text_channel_id is None:
            return

        channel = self.get_channel(text_channel_id)
        if not isinstance(channel, discord.TextChannel):
            return

        unique_ids: list[int] = []
        seen: set[int] = set()
        for message_id in message_ids:
            if message_id in seen:
                continue
            seen.add(message_id)
            unique_ids.append(message_id)

        async def _delete_messages() -> None:
            messages: list[discord.Message] = []
            for message_id in unique_ids:
                try:
                    messages.append(await channel.fetch_message(message_id))
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    continue

            if not messages:
                return

            if len(messages) == 1:
                try:
                    await messages[0].delete()
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    return
                return

            try:
                await channel.delete_messages(messages)
            except (discord.Forbidden, discord.HTTPException):
                for message in messages:
                    try:
                        await message.delete()
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        continue

        asyncio.create_task(
            _delete_messages(),
            name=f"cleanup-messages-{text_channel_id}",
        )

    def build_ready_url(self, guild_id: int, token: str) -> str:
        return f"{self.ready_web.config.base_url}/ready/{guild_id}/{token}"

    def build_player_ready_url(self, guild_id: int, session_token: str, player_token: str) -> str:
        return f"{self.ready_web.config.base_url}/ready/{guild_id}/{session_token}/{player_token}"

    def build_local_player_ready_url(
        self,
        guild_id: int,
        session_token: str,
        player_token: str,
    ) -> str:
        return (
            f"http://127.0.0.1:{self.ready_web.config.port}/ready/"
            f"{guild_id}/{session_token}/{player_token}"
        )

    def get_member_display_name(self, guild_id: int, user_id: int) -> str:
        guild = self.get_guild(guild_id)
        if guild is None:
            return f"User {user_id}"
        member = guild.get_member(user_id)
        return member.display_name if member else f"User {user_id}"

    def get_web_page_payload(
        self,
        guild_id: int,
        token: str,
        player_token: str,
    ) -> dict[str, object] | None:
        session = self.game_manager.maybe_reopen_ready_lobby(guild_id)
        if session.ready_token != token:
            return None

        guild = self.get_guild(guild_id)
        if guild is None:
            return None

        selected_id = None
        for user_id, issued_token in session.web_player_tokens.items():
            if issued_token == player_token:
                selected_id = user_id
                break
        if selected_id is None or selected_id not in session.players:
            return None

        players = []
        for user_id in sorted(session.players):
            member = guild.get_member(user_id)
            name = member.display_name if member else f"User {user_id}"
            current_round = session.current_round
            players.append(
                {
                    "id": user_id,
                    "name": name,
                    "selected": user_id == selected_id,
                    "ready": user_id in session.ready_players,
                    "answered": bool(current_round and user_id in current_round.answered_users),
                    "skip_voted": bool(current_round and user_id in current_round.skip_voters),
                }
            )

        scoreboard_lines = []
        sorted_scores = sorted(session.scores.items(), key=lambda item: (-item[1], item[0]))
        for index, (user_id, score) in enumerate(sorted_scores, start=1):
            scoreboard_lines.append(f"{index}. {self.get_member_display_name(guild_id, user_id)} - {score}점")
        if not scoreboard_lines:
            scoreboard_lines.append("점수 없음")

        payload: dict[str, object] = {
            "mode_label": format_mode_label(session.settings.mode),
            "answer_mode_label": format_answer_mode_label(session.settings.answer_mode),
            "rounds": session.settings.rounds,
            "players": players,
            "scoreboard_lines": scoreboard_lines,
            "auto_refresh": True,
            "selected_player_name": self.get_member_display_name(guild_id, selected_id),
        }

        if session.pending_start:
            payload.update(
                {
                    "phase": "lobby",
                    "phase_label": "준비 대기",
                }
            )
            return payload

        if session.game_running and session.current_round is None:
            payload.update(
                {
                    "phase": "starting",
                    "phase_label": "시작 연출 중",
                }
            )
            return payload

        if session.game_running and session.current_round is not None:
            round_state = session.current_round
            remaining_seconds = max(
                0,
                int(math.ceil(session.settings.answer_time_limit - (time.monotonic() - round_state.started_at))),
            )
            payload.update(
                {
                    "phase": "playing",
                    "phase_label": f"{round_state.round_number}번 문제 진행 중",
                    "question_label": f"{round_state.round_number} / {session.settings.rounds} 문제",
                    "answered_count": len(round_state.answered_users),
                    "total_players": len(session.players),
                    "skip_votes": len(round_state.skip_voters),
                    "skip_required": self.game_manager.required_skip_votes(session),
                    "time_remaining": remaining_seconds,
                    "player_state": self.describe_player_state(selected_id, session),
                    "revealed_answer": (
                        round_state.question.title if round_state.revealed else None
                    ),
                }
            )
            return payload

        payload.update(
            {
                "phase": "finished",
                "phase_label": "게임 종료",
                "auto_refresh": False,
                "last_answer": None,
                "result_remaining": (
                    max(0, RESULT_DISPLAY_SECONDS - int(time.monotonic() - session.finished_at))
                    if session.finished_at is not None
                    else 0
                ),
            }
        )
        return payload

    def get_live_web_page_payload(
        self,
        guild_id: int,
        token: str,
        player_token: str,
    ) -> dict[str, object] | None:
        session = self.game_manager.maybe_reopen_ready_lobby(guild_id)
        if session.ready_token != token:
            return None

        guild = self.get_guild(guild_id)
        if guild is None:
            return None

        selected_id = self.resolve_player_token(guild_id, token, player_token)
        if selected_id is None:
            return None

        current_round = session.current_round
        players = []
        for user_id in sorted(session.players):
            member = guild.get_member(user_id)
            name = member.display_name if member else f"User {user_id}"
            players.append(
                {
                    "id": user_id,
                    "name": name,
                    "ready": user_id in session.ready_players,
                    "answered": bool(current_round and user_id in current_round.answered_users),
                    "skip_voted": bool(current_round and user_id in current_round.skip_voters),
                }
            )

        scoreboard_lines = []
        sorted_scores = sorted(session.scores.items(), key=lambda item: (-item[1], item[0]))
        for index, (user_id, score) in enumerate(sorted_scores, start=1):
            scoreboard_lines.append(
                f"{index}. {self.get_member_display_name(guild_id, user_id)} - {score}점"
            )
        if not scoreboard_lines:
            scoreboard_lines.append("점수 없음")

        payload: dict[str, object] = {
            "mode_label": format_mode_label(session.settings.mode),
            "answer_mode_label": format_answer_mode_label(session.settings.answer_mode),
            "rounds": session.settings.rounds,
            "players": players,
            "scoreboard_lines": scoreboard_lines,
            "selected_player_name": self.get_member_display_name(guild_id, selected_id),
            "is_host": selected_id == session.host_user_id,
            "poll_interval_ms": 1000,
            "answer_rule_text": "정답 규칙: 한글, 영어 모두 띄어쓰기 없이 입력하고 영어는 소문자만 인정됩니다.",
        }

        if session.pending_start:
            payload.update({"phase": "lobby", "phase_label": "준비 대기"})
            return payload

        if session.game_running and session.current_round is None:
            elapsed = 0.0
            if session.intro_started_at is not None:
                elapsed = max(0.0, time.monotonic() - session.intro_started_at)

            if elapsed < 10:
                payload.update(
                    {
                        "phase": "intro",
                        "phase_label": "시작 연출",
                        "intro_title": "노래맞추기 by moun",
                        "intro_lines": [
                            f"모드: {format_mode_label(session.settings.mode)}",
                            f"정답 방식: {format_answer_mode_label(session.settings.answer_mode)}",
                            f"문제 수: {session.settings.rounds}",
                        ],
                        "intro_remaining": max(0, 10 - int(elapsed)),
                    }
                )
                return payload

            payload.update(
                {
                    "phase": "countdown",
                    "phase_label": "카운트다운",
                    "countdown_value": max(1, 3 - int(elapsed - 10)),
                }
            )
            return payload

        if session.game_running and session.current_round is not None:
            round_state = session.current_round
            remaining_seconds = max(
                0,
                int(math.ceil(session.settings.answer_time_limit - (time.monotonic() - round_state.started_at))),
            )
            payload.update(
                {
                    "phase": "revealing" if round_state.revealed else "playing",
                    "phase_label": (
                        "정답 공개 중"
                        if round_state.revealed
                        else f"{round_state.round_number}번 문제 진행 중"
                    ),
                    "question_label": f"{round_state.round_number} / {session.settings.rounds} 문제",
                    "answered_count": len(round_state.answered_users),
                    "total_players": len(session.players),
                    "skip_votes": len(round_state.skip_voters),
                    "skip_required": self.game_manager.required_skip_votes(session),
                    "time_remaining": remaining_seconds,
                    "player_state": self.describe_player_state(selected_id, session),
                    "hint_text": round_state.hint_text,
                    "hint_kind": round_state.hint_kind,
                    "revealed_answer": round_state.question.title if round_state.revealed else "",
                    "revealed_composer": round_state.question.composer if round_state.revealed else "",
                    "revealed_answered_names": (
                        self.game_manager.format_answered_names(guild, round_state.answered_users)
                        if round_state.revealed
                        else ""
                    ),
                    "reveal_reason": round_state.reveal_reason if round_state.revealed else "",
                    "wrong_answers": self.build_wrong_answer_entries(guild, session),
                }
            )
            return payload

        payload.update({"phase": "finished", "phase_label": "게임 종료"})
        return payload

    def describe_player_state(self, user_id: int | None, session: GuildSession) -> str:
        if user_id is None or session.current_round is None:
            return "플레이어 미선택"
        round_state = session.current_round
        if user_id in round_state.answered_users:
            return "이번 문제 정답 처리 완료"
        if user_id in round_state.skip_voters:
            return "스킵 투표 완료"
        return "답변 가능"

    def build_wrong_answer_entries(
        self,
        guild: discord.Guild,
        session: GuildSession,
    ) -> list[dict[str, str]]:
        round_state = session.current_round
        if round_state is None:
            return []

        entries: list[dict[str, str]] = []
        for item in round_state.wrong_answers:
            answer = str(item.get("answer", "")).strip()
            if not answer:
                continue
            if "name" in item:
                entries.append(
                    {
                        "name": str(item.get("name", "")).strip() or "시스템",
                        "answer": answer,
                    }
                )
                continue
            user_id = int(item.get("user_id", 0))
            entries.append(
                {
                    "name": self.get_member_display_name(guild.id, user_id),
                    "answer": answer,
                }
            )
        return entries[-12:]

    def get_clean_web_page_payload(
        self,
        guild_id: int,
        token: str,
        player_token: str,
    ) -> dict[str, object] | None:
        session = self.game_manager.get_session(guild_id)
        if session.ready_token != token:
            return None

        guild = self.get_guild(guild_id)
        if guild is None:
            return None

        selected_id = self.resolve_player_token(guild_id, token, player_token)
        if selected_id is None:
            return None

        current_round = session.current_round
        players = []
        for user_id in sorted(session.players):
            member = guild.get_member(user_id)
            name = member.display_name if member else f"User {user_id}"
            players.append(
                {
                    "id": user_id,
                    "name": name,
                    "ready": user_id in session.ready_players,
                    "answered": bool(current_round and user_id in current_round.answered_users),
                    "skip_voted": bool(current_round and user_id in current_round.skip_voters),
                }
            )

        sorted_scores = sorted(session.scores.items(), key=lambda item: (-item[1], item[0]))
        scoreboard_lines = [
            f"{index}. {self.get_member_display_name(guild_id, user_id)} - {score}점"
            for index, (user_id, score) in enumerate(sorted_scores, start=1)
        ]
        if not scoreboard_lines:
            scoreboard_lines.append("점수 없음")

        payload: dict[str, object] = {
            "mode_label": format_mode_label(session.settings.mode),
            "answer_mode_label": format_answer_mode_label(session.settings.answer_mode),
            "rounds": session.settings.rounds,
            "players": players,
            "scoreboard_lines": scoreboard_lines,
            "selected_player_name": self.get_member_display_name(guild_id, selected_id),
            "is_host": selected_id == session.host_user_id,
            "poll_interval_ms": 1000,
            "answer_rule_text": "정답 규칙: 한글, 영어 모두 띄어쓰기 없이 입력하고 영어는 소문자만 인정됩니다.",
        }

        if session.pending_start:
            payload.update({"phase": "lobby", "phase_label": "준비 대기"})
            return payload

        if session.game_running and session.current_round is None:
            elapsed = 0.0
            if session.intro_started_at is not None:
                elapsed = max(0.0, time.monotonic() - session.intro_started_at)

            if elapsed < 10:
                payload.update(
                    {
                        "phase": "intro",
                        "phase_label": "시작 연출",
                        "intro_title": "노래맞추기 by moun",
                        "intro_lines": [
                            f"모드: {format_mode_label(session.settings.mode)}",
                            f"정답 방식: {format_answer_mode_label(session.settings.answer_mode)}",
                            f"문제 수: {session.settings.rounds}",
                        ],
                        "intro_remaining": max(0, 10 - int(elapsed)),
                    }
                )
                return payload

            payload.update(
                {
                    "phase": "countdown",
                    "phase_label": "카운트다운",
                    "countdown_value": max(1, 3 - int(elapsed - 10)),
                }
            )
            return payload

        if session.game_running and session.current_round is not None:
            round_state = session.current_round
            remaining_seconds = max(
                0,
                int(math.ceil(session.settings.answer_time_limit - (time.monotonic() - round_state.started_at))),
            )
            payload.update(
                {
                    "phase": "revealing" if round_state.revealed else "playing",
                    "phase_label": (
                        "정답 공개 중"
                        if round_state.revealed
                        else f"{round_state.round_number}번 문제 진행 중"
                    ),
                    "question_label": f"{round_state.round_number} / {session.settings.rounds} 문제",
                    "answered_count": len(round_state.answered_users),
                    "total_players": len(session.players),
                    "skip_votes": len(round_state.skip_voters),
                    "skip_required": self.game_manager.required_skip_votes(session),
                    "time_remaining": remaining_seconds,
                    "player_state": self.describe_player_state(selected_id, session),
                    "hint_text": round_state.hint_text,
                    "hint_kind": round_state.hint_kind,
                    "revealed_answer": round_state.question.title if round_state.revealed else "",
                    "revealed_composer": round_state.question.composer if round_state.revealed else "",
                    "revealed_answered_names": (
                        self.game_manager.format_answered_names(guild, round_state.answered_users)
                        if round_state.revealed
                        else ""
                    ),
                    "reveal_reason": round_state.reveal_reason if round_state.revealed else "",
                    "wrong_answers": self.build_wrong_answer_entries(guild, session),
                }
            )
            return payload

        payload.update({"phase": "finished", "phase_label": "게임 종료"})
        return payload

    def get_web_ui_payload(
        self,
        guild_id: int,
        token: str,
        player_token: str,
    ) -> dict[str, object] | None:
        session = self.game_manager.maybe_reopen_ready_lobby(guild_id)
        if session.ready_token != token:
            return None

        guild = self.get_guild(guild_id)
        if guild is None:
            return None

        selected_id = self.resolve_player_token(guild_id, token, player_token)
        if selected_id is None:
            return None

        current_round = session.current_round
        players = []
        for user_id in sorted(session.players):
            member = guild.get_member(user_id)
            name = member.display_name if member else f"User {user_id}"
            players.append(
                {
                    "id": user_id,
                    "name": name,
                    "ready": user_id in session.ready_players,
                    "answered": bool(current_round and user_id in current_round.answered_users),
                    "skip_voted": bool(current_round and user_id in current_round.skip_voters),
                }
            )

        sorted_scores = sorted(session.scores.items(), key=lambda item: (-item[1], item[0]))
        scoreboard_lines = [
            f"{index}. {self.get_member_display_name(guild_id, user_id)} - {score}점"
            for index, (user_id, score) in enumerate(sorted_scores, start=1)
        ]
        if not scoreboard_lines:
            scoreboard_lines.append("점수 없음")

        payload: dict[str, object] = {
            "mode_label": format_mode_label(session.settings.mode),
            "answer_mode_label": format_answer_mode_label(session.settings.answer_mode),
            "rounds": session.settings.rounds,
            "players": players,
            "scoreboard_lines": scoreboard_lines,
            "selected_player_name": self.get_member_display_name(guild_id, selected_id),
            "is_host": selected_id == session.host_user_id,
            "poll_interval_ms": 1000,
            "answer_rule_text": "정답 규칙: 한글, 영어 모두 띄어쓰기 없이 입력하고 영어는 소문자만 인정됩니다.",
        }

        if session.pending_start:
            payload.update({"phase": "lobby", "phase_label": "준비 대기"})
            return payload

        if session.game_running and session.current_round is None:
            elapsed = 0.0
            if session.intro_started_at is not None:
                elapsed = max(0.0, time.monotonic() - session.intro_started_at)

            if elapsed < 10:
                payload.update(
                    {
                        "phase": "intro",
                        "phase_label": "시작 연출",
                        "intro_title": "노래맞추기 by moun",
                        "intro_lines": [
                            f"모드: {format_mode_label(session.settings.mode)}",
                            f"정답 방식: {format_answer_mode_label(session.settings.answer_mode)}",
                            f"문제 수: {session.settings.rounds}",
                        ],
                        "intro_remaining": max(0, 10 - int(elapsed)),
                    }
                )
                return payload

            payload.update(
                {
                    "phase": "countdown",
                    "phase_label": "카운트다운",
                    "countdown_value": max(1, 3 - int(elapsed - 10)),
                }
            )
            return payload

        if session.game_running and session.current_round is not None:
            round_state = session.current_round
            remaining_seconds = max(
                0,
                int(math.ceil(session.settings.answer_time_limit - (time.monotonic() - round_state.started_at))),
            )
            payload.update(
                {
                    "phase": "revealing" if round_state.revealed else "playing",
                    "phase_label": (
                        "정답 공개 중"
                        if round_state.revealed
                        else f"{round_state.round_number}번 문제 진행 중"
                    ),
                    "question_label": f"{round_state.round_number} / {session.settings.rounds} 문제",
                    "answered_count": len(round_state.answered_users),
                    "total_players": len(session.players),
                    "skip_votes": len(round_state.skip_voters),
                    "skip_required": self.game_manager.required_skip_votes(session),
                    "time_remaining": remaining_seconds,
                    "player_state": self.describe_player_state(selected_id, session),
                    "hint_text": round_state.hint_text,
                    "hint_kind": round_state.hint_kind,
                    "revealed_answer": round_state.question.title if round_state.revealed else "",
                    "revealed_composer": round_state.question.composer if round_state.revealed else "",
                    "revealed_answered_names": (
                        self.game_manager.format_answered_names(guild, round_state.answered_users)
                        if round_state.revealed
                        else ""
                    ),
                    "reveal_reason": round_state.reveal_reason if round_state.revealed else "",
                    "wrong_answers": self.build_wrong_answer_entries(guild, session),
                }
            )
            return payload

        payload.update(
            {
                "phase": "finished",
                "phase_label": "게임 종료",
                "result_title": "게임 종료",
                "result_subtitle": "최종 결과입니다.",
            }
        )
        if payload.get("phase") == "finished":
            payload["result_remaining"] = (
                max(0, RESULT_DISPLAY_SECONDS - int(time.monotonic() - session.finished_at))
                if session.finished_at is not None
                else 0
            )
        return payload

    def resolve_player_token(self, guild_id: int, session_token: str, player_token: str) -> int | None:
        session = self.game_manager.get_session(guild_id)
        if session.ready_token != session_token:
            return None
        for user_id, issued_token in session.web_player_tokens.items():
            if issued_token == player_token and user_id in session.players:
                return user_id
        return None

    def build_personal_link_view(self, guild_id: int, user_id: int) -> ReadyLinkView | None:
        session = self.game_manager.get_session(guild_id)
        if not session.ready_token:
            return None
        player_token = self.game_manager.ensure_web_player_token(session, user_id)
        return ReadyLinkView(
            self.build_player_ready_url(guild_id, session.ready_token, player_token),
            self.build_local_player_ready_url(guild_id, session.ready_token, player_token),
        )

    async def handle_ready_web_submit(self, guild_id: int, token: str, player_token: str) -> str:
        self.game_manager.maybe_reopen_ready_lobby(guild_id)
        user_id = self.resolve_player_token(guild_id, token, player_token)
        if user_id is None:
            return "세션이 만료되었습니다."
        session = self.game_manager.get_session(guild_id)

        result = self.game_manager.mark_player_ready(guild_id, user_id)
        if not result.accepted:
            return "현재 준비할 수 없는 상태입니다."

        channel = self.get_channel(session.text_channel_id) if session.text_channel_id else None
        if isinstance(channel, discord.TextChannel) and not result.already_ready:
            await channel.send(
                f"`{self.get_member_display_name(guild_id, user_id)}` 준비 완료. "
                f"현재 `{result.ready_count}/{result.required_count}`"
            )

        if result.should_start:
            asyncio.create_task(self.begin_game_after_ready(guild_id))
            return "모든 참가자가 준비를 마쳤습니다. 곧 게임이 시작됩니다."
        if result.already_ready:
            return "이미 준비 완료 상태입니다."
        return "준비 완료."

    async def handle_web_answer_submit(self, guild_id: int, token: str, player_token: str, answer: str) -> str:
        user_id = self.resolve_player_token(guild_id, token, player_token)
        if user_id is None:
            return "세션이 만료되었습니다."
        session = self.game_manager.get_session(guild_id)
        if not answer:
            return "정답을 입력해 주세요."
        if not session.game_running or session.current_round is None:
            return "아직 문제 진행 중이 아닙니다."

        if user_id in session.current_round.answered_users:
            if self.game_manager.is_correct_answer_text(session.current_round, answer):
                return "이미 이번 문제를 맞혔습니다."
            self.game_manager.record_wrong_answer(guild_id, user_id, answer)
            return "채팅이 전송되었습니다."

        result = self.game_manager.submit_answer(guild_id, user_id, answer)
        if not result.accepted:
            if result.already_answered:
                return "이미 이번 문제를 맞혔습니다."
            if result.invalid_format:
                return "정답 규칙: 한글/영어 모두 띄어쓰기 없이, 영어는 소문자로만 입력해 주세요."
            self.game_manager.record_wrong_answer(guild_id, user_id, answer)
            return "오답입니다."

        await self.apply_answer_result(
            guild=self.get_guild(guild_id),
            session=session,
            user_id=user_id,
            display_name=self.get_member_display_name(guild_id, user_id),
            result=result,
        )
        if result.reveal_now:
            return "정답 처리되었습니다. 곧 다음 문제로 넘어갑니다."
        return "정답 처리되었습니다."

    async def handle_web_skip_submit(self, guild_id: int, token: str, player_token: str) -> str:
        user_id = self.resolve_player_token(guild_id, token, player_token)
        if user_id is None:
            return "세션이 만료되었습니다."
        session = self.game_manager.get_session(guild_id)
        if not session.game_running or session.current_round is None:
            return "아직 문제 진행 중이 아닙니다."

        result = self.game_manager.register_skip_vote(guild_id, user_id)
        if not result.accepted:
            if result.already_answered:
                return "아직 모두 정답을 맞히지 않아, 정답 처리된 플레이어는 스킵 투표를 할 수 없습니다."
            return "지금은 스킵 투표를 할 수 없습니다."

        if result.already_voted:
            return f"이미 스킵에 투표했습니다. 현재 {result.votes}/{result.required_votes}"

        if result.should_skip:
            await self.apply_skip_result(
                guild=self.get_guild(guild_id),
                session=session,
                result=result,
            )
            return "스킵이 성립되었습니다."

        return f"스킵 투표 완료. 현재 {result.votes}/{result.required_votes}"

    async def handle_web_stop_submit(self, guild_id: int, token: str, player_token: str) -> str:
        user_id = self.resolve_player_token(guild_id, token, player_token)
        if user_id is None:
            return "세션이 만료되었습니다."

        session = self.game_manager.get_session(guild_id)
        if session.host_user_id != user_id:
            return "호스트만 게임을 중지할 수 있습니다."

        guild = self.get_guild(guild_id)
        await self.stop_round_audio(guild_id)
        if guild is not None and guild.voice_client is not None:
            await guild.voice_client.disconnect()

        self.game_manager.stop_game(guild_id)
        return "게임을 중지했습니다."

    async def begin_game_after_ready(self, guild_id: int) -> None:
        session = self.game_manager.activate_ready_game(guild_id)
        if session is None:
            return
        await asyncio.sleep(10)

        session = self.game_manager.get_session(guild_id)
        if not session.game_running:
            return

        await asyncio.sleep(3)

        await self.game_manager.advance_or_finish(self, guild_id)

    async def stop_round_audio(self, guild_id: int) -> None:
        guild = self.get_guild(guild_id)
        if guild is None or guild.voice_client is None:
            return
        if guild.voice_client.is_playing():
            guild.voice_client.stop()

    async def play_round_audio(self, guild_id: int, question: SongQuestion) -> None:
        session = self.game_manager.get_session(guild_id)
        if not question.cached_file_path:
            return

        guild = self.get_guild(guild_id)
        if guild is None or guild.voice_client is None:
            return

        if guild.voice_client.is_playing():
            guild.voice_client.stop()

        try:
            guild.voice_client.play(build_quiz_audio_source(question.cached_file_path))
        except Exception as exc:
            logging.exception("Failed to play quiz audio", exc_info=exc)
            text_channel = self.get_channel(session.text_channel_id) if session.text_channel_id else None
            if isinstance(text_channel, discord.TextChannel):
                await self.send_round_message(text_channel, session, f"오디오 재생에 실패했습니다: `{exc}`")

    async def apply_answer_result(
        self,
        *,
        guild: discord.Guild | None,
        session: GuildSession,
        user_id: int,
        display_name: str,
        result: AnswerResult,
    ) -> None:
        if guild is None:
            return

        self.game_manager.record_chat_notice(
            guild.id,
            f"{display_name}님이 정답을 맞췄습니다.",
        )

        if result.reveal_now:
            if session.current_round is not None:
                session.current_round.reveal_reason = f"{display_name} +{result.points_awarded}?"
                if result.skip_vote_canceled:
                    session.current_round.reveal_reason += " / ?? ?? ??"
            reveal_text = self.game_manager.build_reveal_message(
                guild,
                session,
                prefix=f"**{display_name}** +{result.points_awarded}?",
            )
            if result.skip_vote_canceled:
                reveal_text += "\n?? ??? ?? ??? ???????."
            await self.game_manager.reveal_current_round(
                self,
                guild.id,
                reveal_text=reveal_text,
                linger_seconds=POST_REVEAL_DELAY_SECONDS,
                keep_audio_during_linger=True,
            )
            return

        channel = self.get_channel(session.text_channel_id) if session.text_channel_id else None
        if isinstance(channel, discord.TextChannel):
            lines = [
                f"**{display_name}** ??. +{result.points_awarded}?",
                f"??? ?: `{result.answered_count}/{result.total_players}`",
            ]
            if result.skip_vote_canceled:
                lines.append("?? ??? ??? ?? ??? ???????.")
            await self.send_round_message(channel, session, "\n".join(lines))

        if (
            session.settings.answer_mode == AnswerMode.MULTI
            and session.current_round is not None
            and self.game_manager.all_players_answered_or_skipped(session)
        ):
            skip_result = SkipVoteResult(
                accepted=True,
                should_skip=True,
                votes=len(session.current_round.skip_voters),
                required_votes=self.game_manager.required_skip_votes(session),
                eligible_voters=len(session.players),
            )
            await self.apply_skip_result(
                guild=guild,
                session=session,
                result=skip_result,
            )
    async def apply_skip_result(
        self,
        *,
        guild: discord.Guild | None,
        session: GuildSession,
        result: SkipVoteResult,
    ) -> None:
        if guild is None:
            return

        if session.current_round is not None:
            session.current_round.reveal_reason = f"스킵 성립 / {result.votes}표"
        reveal_text = self.game_manager.build_reveal_message(
            guild,
            session,
            prefix=(
                f"스킵 성립. `{result.votes}`표가 모였습니다. "
                f"오디오는 {SKIP_REVEAL_SECONDS}초 더 재생됩니다."
            ),
        )
        await self.game_manager.reveal_current_round(
            self,
            guild.id,
            reveal_text=reveal_text,
            linger_seconds=SKIP_REVEAL_SECONDS,
            keep_audio_during_linger=True,
        )


bot = NoMatBot()


@bot.tree.command(name="도움말", description="명령어 목록을 보여줍니다.")
async def help_command(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(
        "\n".join(
            [
                "`/설정` - 게임 모드, 정답 방식, 문제 수를 설정합니다.",
                "`/참여` - 현재 게임에 참가합니다.",
                "`/나가기` - 현재 세션에서 나갑니다.",
                "`/시작` - 준비 페이지를 열고 전원 준비 후 게임을 시작합니다.",
                "`/스킵` - 현재 문제에 스킵 투표를 합니다.",
                "`/점수` - 현재 점수판을 보여줍니다.",
                "`/전적` - 내 누적 전적을 보여줍니다.",
                "`/중지` - 현재 세션 자체를 종료합니다.",
                "",
                "정답 규칙: 한글, 영어 모두 띄어쓰기 없이 입력합니다.",
                "영어 정답은 소문자만 인정합니다.",
            ]
        ),
        ephemeral=True,
    )
    bot.record_round_message(session, await interaction.original_response())


@bot.tree.command(name="설정", description="게임 설정 UI를 엽니다.")
async def settings_command(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
        return

    session = bot.game_manager.get_session(interaction.guild.id)
    description = "\n".join(
        [
            f"현재 정답 방식: `{format_answer_mode_label(session.settings.answer_mode)}`",
            f"현재 문제 수: `{session.settings.rounds}`",
            f"현재 문제팩: `{session.settings.questionid or '전체'}`",
        ]
    )
    await interaction.response.send_message(
        "설정을 변경해 주세요.\n" + description,
        view=SettingsView(bot, interaction.guild.id),
        ephemeral=True,
    )


@bot.tree.command(name="참여", description="현재 게임에 참가합니다.")
async def join_command(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
        return

    session = bot.game_manager.get_session(interaction.guild.id)
    if session.game_running:
        await interaction.response.send_message(
            "이미 게임이 시작되어 지금은 새로 참여할 수 없습니다.",
            ephemeral=True,
        )
        return

    member = interaction.user if isinstance(interaction.user, discord.Member) else None
    current_voice_channel_id = None
    if interaction.guild.voice_client is not None and interaction.guild.voice_client.channel is not None:
        current_voice_channel_id = interaction.guild.voice_client.channel.id
    elif session.voice_channel_id is not None:
        current_voice_channel_id = session.voice_channel_id

    if current_voice_channel_id is not None:
        member_voice_channel_id = (
            member.voice.channel.id
            if member is not None and member.voice and member.voice.channel is not None
            else None
        )
        if member_voice_channel_id != current_voice_channel_id:
            await interaction.response.send_message(
                "현재 봇이 들어가 있는 음성 채널에 있는 사람만 참여할 수 있습니다.",
                ephemeral=True,
            )
            return

    session = bot.game_manager.join(interaction.guild.id, interaction.user.id)
    summary = bot.storage.format_player_summary(interaction.guild.id, interaction.user.id)
    lines = [f"{interaction.user.mention} 참여 완료. 현재 참가자는 `{len(session.players)}`명"]
    if summary:
        lines.append(f"내 전적: {summary}")
    view = bot.build_personal_link_view(interaction.guild.id, interaction.user.id)
    if view is not None:
        lines.append("개인 전용 웹페이지 버튼을 함께 보냈습니다.")
    await interaction.response.send_message("\n".join(lines), ephemeral=True, view=view)


@bot.tree.command(name="나가기", description="현재 세션에서 나갑니다.")
async def leave_command(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
        return

    result = bot.game_manager.leave(interaction.guild.id, interaction.user.id)
    if not result.accepted:
        await interaction.response.send_message("현재 세션에 참여 중이 아닙니다.", ephemeral=True)
        return

    if result.session_closed:
        await bot.stop_round_audio(interaction.guild.id)
        if interaction.guild.voice_client is not None:
            await interaction.guild.voice_client.disconnect()
        await interaction.response.send_message(
            "세션에서 나갔습니다. 남은 플레이어가 없어 세션이 종료되었습니다.",
            ephemeral=True,
        )
        return

    if result.should_start:
        asyncio.create_task(bot.begin_game_after_ready(interaction.guild.id))

    await interaction.response.send_message(
        f"세션에서 나갔습니다. 현재 남은 플레이어는 `{result.remaining_players}`명입니다.",
        ephemeral=True,
    )


@bot.tree.command(name="점수", description="현재 점수판을 보여줍니다.")
async def score_command(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
        return

    await interaction.response.send_message(bot.game_manager.format_scoreboard(interaction.guild))


@bot.tree.command(name="전적", description="내 누적 전적을 보여줍니다.")
async def stats_command(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
        return

    summary = bot.storage.format_player_summary(interaction.guild.id, interaction.user.id)
    if summary is None:
        await interaction.response.send_message("아직 기록된 전적이 없습니다.", ephemeral=True)
        return
    await interaction.response.send_message(summary, ephemeral=True)


@bot.tree.command(name="시작", description="준비 페이지를 연 뒤 게임을 시작합니다.")
async def start_command(interaction: discord.Interaction) -> None:
    if interaction.guild is None or not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message("서버 텍스트 채널에서만 사용할 수 있습니다.", ephemeral=True)
        return

    session = bot.game_manager.get_session(interaction.guild.id)
    if session.game_running or session.pending_start:
        await interaction.response.send_message("이미 게임이 진행 중이거나 준비 대기 중입니다.", ephemeral=True)
        return

    if interaction.user.id not in session.players:
        session.add_player(interaction.user.id)

    voice_channel_id = None
    voice_channel = None
    if isinstance(interaction.user, discord.Member) and interaction.user.voice:
        voice_channel_id = interaction.user.voice.channel.id
        if isinstance(interaction.user.voice.channel, discord.VoiceChannel):
            voice_channel = interaction.user.voice.channel

    session = bot.game_manager.prepare_start_lobby(
        interaction.guild.id,
        text_channel_id=interaction.channel.id,
        voice_channel_id=voice_channel_id,
        host_user_id=interaction.user.id,
    )

    voice_status = "음성 채널 없이 텍스트 모드로 준비합니다."
    if voice_channel is not None:
        try:
            await ensure_voice_connection(interaction.guild, voice_channel)
            voice_status = (
                f"`{voice_channel.name}`에 입장했습니다. 각 문제는 랜덤 중간 구간 {QUIZ_CLIP_SECONDS}초가 재생됩니다."
            )
        except (discord.ClientException, discord.OpusNotLoaded) as exc:
            logging.exception("Voice connection failed", exc_info=exc)
            voice_status = f"음성 채널 연결에 실패했습니다: `{exc}`"

    personal_view = bot.build_personal_link_view(interaction.guild.id, interaction.user.id)
    lobby_message = "\n".join(
        [
            "# 노래맞추기 by moun",
            "",
            f"- 모드: `{format_mode_label(session.settings.mode)}`",
            f"- 정답 방식: `{format_answer_mode_label(session.settings.answer_mode)}`",
            f"- 문제 수: `{session.settings.rounds}`",
            f"- 준비 인원: `{len(session.ready_players)} / {len(session.players)}`",
            "",
            "각 참가자는 `/참여`를 눌러 자기 전용 게임페이지 링크를 받아 주세요.",
            "개인 링크에서 `준비 완료`를 누르면 게임이 시작됩니다.",
        ]
    )
    await interaction.response.send_message(
        lobby_message + f"\n\n{voice_status}",
    )
    if personal_view is not None:
        await interaction.followup.send(
            "호스트 전용 웹페이지 버튼입니다. 다른 참가자도 `/참여`를 눌러 자기 전용 링크를 받아 주세요.",
            ephemeral=True,
            view=personal_view,
        )


@bot.tree.command(name="스킵", description="현재 문제에 스킵 투표를 합니다.")
async def skip_command(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
        return

    session = bot.game_manager.get_session(interaction.guild.id)
    if not session.game_running or session.current_round is None:
        await interaction.response.send_message("진행 중인 문제가 없습니다.", ephemeral=True)
        return

    result = bot.game_manager.register_skip_vote(interaction.guild.id, interaction.user.id)
    if not result.accepted:
        if result.already_answered:
            await interaction.response.send_message(
                "아직 모두 정답을 맞히지 않아, 정답 처리된 사람은 스킵 투표를 할 수 없습니다.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "참가자만 스킵할 수 있고, 현재 라운드가 종료 중이면 투표할 수 없습니다.",
            ephemeral=True,
        )
        return

    if result.already_voted:
        await interaction.response.send_message(
            f"이미 스킵에 투표했습니다. 현재 `{result.votes}`표 / 필요 `{result.required_votes}`표입니다.",
            ephemeral=True,
        )
        return

    if result.should_skip:
        await interaction.response.send_message(
            f"스킵 성립. 현재 `{result.votes}`표입니다. 정답을 공개하고 {SKIP_REVEAL_SECONDS}초 뒤 다음 문제로 넘어갑니다."
        )
        bot.record_round_message(session, await interaction.original_response())
        await bot.apply_skip_result(
            guild=interaction.guild,
            session=session,
            result=result,
        )
        return

    await interaction.response.send_message(
        "\n".join(
            [
                f"`{interaction.user.display_name}` 님이 스킵에 투표했습니다.",
                f"현재 투표: `{result.votes}`표 / 필요 `{result.required_votes}`표",
                f"정답자를 제외한 남은 투표 가능 인원: `{result.eligible_voters}`명",
            ]
        )
    )


@bot.tree.command(name="중지", description="현재 게임을 종료합니다.")
async def stop_command(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
        return

    await bot.stop_round_audio(interaction.guild.id)
    if interaction.guild.voice_client is not None:
        await interaction.guild.voice_client.disconnect()

    bot.game_manager.stop_game(interaction.guild.id)
    await interaction.response.send_message(bot.game_manager.build_result_screen(interaction.guild))


def main() -> None:
    token = load_token()
    bot.run(token)


if __name__ == "__main__":
    main()
