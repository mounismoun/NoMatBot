from __future__ import annotations

import logging
import sys
from pathlib import Path

import discord

try:
    from bot.config import load_token
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from bot.config import load_token


logging.basicConfig(level=logging.INFO)


class DeleteSpeedTestBot(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.message_content = True
        super().__init__(intents=intents)

    async def on_ready(self) -> None:
        logging.info("Delete speed test bot logged in as %s", self.user)

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        if message.content.strip() != "삭제 테스트":
            return

        try:
            await message.delete()
        except discord.Forbidden:
            logging.warning("메시지 삭제 권한이 없습니다. 채널 권한을 확인해 주세요.")
        except discord.HTTPException as exc:
            logging.warning("메시지 삭제에 실패했습니다: %s", exc)


def main() -> None:
    token = load_token()
    DeleteSpeedTestBot().run(token)


if __name__ == "__main__":
    main()
