"""
tg-translate — Telegram full-translation & summary companion.

Backend module: Telegram client, translation, config loading.
"""

from __future__ import annotations

import asyncio
import base64
import html as html_lib
import io
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from dotenv import load_dotenv

from .providers import get_api_key, get_provider

# --- Load .env ---
# Settings save to APP_ENV_PATH; older versions wrote next to the package
# (package/.env). Migrate that file once so first-run credentials survive
# restarts, then load with priority: app config dir > CWD (dev).
APP_CONFIG_DIR = Path.home() / ".chat-translate-sum"
APP_ENV_PATH = APP_CONFIG_DIR / ".env"
_LEGACY_PACKAGE_ENV = Path(__file__).resolve().parent.parent.parent / ".env"


def _load_env() -> None:
    try:
        if not APP_ENV_PATH.exists() and _LEGACY_PACKAGE_ENV.exists():
            APP_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copy2(_LEGACY_PACKAGE_ENV, APP_ENV_PATH)
            try:
                os.chmod(APP_ENV_PATH, 0o600)  # τα .env να μην είναι readable από άλλους
            except Exception:
                pass
    except Exception:
        pass
    for p in (APP_ENV_PATH, Path.cwd() / ".env"):
        if p.exists():
            load_dotenv(p)


_load_env()

SESSION_PATH = Path.home() / ".chat-translate-sum" / "session.session"
WINDOW_STATE_PATH = Path.home() / ".chat-translate-sum" / "window_state.json"
CHATS_CACHE_PATH = Path.home() / ".chat-translate-sum" / "chats_cache.json"
_GEOMETRY_RE = re.compile(r"^\d+x\d+(\+-?\d+\+-?\d+)?$")


def _load_window_state() -> dict:
    """Return the persisted window state (geometry, appearance, ...)."""
    try:
        state = json.loads(WINDOW_STATE_PATH.read_text())
        return state if isinstance(state, dict) else {}
    except Exception:
        return {}


def _update_window_state(**values) -> None:
    """Merge values into the persisted window state, best-effort."""
    state = _load_window_state()
    state.update(values)
    try:
        WINDOW_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        WINDOW_STATE_PATH.write_text(json.dumps(state))
    except Exception:
        pass


def load_window_geometry() -> str | None:
    """Return the main window's last-saved geometry or none."""
    geometry = _load_window_state().get("geometry")
    if isinstance(geometry, str) and _GEOMETRY_RE.match(geometry):
        return geometry
    return None


def save_window_geometry(geometry: str) -> None:
    """Persist the main window's geometry so it can be restored on next launch."""
    _update_window_state(geometry=geometry)


APPEARANCE_MODES = ("light", "dark")


def load_appearance() -> str | None:
    """Return the saved appearance mode ("light"/"dark"), or None to follow the system."""
    mode = _load_window_state().get("appearance")
    return mode if mode in APPEARANCE_MODES else None


def save_appearance(mode: str) -> None:
    """Persist the appearance mode picked with the header toggle."""
    if mode in APPEARANCE_MODES:
        _update_window_state(appearance=mode)

# --- Config ---
MODEL = os.environ.get("TRANSLATE_MODEL", "gpt-4.1-mini")
MAX_PER_CHAT = int(os.environ.get("MAX_PER_CHAT", "10000"))


# --- Types ---


class ChatInfo:
    """Serialisable chat summary for the GUI/CLI."""

    def __init__(self, dialog) -> None:
        self.id: int = dialog.entity.id
        self.name: str = dialog.name or "(no name)"
        self.username: str = (
            dialog.entity.username
            if hasattr(dialog.entity, "username") and dialog.entity.username
            else ""
        )
        self.unread_count: int = dialog.unread_count
        self.has_unread: bool = dialog.unread_count > 0
        self.is_user: bool = dialog.is_user
        self.is_group: bool = dialog.is_group
        self.is_channel: bool = dialog.is_channel

    @property
    def kind_icon(self) -> str:
        return "chat" if self.is_user else "group" if self.is_group else "channel"

    def to_dict(self) -> dict:
        """Serialise for the local chat-list cache."""
        return {
            "id": self.id,
            "name": self.name,
            "username": self.username,
            "unread_count": self.unread_count,
            "is_user": self.is_user,
            "is_group": self.is_group,
            "is_channel": self.is_channel,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ChatInfo":
        """Rebuild a ChatInfo from the local chat-list cache."""
        chat = cls.__new__(cls)
        chat.id = int(data["id"])
        chat.name = str(data.get("name") or "(no name)")
        chat.username = str(data.get("username") or "")
        chat.unread_count = int(data.get("unread_count") or 0)
        chat.has_unread = chat.unread_count > 0
        chat.is_user = bool(data.get("is_user"))
        chat.is_group = bool(data.get("is_group"))
        chat.is_channel = bool(data.get("is_channel"))
        return chat


def load_chats_cache() -> list[ChatInfo]:
    """Load the last known chat list, ignoring a missing/corrupt cache."""
    try:
        data = json.loads(CHATS_CACHE_PATH.read_text(encoding="utf-8"))
        entries = data.get("chats") if isinstance(data, dict) else data
        if not isinstance(entries, list):
            return []
        return [ChatInfo.from_dict(item) for item in entries if isinstance(item, dict)]
    except Exception:
        return []


def save_chats_cache(chats: list[ChatInfo]) -> None:
    """Persist the chat list so startup can show it before Telegram responds."""
    try:
        APP_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "saved_at": int(time.time()),
            "chats": [chat.to_dict() for chat in chats],
        }
        tmp = CHATS_CACHE_PATH.with_name(CHATS_CACHE_PATH.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, CHATS_CACHE_PATH)
        try:
            os.chmod(CHATS_CACHE_PATH, 0o600)
        except OSError:
            pass
    except Exception:
        pass


