import asyncio
import json
import time
from typing import Any, Dict, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class TelegramError(Exception):
    def __init__(self, method: str, code: int = 0, retry_after: int = 0) -> None:
        self.code = code
        self.retry_after = retry_after
        # URL содержит токен: исходные сетевые исключения не попадают в логи.
        super().__init__("Telegram {}: ошибка {}".format(method, code or "сети"))


class Telegram:
    def __init__(self, token: str, timeout: int = 20) -> None:
        self._base = "https://api.telegram.org/bot" + token + "/"
        self.timeout = timeout
        self._send_lock: Optional[asyncio.Lock] = None
        self._last_send = 0.0
        self._per_chat: Dict[int, float] = {}
        self._not_before = 0.0

    def _request(self, method: str, payload: Dict[str, Any]) -> Any:
        timeout = max(self.timeout, int(payload.get("timeout", 0)) + 10)
        try:
            request = Request(self._base + method,
                              data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                              headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urlopen(request, timeout=timeout) as response:
                    raw = response.read(4 * 1024 * 1024)
            except HTTPError as exc:
                raw = exc.read(65536)
                try:
                    error = json.loads(raw)
                    retry = int(error.get("parameters", {}).get("retry_after", 0))
                except (ValueError, TypeError, AttributeError):
                    retry = 0
                raise TelegramError(method, exc.code, retry) from None
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise TelegramError(method)
            if not result.get("ok"):
                raise TelegramError(method, int(result.get("error_code", 0)),
                                    int(result.get("parameters", {}).get("retry_after", 0)))
            return result["result"]
        except TelegramError:
            raise
        except (URLError, OSError, ValueError, KeyError, TypeError):
            raise TelegramError(method) from None

    async def call(self, method: str, **payload: Any) -> Any:
        if self._not_before > time.monotonic():
            await asyncio.sleep(self._not_before - time.monotonic())
        try:
            return await asyncio.to_thread(self._request, method, payload)
        except TelegramError as exc:
            if exc.retry_after:
                self._not_before = time.monotonic() + exc.retry_after
            raise

    async def send(self, chat_id: int, text: str, reply_markup: Optional[Dict] = None) -> Any:
        if self._send_lock is None:
            self._send_lock = asyncio.Lock()
        async with self._send_lock:
            now = time.monotonic()
            wait = max(self._last_send + 0.04, self._per_chat.get(chat_id, 0) + 1.05) - now
            if wait > 0:
                await asyncio.sleep(wait)
            result = await self.call(
                "sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
                link_preview_options={"is_disabled": True}, **({"reply_markup": reply_markup} if reply_markup else {}))
            self._last_send = time.monotonic()
            self._per_chat[chat_id] = self._last_send
            if len(self._per_chat) > 10000:
                cutoff = self._last_send - 60
                self._per_chat = {key: value for key, value in self._per_chat.items() if value > cutoff}
            return result
