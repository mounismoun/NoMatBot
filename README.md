# NoMatBot

Discord bot prototype for a J-pop only song quiz.

## Current scope

- Python `venv` project setup
- Interactive `/설정` UI for mode and round count
- Standalone commands: `/시작`, `/중지`, `/스킵`, `/점수`, `/참여`, `/도움말`, `/전적`
- Guild session and scoreboard state
- Message-based answer checking
- JSON persistence for guild settings, player stats, and question list
- Remote YouTube links cached into `assets/[questionid]/downloads` on startup

## Question DB

Questions live in `data/[questionid]/questions.json`.

Each question item contains:

- `questionid`
- `id`
- `composer`
- `title`
- `aliases`
- `youtube_url`
- `cached_file_path`

When `cached_file_path` is empty, the bot downloads the song from `youtube_url`
at startup and writes the cached local file path back into the matching
`data/[questionid]/questions.json`.

## Saved data

- `data/guild_settings.json`
- `data/player_stats.json`
- `data/[questionid]/questions.json`