class MessageInfo:
    """Serialisable message info for the GUI."""

    def __init__(self, msg, translation: str = "") -> None:
        self.id: int = msg.id
        self.date: str = msg.date.strftime("%Y-%m-%d %H:%M")
        self.sender: str = "?"
        if msg.sender:
            self.sender = (
                getattr(msg.sender, "first_name", None)
                or getattr(msg.sender, "title", None)
                or getattr(msg.sender, "username", None)
                or "?"
            )
        self.text: str = msg.text or ""
        self.translation: str = translation
        self.media_type: str = self._detect_media(msg)

    @staticmethod
    def _detect_media(msg) -> str:
        """Detect media type from a Telethon message. Voice not working yet on front"""
        if msg.text:
            return ""
        if msg.photo:
            return "\U0001f4f7 Photo"
        if msg.video:
            d = msg.video.duration if hasattr(msg.video, "duration") and msg.video.duration else ""
            return f"\U0001f3a5 Video ({d}s)" if d else "\U0001f3a5 Video"
        if msg.voice:
            d = msg.voice.duration if hasattr(msg.voice, "duration") and msg.voice.duration else ""
            return f"\U0001f3a4 Voice ({d}s)" if d else "\U0001f3a4 Voice"
        if msg.video_note:
            d = msg.video_note.duration if hasattr(msg.video_note, "duration") and msg.video_note.duration else ""
            return f"\U0001f300 Video note ({d}s)" if d else "\U0001f300 Video note"
        if msg.document:
            return "\U0001f4c4 Document"
        if msg.sticker:
            return "\U0001f3f7\ufe0f Sticker"
        if msg.poll:
            return "\U0001f4ca Poll"
        if msg.contact:
            return "\U0001f464 Contact"
        return "\U0001f4ce Media"

    @property
    def is_greek(self) -> bool:
        return self.translation.strip() in ("already Greek", "")


# --- Telegram client ---


class NotAuthorizedError(RuntimeError):
    """Raised when an authorized Telegram session is required but missing."""


def _migrate_legacy_session() -> None:
    """Copy the old unread's Telegram session into our own path once, so the
    user doesn't have to log in again after the unread removal."""
    if SESSION_PATH.exists():
        return
    legacy = Path.home() / ".unread" / "storage" / "session.sqlite.session"
    if not legacy.exists():
        return
    try:
        SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(legacy, SESSION_PATH)
    except Exception:
        pass


def _make_client_unconnected():
    """Build (but not connect) a Telethon client using our own session."""
    from telethon import TelegramClient

    api_id = os.environ.get("TG_API_ID")
    api_hash = os.environ.get("TG_API_HASH")

    if not api_id or not api_hash:
        from .i18n import _

        raise RuntimeError(_("error.env_missing"))

    _migrate_legacy_session()
    SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
    return TelegramClient(str(SESSION_PATH), int(api_id), api_hash)


async def create_telegram_client():
    """Connect an already-authorized Telethon client.

    Login (QR/SMS) must happen separately via LoginSession before this is called;
    this never falls back to an interactive console prompt..
    """
    client = _make_client_unconnected()
    await client.connect()
    if not await client.is_user_authorized():
        await client.disconnect()
        from .i18n import _

        raise NotAuthorizedError(_("error.not_authorized"))
    return client


async def is_authorized(client) -> bool:
    return await client.is_user_authorized()


def is_authorized_sync() -> bool:
    """Check (without raising) whether a valid Telegram session already exists."""
    if not os.environ.get("TG_API_ID") or not os.environ.get("TG_API_HASH"):
        return False

    async def _check(client):
        return await client.is_user_authorized()

    try:
        return bool(get_telegram_service().call(_check))
    except Exception:
        return False


