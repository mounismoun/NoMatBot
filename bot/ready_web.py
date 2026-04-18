from __future__ import annotations

import errno
import json
from dataclasses import dataclass

from aiohttp import web


@dataclass(slots=True)
class ReadyWebConfig:
    host: str
    port: int
    base_url: str
    base_url_explicit: bool = False


class ReadyWebServer:
    def __init__(self, bot: object, config: ReadyWebConfig) -> None:
        self.bot = bot
        self.config = config
        self.app = web.Application()
        self.app.add_routes(
            [
                web.get("/ready/{guild_id}/{session_token}/{player_token}", self.handle_page),
                web.get("/ready/{guild_id}/{session_token}/{player_token}/state", self.handle_state),
                web.post("/ready/{guild_id}/{session_token}/{player_token}/ready", self.handle_ready_submit),
                web.post("/ready/{guild_id}/{session_token}/{player_token}/answer", self.handle_answer_submit),
                web.post("/ready/{guild_id}/{session_token}/{player_token}/skip", self.handle_skip_submit),
                web.post("/ready/{guild_id}/{session_token}/{player_token}/stop", self.handle_stop_submit),
            ]
        )
        self.runner: web.AppRunner | None = None
        self.site: web.TCPSite | None = None

    async def start(self) -> None:
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()

        start_port = self.config.port
        tried_ports = list(range(start_port, start_port + 20))
        last_error: OSError | None = None

        for candidate_port in tried_ports:
            site = web.TCPSite(self.runner, self.config.host, candidate_port)
            try:
                await site.start()
            except OSError as exc:
                last_error = exc
                if exc.errno != errno.EADDRINUSE:
                    raise
                if self.config.base_url_explicit:
                    raise RuntimeError(
                        "READY_WEB_BASE_URL or READY_WEB_PORT is already in use. "
                        "Change the configured ready web address."
                    ) from exc
                continue

            self.site = site
            self.config.port = candidate_port
            if not self.config.base_url_explicit:
                self.config.base_url = f"http://{self.config.host}:{candidate_port}"
            return

        if last_error is not None:
            raise RuntimeError(
                f"Could not bind ready web server on ports {tried_ports[0]}-{tried_ports[-1]}."
            ) from last_error
        raise RuntimeError("Could not start ready web server.")

    async def stop(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None
            self.site = None

    def _page_payload(
        self,
        guild_id: int,
        session_token: str,
        player_token: str,
    ) -> dict[str, object] | None:
        for name in (
            "get_web_ui_payload",
            "get_clean_web_page_payload",
            "get_live_web_page_payload",
            "get_web_page_payload",
        ):
            payload_builder = getattr(self.bot, name, None)
            if payload_builder is not None:
                return payload_builder(guild_id, session_token, player_token)
        return None

    async def handle_page(self, request: web.Request) -> web.Response:
        guild_id = int(request.match_info["guild_id"])
        session_token = request.match_info["session_token"]
        player_token = request.match_info["player_token"]
        payload = self._page_payload(guild_id, session_token, player_token)
        if payload is None:
            raise web.HTTPNotFound(text="게임 페이지를 찾을 수 없습니다.")

        body = self.build_page_html(guild_id, session_token, player_token, payload)
        return web.Response(text=body, content_type="text/html", charset="utf-8")

    async def handle_state(self, request: web.Request) -> web.Response:
        guild_id = int(request.match_info["guild_id"])
        session_token = request.match_info["session_token"]
        player_token = request.match_info["player_token"]
        payload = self._page_payload(guild_id, session_token, player_token)
        if payload is None:
            raise web.HTTPNotFound(text="게임 페이지를 찾을 수 없습니다.")
        return web.json_response(payload)

    async def handle_ready_submit(self, request: web.Request) -> web.Response:
        guild_id = int(request.match_info["guild_id"])
        session_token = request.match_info["session_token"]
        player_token = request.match_info["player_token"]
        message = await self.bot.handle_ready_web_submit(guild_id, session_token, player_token)
        return web.json_response({"message": message})

    async def handle_answer_submit(self, request: web.Request) -> web.Response:
        guild_id = int(request.match_info["guild_id"])
        session_token = request.match_info["session_token"]
        player_token = request.match_info["player_token"]
        data = await request.post()
        answer = str(data.get("answer", "")).strip()
        message = await self.bot.handle_web_answer_submit(
            guild_id,
            session_token,
            player_token,
            answer,
        )
        return web.json_response({"message": message})

    async def handle_skip_submit(self, request: web.Request) -> web.Response:
        guild_id = int(request.match_info["guild_id"])
        session_token = request.match_info["session_token"]
        player_token = request.match_info["player_token"]
        message = await self.bot.handle_web_skip_submit(guild_id, session_token, player_token)
        return web.json_response({"message": message})

    async def handle_stop_submit(self, request: web.Request) -> web.Response:
        guild_id = int(request.match_info["guild_id"])
        session_token = request.match_info["session_token"]
        player_token = request.match_info["player_token"]
        message = await self.bot.handle_web_stop_submit(guild_id, session_token, player_token)
        return web.json_response({"message": message})

    def build_page_html(
        self,
        guild_id: int,
        session_token: str,
        player_token: str,
        payload: dict[str, object],
    ) -> str:
        initial_state = json.dumps(payload, ensure_ascii=False)
        state_url = json.dumps(
            f"/ready/{guild_id}/{session_token}/{player_token}/state",
            ensure_ascii=False,
        )
        ready_url = json.dumps(
            f"/ready/{guild_id}/{session_token}/{player_token}/ready",
            ensure_ascii=False,
        )
        answer_url = json.dumps(
            f"/ready/{guild_id}/{session_token}/{player_token}/answer",
            ensure_ascii=False,
        )
        skip_url = json.dumps(
            f"/ready/{guild_id}/{session_token}/{player_token}/skip",
            ensure_ascii=False,
        )
        stop_url = json.dumps(
            f"/ready/{guild_id}/{session_token}/{player_token}/stop",
            ensure_ascii=False,
        )

        return f"""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>노래맞추기 by moun</title>
  <style>
    body {{
      margin: 0;
      padding: 28px 18px 48px;
      background: radial-gradient(circle at top, #1b2a41, #0b1220 65%);
      color: #eef4ff;
      font-family: "Segoe UI", sans-serif;
    }}
    .shell {{
      max-width: 1240px;
      margin: 0 auto;
      display: grid;
      gap: 18px;
    }}
    .card {{
      background: rgba(8, 13, 22, 0.9);
      border: 1px solid rgba(255, 255, 255, 0.12);
      border-radius: 20px;
      padding: 22px;
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.25);
    }}
    h1, h2, h3 {{
      margin-top: 0;
    }}
    ul {{
      padding-left: 18px;
      line-height: 1.8;
      margin-bottom: 0;
    }}
    .meta, .status-grid {{
      display: grid;
      gap: 10px;
    }}
    .meta {{
      grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    }}
    .status-grid {{
      grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
    }}
    .pill {{
      background: rgba(255, 255, 255, 0.06);
      border-radius: 14px;
      padding: 12px 14px;
    }}
    .hero {{
      text-align: center;
      padding: 40px 24px;
    }}
    .hero-title {{
      font-size: clamp(2rem, 6vw, 4rem);
      font-weight: 800;
      letter-spacing: 0.03em;
      margin-bottom: 12px;
    }}
    .countdown {{
      font-size: clamp(3rem, 12vw, 7rem);
      font-weight: 800;
      text-align: center;
      line-height: 1;
      margin: 18px 0 8px;
    }}
    .actions {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 14px;
      align-items: start;
    }}
    form {{
      margin: 0;
    }}
    label {{
      display: block;
      margin-bottom: 8px;
      font-weight: 600;
    }}
    input, button {{
      width: 100%;
      border: none;
      border-radius: 12px;
      padding: 14px 16px;
      font-size: 1rem;
      box-sizing: border-box;
    }}
    input {{
      background: #f4f7fb;
      color: #111827;
    }}
    button {{
      margin-top: 12px;
      font-weight: 700;
      cursor: pointer;
      background: #2dd4bf;
      color: #09212b;
    }}
    button.alt {{
      background: #f97316;
      color: white;
    }}
    button:disabled {{
      opacity: 0.6;
      cursor: default;
    }}
    .hint {{
      color: #aebdd5;
      font-size: 0.95rem;
      margin-top: 10px;
    }}
    .inline-feedback {{
      min-height: 1.4em;
      margin-top: 10px;
      font-size: 0.95rem;
      font-weight: 600;
    }}
    .inline-feedback.ok {{
      color: #8ef4df;
    }}
    .inline-feedback.error {{
      color: #fda4af;
    }}
    .reveal-block {{
      margin-top: 18px;
      padding: 18px;
      border-radius: 16px;
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.1);
    }}
    .play-layout {{
      display: grid;
      grid-template-columns: minmax(0, 1.45fr) minmax(320px, 0.95fr);
      gap: 18px;
      align-items: stretch;
    }}
    .play-main {{
      min-width: 0;
    }}
    .play-main > .card {{
      height: 100%;
      box-sizing: border-box;
    }}
    .chat-card {{
      height: 100%;
      display: flex;
      flex-direction: column;
      box-sizing: border-box;
      overflow: hidden;
    }}
    .chat-feed {{
      flex: 1;
      min-height: 0;
      display: flex;
      flex-direction: column;
      justify-content: flex-end;
      gap: 10px;
      overflow: hidden;
    }}
    .chat-empty {{
      color: #aebdd5;
      font-size: 0.95rem;
      margin: 0;
    }}
    .chat-bubble {{
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 14px;
      padding: 12px 14px;
      flex: 0 0 auto;
    }}
    .chat-name {{
      display: block;
      font-size: 0.85rem;
      color: #8ef4df;
      margin-bottom: 6px;
      font-weight: 700;
    }}
    .chat-answer {{
      margin: 0;
      color: #eef4ff;
      word-break: break-word;
    }}
    @media (max-width: 900px) {{
      .play-layout {{
        grid-template-columns: 1fr;
      }}
      .chat-card {{
        height: auto;
      }}
      .chat-feed {{
        min-height: 220px;
      }}
    }}
  </style>
</head>
<body>
  <div class="shell">
    <div class="card">
      <div class="meta">
        <div class="pill">접속 플레이어: <span id="selected-player"></span></div>
        <div class="pill">정답 방식: <span id="answer-mode-label"></span></div>
        <div class="pill">상태: <span id="phase-label"></span></div>
      </div>
    </div>

    <div class="card">
      <h2>현재 상태</h2>
      <ul id="player-list"></ul>
    </div>

    <div class="card">
      <h2>점수판</h2>
      <ul id="scoreboard-list"></ul>
    </div>

    <div id="phase-root"></div>
  </div>

  <script>
    const initialState = {initial_state};
    const pollUrl = {state_url};
    const readyUrl = {ready_url};
    const answerUrl = {answer_url};
    const skipUrl = {skip_url};
    let currentState = initialState;
    let pollTimer = null;
    let pendingAnswerValue = "";
    const stopUrl = {stop_url};

    function escapeHtml(value) {{
      return String(value ?? "")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#39;");
    }}

    function setFeedback(id, message, kind) {{
      const node = document.getElementById(id);
      if (!node) return;
      node.textContent = message || "";
      node.className = `inline-feedback ${{kind || ""}}`.trim();
    }}

    function renderPlayers(players) {{
      const list = document.getElementById("player-list");
      list.innerHTML = players.map((player) => {{
        const labels = [player.ready ? "준비 완료" : "대기 중"];
        if (player.answered) labels.push("정답 입력 완료");
        if (player.skip_voted) labels.push("스킵 투표함");
        return `<li>${{escapeHtml(player.name)}} - ${{escapeHtml(labels.join(" / "))}}</li>`;
      }}).join("");
    }}

    function renderScoreboard(lines) {{
      const list = document.getElementById("scoreboard-list");
      list.innerHTML = lines.map((line) => `<li>${{escapeHtml(line)}}</li>`).join("");
    }}

    function renderLobby(state) {{
      return `
        <div class="card">
          <h2>준비 화면</h2>
          <p>이 링크는 현재 플레이어 전용입니다. 준비가 되면 아래 버튼을 눌러 주세요.</p>
          <button id="ready-button">준비 완료</button>
          <div id="ready-feedback" class="inline-feedback"></div>
          <p class="hint">모든 참가자가 준비를 누르면 게임이 시작됩니다.</p>
          ${{state.is_host ? `
          <form id="stop-form" style="margin-top: 16px;">
            <label>세션 중지</label>
            <button type="submit" class="alt" style="background:#ef4444;">중지</button>
            <div id="stop-feedback" class="inline-feedback"></div>
            <p class="hint">현재 세션은 호스트만 중지할 수 있습니다.</p>
          </form>
          ` : ""}}
        </div>
      `;
    }}

    function renderIntro(state) {{
      const lines = (state.intro_lines || []).map((line) => `<li>${{escapeHtml(line)}}</li>`).join("");
      return `
        <div class="card hero">
          <div class="hero-title">${{escapeHtml(state.intro_title || "노래맞추기 by moun")}}</div>
          <ul>${{lines}}</ul>
          <p class="hint">${{escapeHtml(String(state.intro_remaining || 0))}}초 뒤 게임이 시작됩니다.</p>
        </div>
      `;
    }}

    function renderCountdown(state) {{
      return `
        <div class="card hero">
          <h2>게임 시작</h2>
          <div class="countdown">${{escapeHtml(String(state.countdown_value || 1))}}</div>
          <p class="hint">곧 첫 번째 문제가 시작됩니다.</p>
        </div>
      `;
    }}

    function renderReveal(state) {{
      const answered = state.revealed_answered_names
        ? `<p><strong>정답자:</strong> ${{escapeHtml(state.revealed_answered_names)}}</p>`
        : `<p><strong>정답자:</strong> 없음</p>`;
      return `
        <div class="card">
          <h2>정답 공개</h2>
          <div class="status-grid">
            <div class="pill">${{escapeHtml(state.question_label || "")}}</div>
            <div class="pill">정답 인원: ${{escapeHtml(String(state.answered_count || 0))}} / ${{escapeHtml(String(state.total_players || 0))}}</div>
          </div>
          <div class="reveal-block">
            <p><strong>제목:</strong> ${{escapeHtml(state.revealed_answer || "")}}</p>
            <p><strong>작곡가:</strong> ${{escapeHtml(state.revealed_composer || "미상")}}</p>
            ${{answered}}
          </div>
          <p class="hint">현재 곡이 잠시 더 재생된 뒤 다음 문제로 넘어갑니다.</p>
        </div>
      `;
    }}

    function renderWrongAnswerFeed(items) {{
      if (!items || !items.length) {{
        return '<p class="chat-empty">없음</p>';
      }}
      return items
        .slice(-4)
        .map((item) => `
          <div class="chat-bubble">
            <span class="chat-name">${{escapeHtml(item.name || "채팅")}}</span>
            <p class="chat-answer">${{escapeHtml(item.answer || "")}}</p>
          </div>
        `)
        .join("");
    }}

    function renderPlaying(state) {{
      const hintBlock = state.hint_text
        ? `
          <div id="playing-hint-block" class="reveal-block" style="margin-top: 18px; margin-bottom: 18px;">
            <p><strong>힌트:</strong> <span id="playing-hint-text">${{escapeHtml(state.hint_text)}}</span></p>
          </div>
          `
        : '<div id="playing-hint-block"></div>';
      return `
        <div class="play-layout">
          <div class="play-main">
            <div class="card">
              <h2>문제</h2>
              <div class="status-grid">
                <div id="playing-question-label" class="pill">${{escapeHtml(state.question_label || "")}}</div>
                <div id="playing-answered-count" class="pill">정답자: ${{escapeHtml(String(state.answered_count || 0))}} / ${{escapeHtml(String(state.total_players || 0))}}</div>
                <div id="playing-skip-votes" class="pill">스킵 투표: ${{escapeHtml(String(state.skip_votes || 0))}} / ${{escapeHtml(String(state.skip_required || 0))}}</div>
                <div id="playing-time-remaining" class="pill">남은시간: ${{escapeHtml(String(state.time_remaining || 0))}}초</div>
                <div id="playing-player-state" class="pill">상태: ${{escapeHtml(state.player_state || "")}}</div>
              </div>
              ${{hintBlock}}
              <div class="actions" style="margin-top: 18px;">
                <form id="answer-form">
                  <label for="answer-input">정답 입력</label>
                  <input id="answer-input" name="answer" placeholder="띄어쓰기 없이, 영어는 소문자만 입력하세요." autocomplete="off">
                  <button type="submit">확인</button>
                  <div id="answer-feedback" class="inline-feedback"></div>
                  <p class="hint">${{escapeHtml(state.answer_rule_text || "")}}</p>
                </form>
                <form id="skip-form">
                  <label>스킵하기</label>
                  <button type="submit" class="alt">스킵하기</button>
                  <div id="skip-feedback" class="inline-feedback"></div>
                  <p class="hint">버튼을 눌러 스킵할 수 있습니다. K, k를 정답창에 입력해도 스킵할 수 있습니다.</p>
                </form>
              </div>
            </div>
          </div>
          <div class="card chat-card">
            <h2>채팅</h2>
            <div id="wrong-answer-feed" class="chat-feed">${{renderWrongAnswerFeed(state.wrong_answers || [])}}</div>
          </div>
        </div>
      `;
    }}

    function renderFinished(state) {{      const results = (state.scoreboard_lines || []).map((line) => `<li>${{escapeHtml(line)}}</li>`).join("");
      return `
        <div class="card">
          <h2>${{escapeHtml(state.result_title || "게임 종료")}}</h2>
          <p>${{escapeHtml(state.result_subtitle || "최종 결과")}}</p>
          <div class="reveal-block">
            <h3>최종 점수</h3>
            <ul>${{results}}</ul>
          </div>
          <p class="hint">${{escapeHtml(String(state.result_remaining || 0))}}초 뒤 준비 화면으로 돌아갑니다.</p>
        </div>
      `;
    }}

    function renderPhase(state) {{
      switch (state.phase) {{
        case "lobby":
          return renderLobby(state);
        case "intro":
          return renderIntro(state);
        case "countdown":
          return renderCountdown(state);
        case "revealing":
          return renderReveal(state);
        case "playing":
          return renderPlaying(state);
        case "finished":
          return renderFinished(state);
        default:
          return `<div class="card"><p>상태를 불러오는 중입니다...</p></div>`;
      }}
    }}

    function bindLobbyEvents() {{
      const button = document.getElementById("ready-button");
      if (button) {{
        button.addEventListener("click", async () => {{
          button.disabled = true;
          const response = await fetch(readyUrl, {{ method: "POST" }});
          const payload = await response.json();
          setFeedback("ready-feedback", payload.message || "", "ok");
          await refreshState();
          button.disabled = false;
        }});
      }}

      const stopForm = document.getElementById("stop-form");
      if (stopForm) {{
        stopForm.addEventListener("submit", async (event) => {{
          event.preventDefault();
          const response = await fetch(stopUrl, {{ method: "POST" }});
          const payload = await response.json();
          setFeedback("stop-feedback", payload.message || "", "ok");
          await refreshState();
        }});
      }}
    }}

    function bindPlayingEvents() {{
      const answerInput = document.getElementById("answer-input");
      let skipLocked = false;

      async function submitSkipVote() {{
        if (skipLocked) return;
        skipLocked = true;
        const response = await fetch(skipUrl, {{ method: "POST" }});
        const payload = await response.json();
        const message = payload.message || "";
        const kind = message.includes("success") || message.includes("Skip") || message.includes("성립") ? "ok" : "error";
        setFeedback("skip-feedback", message, kind);
        await refreshState();
        skipLocked = false;
      }}

      if (answerInput) {{
        answerInput.value = pendingAnswerValue;
        answerInput.addEventListener("input", () => {{
          pendingAnswerValue = answerInput.value;
        }});
      }}

      const answerForm = document.getElementById("answer-form");
      if (answerForm) {{
        answerForm.addEventListener("submit", async (event) => {{
          event.preventDefault();
          const answerValue = answerInput ? answerInput.value.trim() : "";
          pendingAnswerValue = "";
          if (answerInput) {{
            answerInput.value = "";
          }}
          if (answerValue === "k" || answerValue === "K") {{
            await submitSkipVote();
            return;
          }}
          const formData = new FormData();
          formData.append("answer", answerValue);
          const response = await fetch(answerUrl, {{
            method: "POST",
            body: formData,
          }});
          const payload = await response.json();
          const message = payload.message || "";
          const kind = message.includes("wrong") || message.includes("??") ? "error" : "ok";
          setFeedback("answer-feedback", message, kind);
          await refreshState();
        }});
      }}

      const skipForm = document.getElementById("skip-form");
      if (skipForm) {{
        skipForm.addEventListener("submit", async (event) => {{
          event.preventDefault();
          await submitSkipVote();
        }});
      }}
    }}

    function bindPhaseEvents() {{
      if (currentState.phase === "lobby") {{
        bindLobbyEvents();
      }}
      if (currentState.phase === "playing") {{
        bindPlayingEvents();
      }}
    }}

    function isAnswerInputActive() {{
      return document.activeElement && document.activeElement.id === "answer-input";
    }}

    function updatePlayingLiveState(state) {{
      const wrongAnswerFeed = document.getElementById("wrong-answer-feed");
      if (wrongAnswerFeed) {{
        wrongAnswerFeed.innerHTML = renderWrongAnswerFeed(state.wrong_answers || []);
      }}

      const questionLabel = document.getElementById("playing-question-label");
      if (questionLabel) {{
        questionLabel.textContent = state.question_label || "";
      }}

      const answeredCount = document.getElementById("playing-answered-count");
      if (answeredCount) {{
        answeredCount.textContent = `정답자: ${{String(state.answered_count || 0)}} / ${{String(state.total_players || 0)}}`;
      }}

      const skipVotes = document.getElementById("playing-skip-votes");
      if (skipVotes) {{
        skipVotes.textContent = `스킵 투표: ${{String(state.skip_votes || 0)}} / ${{String(state.skip_required || 0)}}`;
      }}

      const timeRemaining = document.getElementById("playing-time-remaining");
      if (timeRemaining) {{
        timeRemaining.textContent = `남은 시간: ${{String(state.time_remaining || 0)}}초`;
      }}

      const playerState = document.getElementById("playing-player-state");
      if (playerState) {{
        playerState.textContent = `상태: ${{state.player_state || ""}}`;
      }}

      const hintBlock = document.getElementById("playing-hint-block");
      if (hintBlock) {{
        if (state.hint_text) {{
          hintBlock.className = "reveal-block";
          hintBlock.style.marginTop = "18px";
          hintBlock.style.marginBottom = "18px";
          hintBlock.innerHTML = `<p><strong>힌트:</strong> <span id="playing-hint-text">${{escapeHtml(state.hint_text)}}</span></p>`;
        }} else {{
          hintBlock.className = "";
          hintBlock.style.marginTop = "0";
          hintBlock.style.marginBottom = "0";
          hintBlock.innerHTML = "";
        }}
      }}
    }}

    function renderState(state) {{
      const previousPhase = currentState.phase;
      const preservePlayingInput =
        currentState.phase === "playing" &&
        state.phase === "playing" &&
        isAnswerInputActive();

      currentState = state;
      document.getElementById("selected-player").textContent = state.selected_player_name || "";
      document.getElementById("answer-mode-label").textContent = state.answer_mode_label || "";
      document.getElementById("phase-label").textContent = state.phase_label || "";
      renderPlayers(state.players || []);
      renderScoreboard(state.scoreboard_lines || []);

      if (preservePlayingInput) {{
        updatePlayingLiveState(state);
        return;
      }}

      const root = document.getElementById("phase-root");
      root.innerHTML = renderPhase(state);
      bindPhaseEvents();

      if (state.phase === "playing" && previousPhase !== "playing") {{
        pendingAnswerValue = "";
        const answerInput = document.getElementById("answer-input");
        if (answerInput) {{
          answerInput.value = "";
          answerInput.focus();
        }}
        setFeedback("answer-feedback", "", "");
        setFeedback("skip-feedback", "", "");
      }}
    }}

    async function refreshState() {{
      try {{
        const response = await fetch(pollUrl, {{ cache: "no-store" }});
        if (!response.ok) {{
          return;
        }}
        const state = await response.json();
        renderState(state);
      }} catch (error) {{
        console.error(error);
      }}
    }}

    function startPolling() {{
      if (pollTimer) {{
        clearInterval(pollTimer);
      }}
      const interval = Number(initialState.poll_interval_ms || 1000);
      pollTimer = window.setInterval(refreshState, interval);
    }}

    renderState(initialState);
    startPolling();
  </script>
</body>
</html>
"""
