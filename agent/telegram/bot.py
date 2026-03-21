"""Gouzi Telegram bot — WebSocket bridge to the Gouzi server."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import tempfile
from typing import Optional

import websockets
from telegram import (
    Bot,
    InputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from agent.telegram.formatter import (
    format_approval,
    format_tool_events,
    split_message,
    strip_markdown,
)

logger = logging.getLogger("gouzi.telegram")


class GouziBotService:
    """Manages WebSocket connection and Telegram bot lifecycle."""

    def __init__(
        self,
        token: str,
        server_url: str = "ws://127.0.0.1:9741",
        allowed_user_id: Optional[int] = None,
    ):
        self.token = token
        self.server_url = server_url
        self.allowed_user_id = allowed_user_id

        self._ws: Optional[websockets.WebSocketClientProtocol] = None
        self._bot: Optional[Bot] = None
        self._chat_id: Optional[int] = None

        # Accumulate tokens until turn_complete
        self._token_buf: list[str] = []
        self._waiting = False

        # Pending approval
        self._pending_approval_id: Optional[str] = None

        # Voice transcription
        self._openai_api_key = os.getenv("OPENAI_API_KEY", "")
        self._whisper_model = os.getenv("TELEGRAM_WHISPER_MODEL", "whisper-1")
        self._tts_model = os.getenv("TELEGRAM_TTS_MODEL", "gpt-4o-mini-tts")
        self._tts_voice = os.getenv("TELEGRAM_TTS_VOICE", "alloy")
        self._pending_reply_mode = "text"

    # ── WebSocket ────────────────────────────────────────────────

    async def _connect_ws(self) -> None:
        """Connect to the Gouzi server WebSocket."""
        url = f"{self.server_url}/ws/chat"
        logger.info("Connecting to %s", url)
        self._ws = await websockets.connect(url, ping_interval=30)
        logger.info("WebSocket connected")

    async def _ws_send(self, msg: dict) -> None:
        if self._ws:
            await self._ws.send(json.dumps(msg))

    async def _ws_listen(self) -> None:
        """Listen for server messages and dispatch to Telegram."""
        assert self._ws is not None
        try:
            async for raw in self._ws:
                msg = json.loads(raw)
                await self._handle_server_msg(msg)
        except websockets.ConnectionClosed:
            logger.warning("WebSocket disconnected, will reconnect...")
            await asyncio.sleep(2)
            await self._connect_ws()
            asyncio.create_task(self._ws_listen())

    async def _handle_server_msg(self, msg: dict) -> None:
        msg_type = msg.get("type")

        if msg_type == "token":
            self._token_buf.append(msg.get("text", ""))

        elif msg_type == "turn_complete":
            text = msg.get("text", "")
            events = msg.get("tool_events", [])
            await self._deliver_reply(text, events)

        elif msg_type == "approval_request":
            await self._deliver_approval(msg)

        elif msg_type == "proactive":
            text = msg.get("text", "")
            if text and self._chat_id:
                await self._send_text(text)

        elif msg_type == "error":
            err = msg.get("message", "Unknown error")
            logger.error("Server error: %s", err)
            if self._chat_id:
                await self._send_text(f"[Error] {err}")

    # ── Telegram delivery ────────────────────────────────────────

    async def _deliver_reply(self, text: str, events: list) -> None:
        """Send the complete reply to Telegram."""
        self._waiting = False
        self._token_buf.clear()

        if not self._chat_id or not self._bot:
            return

        # Append tool summary if any
        tool_summary = format_tool_events(events)
        if tool_summary:
            text = f"{text}\n\n---\n{tool_summary}"

        if self._pending_reply_mode == "voice":
            sent = await self._send_voice_reply(text)
            self._pending_reply_mode = "text"
            if sent:
                return

        self._pending_reply_mode = "text"
        for chunk in split_message(text):
            await self._send_text(chunk)

    async def _deliver_approval(self, msg: dict) -> None:
        """Show inline keyboard for tool approval."""
        if not self._chat_id or not self._bot:
            return

        request_id = msg.get("request_id", "")
        tool_name = msg.get("tool_name", "unknown")
        summary = msg.get("summary", "")
        details = msg.get("details", "")

        self._pending_approval_id = request_id

        text = format_approval(tool_name, summary, details)
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Allow", callback_data=f"approve:{request_id}"),
                InlineKeyboardButton("Deny", callback_data=f"deny:{request_id}"),
            ]
        ])

        await self._bot.send_message(
            chat_id=self._chat_id,
            text=text,
            reply_markup=keyboard,
        )

    async def _send_text(self, text: str) -> None:
        if self._bot and self._chat_id:
            await self._bot.send_message(chat_id=self._chat_id, text=strip_markdown(text))

    # ── Telegram handlers ────────────────────────────────────────

    def _check_user(self, update: Update) -> bool:
        """Gate: only respond to allowed user."""
        if self.allowed_user_id is None:
            return True
        user = update.effective_user
        return user is not None and user.id == self.allowed_user_id

    async def _cmd_start(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._check_user(update):
            return
        self._chat_id = update.effective_chat.id
        await update.message.reply_text(
            "Hi! I'm Gouzi (your AI companion). Send me text or voice to start chatting."
        )

    async def _cmd_mood(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._check_user(update):
            return
        await self._rest_reply(update, "/api/mood?days=7", "trend")

    async def _cmd_journal(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._check_user(update):
            return
        await self._rest_reply(update, "/api/journal?days=7", "entries")

    async def _cmd_memory(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._check_user(update):
            return
        await self._rest_reply(update, "/api/memory", "memories")

    async def _cmd_soul(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._check_user(update):
            return
        await self._rest_reply(update, "/api/soul", "content")

    async def _cmd_mode(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._check_user(update):
            return
        args = ctx.args
        if not args:
            await update.message.reply_text(
                "Usage: /mode <name>\nModes: listen, decompress, review, encourage, night, journal"
            )
            return
        mode_name = " ".join(args)
        await self._ws_send({"type": "command", "name": "mode", "args": {"name": mode_name}})
        await update.message.reply_text(f"Switching to mode: {mode_name}")

    async def _cmd_model(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._check_user(update):
            return
        args = ctx.args
        if not args:
            await update.message.reply_text("Usage: /model <spec>  (e.g. sonnet, flash, gpt-4o)")
            return
        spec = args[0]
        await self._ws_send({"type": "command", "name": "model", "args": {"spec": spec}})
        await update.message.reply_text(f"Switching model to: {spec}")

    async def _cmd_checkin(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._check_user(update):
            return
        self._chat_id = update.effective_chat.id
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("开心", callback_data="mood:happy:4"),
                InlineKeyboardButton("平静", callback_data="mood:calm:3"),
                InlineKeyboardButton("疲惫", callback_data="mood:tired:3"),
            ],
            [
                InlineKeyboardButton("焦虑", callback_data="mood:anxious:4"),
                InlineKeyboardButton("难过", callback_data="mood:sad:4"),
                InlineKeyboardButton("一般", callback_data="mood:neutral:2"),
            ],
        ])
        await update.message.reply_text("现在的心情更接近哪一个？", reply_markup=keyboard)

    async def _cmd_export(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._check_user(update):
            return
        days = 30
        if ctx.args:
            try:
                days = max(1, min(int(ctx.args[0]), 365))
            except ValueError:
                pass

        await update.message.reply_text(f"正在生成最近 {days} 天的报告...")
        data = await self._rest_get(f"/api/export?days={days}")
        if not data:
            await update.message.reply_text("导出失败：无法连接服务器。")
            return

        path = data.get("path", "")
        content = data.get("content", "")
        if not path or not content:
            await update.message.reply_text("导出失败：返回数据不完整。")
            return

        await update.message.reply_document(
            document=InputFile(io.BytesIO(content.encode("utf-8")), filename=os.path.basename(path)),
            caption=f"Gouzi 导出报告（{days} 天）",
        )

    async def _handle_message(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle regular text messages — forward to Gouzi."""
        if not self._check_user(update):
            return

        self._chat_id = update.effective_chat.id
        text = update.message.text
        if not text:
            return

        # Show typing indicator
        await ctx.bot.send_chat_action(
            chat_id=update.effective_chat.id,
            action=ChatAction.TYPING,
        )

        self._waiting = True
        self._token_buf.clear()
        self._pending_reply_mode = "text"
        await self._ws_send({"type": "message", "text": text})

    async def _handle_voice(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle Telegram voice messages via Whisper transcription."""
        if not self._check_user(update):
            return
        if not update.message or not update.message.voice:
            return

        self._chat_id = update.effective_chat.id
        if not self._openai_api_key:
            await update.message.reply_text("未配置 OPENAI_API_KEY，暂时无法语音转文字。")
            return

        await ctx.bot.send_chat_action(chat_id=self._chat_id, action=ChatAction.TYPING)
        await update.message.reply_text("收到语音，正在转文字...")

        try:
            file = await ctx.bot.get_file(update.message.voice.file_id)
            buf = io.BytesIO()
            await file.download_to_memory(out=buf)
            transcript = await asyncio.to_thread(self._transcribe_voice_sync, buf.getvalue())
        except Exception as exc:
            await update.message.reply_text(f"语音下载/识别失败: {exc}")
            return

        transcript = transcript.strip()
        if not transcript:
            await update.message.reply_text("这条语音我没听清，再试一次？")
            return

        await update.message.reply_text(f"语音转文字：{transcript}")
        self._waiting = True
        self._token_buf.clear()
        self._pending_reply_mode = "voice"
        await self._ws_send({"type": "message", "text": transcript})

    async def _handle_callback(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle inline keyboard callbacks (approval)."""
        query = update.callback_query
        await query.answer()

        data = query.data or ""
        if ":" not in data:
            return

        action, rest = data.split(":", 1)
        if action in {"approve", "deny"}:
            request_id = rest
            approved = action == "approve"
            await self._ws_send({
                "type": "approval_response",
                "request_id": request_id,
                "approved": approved,
            })
            result_text = "Approved" if approved else "Denied"
            await query.edit_message_text(text=f"{query.message.text}\n\n-> {result_text}")
            return

        if action == "mood":
            # callback format: mood:<mood>:<intensity>
            parts = data.split(":")
            if len(parts) != 3:
                await query.edit_message_text(text="打卡失败：参数错误。")
                return
            mood = parts[1]
            try:
                intensity = int(parts[2])
            except ValueError:
                intensity = 3

            payload = {"mood": mood, "intensity": intensity, "note": "telegram quick checkin"}
            resp = await self._rest_post("/api/mood/log", payload)
            if resp and resp.get("ok", True):
                await query.edit_message_text(text=f"已记录心情：{mood} ({intensity}/5)")
            else:
                await query.edit_message_text(text="打卡失败：服务器未返回成功。")
            return

    # ── REST helper ──────────────────────────────────────────────

    async def _rest_reply(self, update: Update, path: str, key: str) -> None:
        """Fetch a REST endpoint and reply with the result."""
        try:
            data = await self._rest_get(path)
            if data is None:
                await update.message.reply_text("Error: request failed")
                return
            value = data.get(key, data)
            text = json.dumps(value, ensure_ascii=False, indent=2) if not isinstance(value, str) else value
            for chunk in split_message(text):
                await update.message.reply_text(chunk)
        except Exception as exc:
            await update.message.reply_text(f"Error: {exc}")

    async def _rest_get(self, path: str) -> dict | None:
        import aiohttp

        base = self.server_url.replace("ws://", "http://").replace("wss://", "https://")
        url = f"{base}{path}"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        return await resp.json()
                    return None
        except Exception:
            return None

    async def _rest_post(self, path: str, payload: dict) -> dict | None:
        import aiohttp

        base = self.server_url.replace("ws://", "http://").replace("wss://", "https://")
        url = f"{base}{path}"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=payload) as resp:
                    if resp.status == 200:
                        return await resp.json()
                    return None
        except Exception:
            return None

    def _transcribe_voice_sync(self, voice_bytes: bytes) -> str:
        from openai import OpenAI

        client = OpenAI(api_key=self._openai_api_key)
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".ogg", delete=False) as tmp:
                tmp.write(voice_bytes)
                tmp_path = tmp.name
            with open(tmp_path, "rb") as f:
                resp = client.audio.transcriptions.create(
                    model=self._whisper_model,
                    file=f,
                )
            text = getattr(resp, "text", "") or ""
            return str(text)
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    async def _send_voice_reply(self, text: str) -> bool:
        """Generate a short TTS audio reply and send it to Telegram."""
        if not self._openai_api_key:
            return False
        if not self._bot or not self._chat_id:
            return False

        clean = strip_markdown(text).strip()
        if not clean:
            return False
        # Keep TTS concise and avoid provider length limits.
        if len(clean) > 900:
            clean = clean[:900]

        try:
            audio_bytes = await asyncio.to_thread(self._synthesize_tts_sync, clean)
            if not audio_bytes:
                return False
            await self._bot.send_audio(
                chat_id=self._chat_id,
                audio=InputFile(io.BytesIO(audio_bytes), filename="gouzi_reply.mp3"),
                caption="狗子语音回复",
            )
            return True
        except Exception as exc:
            logger.warning("TTS reply failed: %s", exc)
            return False

    def _synthesize_tts_sync(self, text: str) -> bytes:
        """Blocking TTS call to OpenAI audio speech endpoint."""
        from openai import OpenAI

        client = OpenAI(api_key=self._openai_api_key)
        resp = client.audio.speech.create(
            model=self._tts_model,
            voice=self._tts_voice,
            input=text,
        )

        # SDK variants: read()/content/stream_to_file
        if hasattr(resp, "read"):
            data = resp.read()
            if data:
                return data
        if hasattr(resp, "content"):
            data = getattr(resp, "content")
            if isinstance(data, bytes):
                return data

        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
                tmp_path = tmp.name
            if hasattr(resp, "stream_to_file"):
                resp.stream_to_file(tmp_path)
                return open(tmp_path, "rb").read()
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        return b""

    # ── Run ──────────────────────────────────────────────────────

    async def _post_init(self, app: Application) -> None:
        """Called after the telegram Application is initialized."""
        self._bot = app.bot
        await self._connect_ws()
        asyncio.create_task(self._ws_listen())

    def run(self) -> None:
        """Start the bot (blocking)."""
        app = (
            Application.builder()
            .token(self.token)
            .post_init(self._post_init)
            .build()
        )

        # Commands
        app.add_handler(CommandHandler("start", self._cmd_start))
        app.add_handler(CommandHandler("mood", self._cmd_mood))
        app.add_handler(CommandHandler("journal", self._cmd_journal))
        app.add_handler(CommandHandler("memory", self._cmd_memory))
        app.add_handler(CommandHandler("soul", self._cmd_soul))
        app.add_handler(CommandHandler("mode", self._cmd_mode))
        app.add_handler(CommandHandler("model", self._cmd_model))
        app.add_handler(CommandHandler("checkin", self._cmd_checkin))
        app.add_handler(CommandHandler("export", self._cmd_export))

        # Approval callbacks
        app.add_handler(CallbackQueryHandler(self._handle_callback))

        # Regular messages
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            self._handle_message,
        ))
        app.add_handler(MessageHandler(filters.VOICE, self._handle_voice))

        logger.info("Starting Telegram bot (allowed_user=%s)", self.allowed_user_id)
        app.run_polling(drop_pending_updates=True)