class LoginSession:
    """Owns a persistent asyncio event loop + connected client for interactive login.

    Unlike the one-shot *_sync wrappers above, QR/SMS login needs a single
    connection kept alive across multiple user actions (show QR -> wait for
    scan, or send code -> confirm code -> optional 2FA password). All public
    methods are blocking and thread-safe; call them from a background thread,
    never from the Tk main thread.
    """

    def __init__(self):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self.client = None
        self._qr = None
        self._phone = None

    def _run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    def connect(self) -> bool:
        async def _c():
            self.client = _make_client_unconnected()
            await self.client.connect()
            return await self.client.is_user_authorized()

        return self._run(_c())

    def start_qr(self) -> str:
        async def _q():
            self._qr = await self.client.qr_login()
            return self._qr.url

        return self._run(_q())

    def qr_wait(self, timeout: float = 30) -> str:
        from telethon.errors import SessionPasswordNeededError

        async def _w():
            try:
                await self._qr.wait(timeout=timeout)
                return "ok"
            except SessionPasswordNeededError:
                return "need_password"
            except asyncio.TimeoutError:
                return "timeout"

        return self._run(_w())

    def qr_recreate(self) -> str:
        async def _r():
            await self._qr.recreate()
            return self._qr.url

        return self._run(_r())

    def send_code(self, phone: str) -> None:
        async def _s():
            self._phone = phone
            await self.client.send_code_request(phone)

        self._run(_s())

    def sign_in_code(self, code: str) -> str:
        from telethon.errors import SessionPasswordNeededError

        async def _si():
            try:
                await self.client.sign_in(self._phone, code=code)
                return "ok"
            except SessionPasswordNeededError:
                return "need_password"

        return self._run(_si())

    def sign_in_password(self, password: str) -> None:
        async def _sp():
            await self.client.sign_in(password=password)

        self._run(_sp())

    def close(self) -> None:
        async def _cl():
            if self.client:
                await self.client.disconnect()

        try:
            self._run(_cl())
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)


# --- Chat listing ---


async def get_unread_chats(client, min_unread=1, only_unread=True) -> list[ChatInfo]:
    """Return serialisable chat list sorted by unread count desc.

    If only_unread=True (default), only chats with >= min_unread are returned.
    If only_unread=False, ALL chats are returned.
    """
    results = []
    async for dialog in client.iter_dialogs():
        if only_unread and dialog.unread_count < min_unread:
            continue
        results.append(ChatInfo(dialog))
    results.sort(key=lambda c: c.unread_count, reverse=True)
    return results


async def fetch_unread_messages(client, chat_info: ChatInfo, max_msgs=200) -> list:
    """Fetch unread Telethon Message objects for a chat. Returns chronological."""
    chat = await client.get_entity(chat_info.id)

    dialog = None
    async for d in client.iter_dialogs():
        if d.entity.id == chat_info.id:
            dialog = d
            break

    read_max = getattr(dialog.dialog, "read_inbox_max_id", 0) if dialog else 0

    messages = await client.get_messages(chat, limit=max_msgs)
    unread = [m for m in messages if m.id > read_max]
    unread.reverse()
    return unread


async def fetch_last_messages(client, chat_info: ChatInfo, count=100) -> list:
    """Fetch last N messages (regardless of read status). Returns chronological."""
    chat = await client.get_entity(chat_info.id)
    messages = await client.get_messages(chat, limit=count)
    messages.reverse()
    return messages


# --- Persistent Telegram client ---


class TelegramService:
    """Keep one authorized Telethon client alive on a background event loop.

    Every Telegram operation used to open/close its own client. Reusing one
    client removes handshakes from refresh, translation, summaries, reactions
    and video downloads.
    """

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._client = None
        self._lock = threading.RLock()
        self._closed = False

    def _run(self, coro):
        if self._closed:
            raise RuntimeError("Telegram service is closed")
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    async def _drop_client(self) -> None:
        if self._client is not None:
            try:
                await self._client.disconnect()
            except Exception:
                pass
            self._client = None

    async def _ensure_client(self):
        if self._client is not None and self._client.is_connected():
            return self._client
        await self._drop_client()
        self._client = await create_telegram_client()
        return self._client

    async def _call(self, coro_func, args, kwargs):
        try:
            client = await self._ensure_client()
        except NotAuthorizedError:
            await self._drop_client()
            raise
        try:
            return await coro_func(client, *args, **kwargs)
        except NotAuthorizedError:
            await self._drop_client()
            raise
        except Exception:
            if self._client is not None and not self._client.is_connected():
                await self._drop_client()
            raise

    def call(self, coro_func, *args, **kwargs):
        """Run coro_func(client, ...) on the shared client and wait for it."""
        with self._lock:
            return self._run(self._call(coro_func, args, kwargs))

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            try:
                self._run(self._drop_client())
            except Exception:
                pass
            self._closed = True
            try:
                self._loop.call_soon_threadsafe(self._loop.stop)
            except Exception:
                pass
        if self._thread.is_alive():
            self._thread.join(timeout=2)


_service: TelegramService | None = None
_service_lock = threading.Lock()


def get_telegram_service() -> TelegramService:
    """Return the process-wide Telegram client service."""
    global _service
    with _service_lock:
        if _service is None:
            _service = TelegramService()
        return _service


def close_telegram_service() -> None:
    """Disconnect the shared Telegram client and stop its event loop."""
    global _service
    with _service_lock:
        service = _service
        _service = None
    if service is not None:
        service.close()


def fetch_messages_with_photos_sync(
    chat: ChatInfo,
    max_msgs: int,
    only_unread: bool = True,
) -> tuple[list, dict]:
    """Fetch messages and inline photo bytes using the shared Telegram client."""
    async def _fetch(client):
        if only_unread:
            msgs = await fetch_unread_messages(client, chat, max_msgs)
        else:
            msgs = await fetch_last_messages(client, chat, max_msgs)
        photo_map = {}
        for msg in msgs:
            if not msg.photo:
                continue
            try:
                buf = io.BytesIO()
                await client.download_media(msg, buf)
                buf.seek(0)
                photo_map[msg.id] = buf.read()
            except Exception:
                photo_map[msg.id] = None
        return msgs, photo_map

    return get_telegram_service().call(_fetch)


# --- Translation ---


def _openai_client(
    api_key: str,
    base_url: str | None = None,
    headers: dict[str, str] | None = None,
):
    """Build an OpenAI client for any OpenAI-compatible provider."""
    from openai import OpenAI

    kwargs = {"api_key": api_key}
    if base_url:
        kwargs["base_url"] = base_url
    if headers:
        kwargs["default_headers"] = headers
    return OpenAI(**kwargs)


def _translate_batch(
    texts: list[str],
    api_key: str,
    model: str,
    base_url: str | None = None,
    headers: dict[str, str] | None = None,
) -> list[str]:
    """Translate a batch of texts via an OpenAI-compatible provider."""
    client = _openai_client(api_key, base_url, headers)

    from .i18n import get_language, language_name
    lang = get_language()
    target = language_name(lang)

    system = (
        "You are a professional translator. Your only job is to "
        f"translate texts from any language to {target}, "
        "without omitting anything, without summarizing, "
        "without adding comments. Translate each message in full."
    )

    user = f"Translate the following messages to {target}. Each one separately.\n\n"
    for i, t in enumerate(texts, 1):
        user += f"--- Message {i} ---\n{t}\n\n"
    user += (
        "Reply ONLY with a JSON object of the form: "
        '{"translations": ["translation 1", "translation 2", ...]} '
        "where each element is the full translation of the corresponding message. "
        f"If a message is already in {target}, keep it as-is. "
        "Translate ALL messages without exception."
    )

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=0.05,
            response_format={"type": "json_object"},
        )
    except Exception:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=0.05,
        )

    raw = resp.choices[0].message.content

    translations: list[str] = []
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            for val in data.values():
                if isinstance(val, list):
                    translations = val
                    break
        elif isinstance(data, list):
            translations = data
    except json.JSONDecodeError:
        pass

    if not translations:
        for line in raw.strip().split("\n"):
            line = line.strip()
            if not line or line.startswith("{") or line.startswith("}"):
                continue
            if line and line[0].isdigit():
                for sep in [". ", ") ", ". "]:
                    if sep in line[:6]:
                        line = line.split(sep, 1)[1]
                        break
            translations.append(line)

    return translations


def translate_messages(
    messages: list,
    api_key: str,
    model: str = MODEL,
    progress_callback: Callable[[int, int], None] | None = None,
    base_url: str | None = None,
    headers: dict[str, str] | None = None,
) -> list[MessageInfo]:
    """Translate messages in batches of 10. Returns list of MessageInfo. Test needed for bigger or smaller batchs"""
    BATCH_SIZE = 10
    texts = [m.text or "(media)" for m in messages]
    all_results: list[MessageInfo] = []
    total_batches = (len(texts) + BATCH_SIZE - 1) // BATCH_SIZE

    for batch_idx, start in enumerate(range(0, len(texts), BATCH_SIZE)):
        batch_texts = texts[start: start + BATCH_SIZE]
        batch_msgs = messages[start: start + BATCH_SIZE]

        batch_translations = _translate_batch(
            batch_texts, api_key, model, base_url=base_url, headers=headers
        )

        for i, msg in enumerate(batch_msgs):
            trans = batch_translations[i] if i < len(batch_translations) else "(translation error)"
            all_results.append(MessageInfo(msg, trans))

        if progress_callback:
            progress_callback(batch_idx + 1, total_batches)

    return all_results


# --- Mark as read ---

async def mark_as_read(client, chat_id: int, last_msg_id: int) -> None:
    chat = await client.get_entity(chat_id)
    if last_msg_id:
        await client.send_read_acknowledge(chat, max_id=last_msg_id)
    else:
        await client.send_read_acknowledge(chat, clear_mentions=True)


# --- Summary ---

SUMMARY_MODEL = os.environ.get("SUMMARY_MODEL", MODEL)
SUMMARY_BATCH_CHARS = int(os.environ.get("SUMMARY_BATCH_CHARS", "6000"))
SUMMARY_CONTEXT_DIR = Path(tempfile.gettempdir()) / "tg-translate-summary"
SUMMARY_CONTEXT_PATH = SUMMARY_CONTEXT_DIR / "context.jsonl"
try:
    SUMMARY_AGENT_MAX_CHARS = int(os.environ.get("SUMMARY_AGENT_MAX_CHARS", "60000"))
except ValueError:
    SUMMARY_AGENT_MAX_CHARS = 60000
SUMMARY_AGENT_WEB_SEARCH = os.environ.get("SUMMARY_AGENT_WEB_SEARCH", "1") != "0"

WEB_SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": (
            "Search the live web for current or recent information. Use it only "
            "when the answer needs information not present in DATA."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query",
                }
            },
            "required": ["query"],
        },
    },
}


def _message_link(chat: ChatInfo, msg_id: int) -> str:
    """Build a public Telegram message link, or '' when none exists.

    Private user chats and legacy basic groups have no t.me message links.
    Channel/supergroup ids look like -100<internal_id>; the /c/ URL uses
    only the internal id, so the -100 prefix must be stripped.
    """
    try:
        if not msg_id or chat.is_user:
            return ""
        if chat.username:
            return f"https://t.me/{chat.username}/{msg_id}"
        if not chat.is_channel:
            return ""
        chat_id = str(chat.id)
        if chat_id.startswith("-100"):
            chat_id = chat_id[4:]
        elif chat_id.startswith("-"):
            chat_id = chat_id[1:]
        return f"https://t.me/c/{chat_id}/{msg_id}"
    except Exception:
        return ""


def _message_line(msg, chat: ChatInfo) -> str:
    """Render a single Telethon message as a compact digest line."""
    time_str = "?"
    if msg.date:
        try:
            time_str = msg.date.strftime("%H:%M")
        except Exception:
            time_str = "?"
    name = None
    if msg.sender:
        name = (
            getattr(msg.sender, "first_name", None)
            or getattr(msg.sender, "title", None)
            or getattr(msg.sender, "username", None)
        )
    reactions = ""
    try:
        if msg.reactions and getattr(msg.reactions, "results", None):
            counts = [f"{r.reaction.emoticon}×{r.count}" for r in msg.reactions.results if getattr(r, "reaction", None) and hasattr(r.reaction, "emoticon")]
            if counts:
                reactions = " [reactions: " + ", ".join(counts) + "]"
    except Exception:
        pass
    text = (msg.text or "").strip()
    if not text:
        if msg.photo:
            text = "[photo]"
        elif msg.video:
            text = "[video]"
        elif getattr(msg, "document", None):
            text = "[document]"
        elif msg.sticker:
            text = "[sticker]"
        else:
            text = "[media]"
    link = _message_link(chat, msg.id or 0)
    cite = f"[#{msg.id}]({link})" if link else f"#{msg.id}"
    author = f" {name}:" if name else ":"
    return f"[{time_str}] {author} {text}{reactions} {cite}"


def clear_summary_context() -> None:
    """Remove the temporary summary context file."""
    try:
        SUMMARY_CONTEXT_PATH.unlink(missing_ok=True)
    except OSError:
        pass


def cleanup_summary_context(max_age: int = 86400) -> None:
    """Remove stale summary context files left by crashed runs."""
    try:
        if not SUMMARY_CONTEXT_DIR.exists():
            return
        now = time.time()
        for path in SUMMARY_CONTEXT_DIR.iterdir():
            try:
                if path.is_file() and now - path.stat().st_mtime > max_age:
                    path.unlink(missing_ok=True)
            except OSError:
                continue
    except OSError:
        pass


def save_summary_context(chat: ChatInfo, messages: list) -> None:
    """Persist exactly the messages that were used for a summary."""
    try:
        SUMMARY_CONTEXT_DIR.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(SUMMARY_CONTEXT_DIR, 0o700)
        except OSError:
            pass
        tmp = SUMMARY_CONTEXT_PATH.with_name(SUMMARY_CONTEXT_PATH.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            for msg in messages:
                sender = None
                if msg.sender:
                    sender = (
                        getattr(msg.sender, "first_name", None)
                        or getattr(msg.sender, "title", None)
                        or getattr(msg.sender, "username", None)
                    )
                record = {
                    "id": msg.id,
                    "date": msg.date.isoformat() if msg.date else "",
                    "sender": sender or "",
                    "text": msg.text or "",
                    "line": _message_line(msg, chat),
                }
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        os.replace(tmp, SUMMARY_CONTEXT_PATH)
        try:
            os.chmod(SUMMARY_CONTEXT_PATH, 0o600)
        except OSError:
            pass
    except Exception:
        pass


def load_summary_context() -> str:
    """Return the message lines saved for the active summary."""
    try:
        lines = []
        for raw in SUMMARY_CONTEXT_PATH.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            line = record.get("line")
            if line:
                lines.append(str(line))
        return "\n".join(lines)
    except OSError:
        return ""


def _decode_bing_url(url: str) -> str:
    """Decode Bing's /ck/a redirect wrapper into the real result URL."""
    url = html_lib.unescape(url)
    if "bing.com/ck/a" not in url:
        return url
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    encoded = query.get("u", [""])[0]
    if not encoded.startswith("a1"):
        return url
    encoded = encoded[2:]
    try:
        padded = encoded + "=" * (-len(encoded) % 4)
        return base64.urlsafe_b64decode(padded).decode("utf-8", "ignore")
    except Exception:
        return url


def web_search(query: str, max_results: int = 5) -> str:
    """Small dependency-free web search using Bing's HTML results."""
    query = (query or "").strip()[:400]
    if not query:
        return "No search query provided."
    try:
        url = "https://www.bing.com/search?" + urllib.parse.urlencode({
            "q": query,
            "setlang": "en",
        })
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120 Safari/537.36"
                ),
                "Accept-Language": "en-US,en;q=0.8",
            },
        )
        with urllib.request.urlopen(request, timeout=12) as response:
            page = response.read().decode("utf-8", "ignore")
        results = []
        for block in re.findall(r'<li class="b_algo".*?</li>', page, re.S):
            anchor = re.search(
                r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                block, re.S,
            )
            if not anchor:
                continue
            title = html_lib.unescape(re.sub(r"<[^>]+>", "", anchor.group(2))).strip()
            link = _decode_bing_url(anchor.group(1))
            snippet_match = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
            snippet = ""
            if snippet_match:
                snippet = html_lib.unescape(
                    re.sub(r"<[^>]+>", "", snippet_match.group(1))
                ).strip()
            results.append((title, link, snippet))
            if len(results) >= max_results:
                break
        if not results:
            return "No web results found."
        return "\n\n".join(
            f"{i}. {title}\n{link}\n{snippet}"
            for i, (title, link, snippet) in enumerate(results, 1)
        )
    except Exception as exc:
        return f"Web search failed: {exc}"


def ask_summary_agent(
    context_text: str,
    history: list[dict],
    question: str,
    api_key: str,
    model: str,
    base_url: str | None = None,
    headers: dict[str, str] | None = None,
    max_chars: int | None = None,
) -> str:
    """Answer a question using only the saved summary context.

    The history is trimmed first when the prompt approaches the configured
    character budget. The source context is always kept in the prompt.
    """
    try:
        budget = int(max_chars or SUMMARY_AGENT_MAX_CHARS)
    except (TypeError, ValueError):
        budget = SUMMARY_AGENT_MAX_CHARS

    data = (context_text or "").strip()
    data_budget = max(2000, budget - 4000)
    if len(data) > data_budget:
        data = data[:data_budget] + "\n[... context truncated for length ...]"

    system = (
        "You answer questions about a Telegram conversation. "
        "Use the DATA below as the primary source. Do not invent facts and do "
        "not infer things that are not supported by DATA or by web results. "
        "If the answer is not in DATA, say clearly that it is not available in "
        "the summarized messages. You may call the web_search tool only when "
        "the question needs current/live information that DATA does not contain "
        "(for example news, prices, today's events) or when the user explicitly "
        "asks you to check the web. Do not use web search for facts already in "
        "DATA. When web results are used, cite their URLs. When possible, cite "
        "the message id/link shown in DATA. Answer in the language of the question.\n\n"
        "DATA:\n"
        f"{data}"
    )

    cleaned_history = [
        {"role": item["role"], "content": item["content"]}
        for item in history
        if isinstance(item, dict)
        and item.get("role") in ("user", "assistant")
        and item.get("content")
    ]
    while cleaned_history and len(system) + len(question) + sum(
        len(item["content"]) for item in cleaned_history
    ) > budget:
        cleaned_history = cleaned_history[2:] if len(cleaned_history) >= 2 else []

    messages = [{"role": "system", "content": system}]
    messages.extend(cleaned_history)
    messages.append({"role": "user", "content": question})

    client = _openai_client(api_key, base_url, headers)
    use_tools = SUMMARY_AGENT_WEB_SEARCH
    tool_messages = list(messages)

    for step in range(4):
        request_kwargs = {
            "model": model,
            "messages": tool_messages,
            "temperature": 0.2,
        }
        if use_tools:
            request_kwargs["tools"] = [WEB_SEARCH_TOOL]
            request_kwargs["tool_choice"] = "auto"
        try:
            response = client.chat.completions.create(**request_kwargs)
        except Exception as exc:
            error = str(exc).lower()
            if use_tools and any(
                marker in error
                for marker in ("tool", "function", "unsupported", "not support")
            ):
                use_tools = False
                continue
            if cleaned_history and any(
                marker in error for marker in ("context", "token", "maximum")
            ):
                cleaned_history = []
                tool_messages = [
                    {"role": "system", "content": system},
                    {"role": "user", "content": question},
                ]
                continue
            raise

        message = response.choices[0].message
        tool_calls = getattr(message, "tool_calls", None)
        if not tool_calls:
            return (message.content or "").strip()
        if not use_tools or step >= 3:
            break

        assistant_message = {
            "role": "assistant",
            "content": message.content or "",
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.function.name,
                        "arguments": call.function.arguments,
                    },
                }
                for call in tool_calls
            ],
        }
        tool_messages.append(assistant_message)
        for call in tool_calls:
            if call.function.name == "web_search":
                try:
                    arguments = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    arguments = {}
                result = web_search(str(arguments.get("query", "")))
            else:
                result = f"Unknown tool: {call.function.name}"
            tool_messages.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": result[:8000],
            })

    response = client.chat.completions.create(
        model=model,
        messages=tool_messages,
        temperature=0.2,
    )
    return (response.choices[0].message.content or "").strip()


def _summary_targets(msg_count: int) -> tuple[int, int]:
    """Return (main_min, main_max) bullets for a chat of this size."""
    if msg_count <= 20:
        return 6, 10
    if msg_count <= 60:
        return 10, 15
    if msg_count <= 150:
        return 15, 25
    return 20, 35


def _summary_prompt(
    lang_code: str, lang_name: str, lines: list[str], phase: str, msg_count: int
) -> tuple[str, str]:
    """Return (system, user) for a digest chunk or for the final merge."""
    body = "\n\n".join(f"{i + 1}. {ln}" for i, ln in enumerate(lines))

    main_min, main_max = _summary_targets(msg_count)

    if phase == "map":
        system = (
            f"You are a Telegram chat analyst. Produce a `summary` for someone "
            f"who missed the chat. Use ONLY the provided messages — never invent.\n\n"
            f"Write in `{lang_name}` (`{lang_code}`). Quotations stay in source language.\n\n"
            "Rules:\n"
            "- Skip greetings, stickers, 'ok', lone emoji, unanswered questions.\n"
            "- One bullet = one concrete insight, not abstract summaries.\n"
            "- Cover ALL significant themes — scale depth to chat size.\n"
            "- Every bullet cites `[#<id>](link)` verbatim from the message lines.\n"
            "- Reactions signal important messages — prefer them.\n\n"
            "## TL;DR\n1-2 lines.\n\n"
            f"## Main\n{main_min}-{main_max} bullets: what's new/important + citation.\n\n"
            "## Ideas and Decisions\nProposals, decisions, action items. Skip if none.\n\n"
            "## Important messages\n"
            f"{'5-8' if msg_count >= 60 else '3-5'} most signal-rich with link + reason.\n\n"
            "Nothing valuable? Write 'Nothing valuable was discussed.' and stop.\n"
        )
        user = (
            "Analyze this Telegram chat and produce the `summary` report.\n\n"
            f"{body}"
        )
    else:  # reduce
        system = (
            "Merge these chunk summaries into ONE final report.\n"
            "Rules: de-duplicate (combine same-thought bullets, gather citations), "
            f"keep {main_min}-{main_max} Main bullets, preserve ## TL;DR / Main / Ideas / Important structure. "
            "TL;DR appears once. Keep numbers, names, [#N](link) verbatim.\n\n"
            f"Write in `{lang_name}` (`{lang_code}`). Quotations stay in source language."
        )
        user = f"Merge these chunk summaries into one final report:\n\n{body}"

    return system, user


def _summarize_chunk(
    lines: list[str],
    api_key: str,
    model: str,
    phase: str = "map",
    msg_count: int = 0,
    base_url: str | None = None,
    headers: dict[str, str] | None = None,
) -> str:
    """Send one chunk (or the merge of chunk digests) to the active provider."""
    from .i18n import get_language, language_name

    client = _openai_client(api_key, base_url, headers)
    lang = get_language()

    system, user = _summary_prompt(lang, language_name(lang), lines, phase, msg_count)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0.3,
    )
    return resp.choices[0].message.content or ""


def summarize_chat_sync(
    chat: ChatInfo,
    api_key: str,
    model: str = SUMMARY_MODEL,
    max_msgs: int = MAX_PER_CHAT,
    only_unread: bool = True,
    progress_callback: Callable[[int, int], None] | None = None,
    base_url: str | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[str, int]:
    """Sync wrapper: summarize messages for a chat via OpenAI.

    Returns (report_text, message_count). Empty report on no messages.
    """
    clear_summary_context()

    async def _fetch(client):
        if only_unread:
            return await fetch_unread_messages(client, chat, max_msgs)
        return await fetch_last_messages(client, chat, max_msgs)

    msgs = get_telegram_service().call(_fetch)
    if not msgs:
        return "", 0

    # Keep exactly the messages used by the summary for the follow-up agent.
    save_summary_context(chat, msgs)

    digests: list[str] = []
    chunk: list[str] = []
    chunk_chars = 0
    total = len(msgs)
    done = 0
    for msg in msgs:
        line = _message_line(msg, chat)
        chunk.append(line)
        chunk_chars += len(line) + 1
        done += 1
        if chunk_chars >= SUMMARY_BATCH_CHARS:
            digests.append(_summarize_chunk(
                chunk, api_key, model, phase="map", msg_count=total,
                base_url=base_url, headers=headers,
            ))
            chunk, chunk_chars = [], 0
            if progress_callback:
                progress_callback(done, total)
    if chunk:
        digests.append(_summarize_chunk(
            chunk, api_key, model, phase="map", msg_count=total,
            base_url=base_url, headers=headers,
        ))
    if progress_callback:
        progress_callback(total, total)

    if len(digests) == 1:
        return digests[0], total

    merged = _summarize_chunk(
        digests, api_key, model, phase="reduce", msg_count=total,
        base_url=base_url, headers=headers,
    )
    return merged, total


def list_chats_sync(only_unread=True) -> list[ChatInfo]:
    """Sync wrapper: list all chats.

    If only_unread=False, all dialogs are returned (including fully read ones).
    """
    return get_telegram_service().call(get_unread_chats, only_unread=only_unread)


def translate_chat_sync(
    chat: ChatInfo,
    api_key: str,
    model: str = MODEL,
    max_msgs: int = MAX_PER_CHAT,
    only_unread: bool = True,
    progress_callback: Callable[[int, int], None] | None = None,
    base_url: str | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[list[MessageInfo], float]:
    """Sync wrapper: translate messages for a chat.

    If only_unread=True, translate only unread messages.
    If only_unread=False, translate last X messages regardless of read status.
    Returns (messages, est_cost).
    """
    async def _fetch(client):
        if only_unread:
            return await fetch_unread_messages(client, chat, max_msgs)
        return await fetch_last_messages(client, chat, max_msgs)

    msgs = get_telegram_service().call(_fetch)
    if not msgs:
        return [], 0.0
    results = translate_messages(
        msgs, api_key, model, progress_callback,
        base_url=base_url, headers=headers,
    )
    total_chars = sum(len(m.text or "") for m in msgs)
    est_cost = (total_chars / 4 / 1000) * 0.00015
    return results, est_cost


def mark_read_sync(chat: ChatInfo, last_msg_id: int) -> None:
    """Sync wrapper: mark messages as read."""
    get_telegram_service().call(mark_as_read, chat.id, last_msg_id)



from pathlib import Path

_VIDEO_TEMP = Path(tempfile.gettempdir()) / "tg-translate-videos"

def _ensure_video_dir():
    _VIDEO_TEMP.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for f in _VIDEO_TEMP.iterdir():
        if f.is_file() and now - f.stat().st_mtime > 259200:
            f.unlink()


def _cached_video(msg_id: int) -> str | None:
    """Return an already downloaded video for this message, if valid."""
    try:
        _ensure_video_dir()
        for cached in sorted(
            _VIDEO_TEMP.glob(f"{msg_id}_*"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        ):
            try:
                if cached.is_file() and cached.stat().st_size > 0:
                    return str(cached)
            except OSError:
                continue
    except OSError:
        pass
    return None


async def download_video(client, msg) -> str | None:
    if not msg.video:
        return None
    size = getattr(msg.video, "size", 0) or 0
    if size > 50 * 1024 * 1024:
        return None
    cached = _cached_video(msg.id)
    if cached:
        return cached

    ext = ".mp4"
    if msg.video.mime_type:
        em = {"video/mp4": ".mp4", "video/quicktime": ".mov", "video/x-matroska": ".mkv", "video/webm": ".webm"}
        ext = em.get(msg.video.mime_type, ".mp4")
    fname = f"{msg.id}_{int(time.time())}{ext}"
    path = str(_VIDEO_TEMP / fname)
    await client.download_media(msg, path)
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        try:
            os.remove(path)
        except OSError:
            pass
        return None
    return path

async def send_reaction(client, chat_id, msg_id, reaction):
    from telethon.tl.functions.messages import SendReactionRequest
    from telethon.tl.types import ReactionEmoji
    await client(SendReactionRequest(peer=chat_id, msg_id=msg_id, reaction=[ReactionEmoji(emoticon=reaction)]))

def download_video_sync(msg) -> str | None:
    # Cached videos do not need a Telegram connection at all.
    cached = _cached_video(getattr(msg, "id", 0))
    if cached:
        return cached
    return get_telegram_service().call(download_video, msg)

def send_reaction_sync(chat_id, msg_id, reaction):
    get_telegram_service().call(send_reaction, chat_id, msg_id, reaction)


def check_env() -> tuple[bool, str]:
    """Check if required environment variables are set. Returns (is_ok, message)."""
    missing = []
    if not os.environ.get("TG_API_ID") or not os.environ.get("TG_API_HASH"):
        missing.append("TG_API_ID / TG_API_HASH (https://my.telegram.org)")
    provider = get_provider()
    if not get_api_key(provider):
        missing.append(f"{provider.api_key_env} ({provider.name})")

    if missing:
        return False, "Missing:\n" + "\n".join(f"  * {m}" for m in missing)
    return True, "OK"
