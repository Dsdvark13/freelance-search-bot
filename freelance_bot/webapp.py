"""HTTP-сервер Mini App: данные пользователей доступны только с подписью Telegram."""
import asyncio
import hashlib
import hmac
import json
import logging
import re
import time
from dataclasses import asdict
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import parse_qsl, urlsplit

from .billing import TERMS_VERSION
from .config import ConfigError
from .matching import parse_terms
from .service import Radar
from .skills import catalog, preferences, profile_keywords
from .telegram import TelegramError


ASSETS = Path(__file__).resolve().parent.parent / "web"
LOGGER = logging.getLogger(__name__)


class AuthError(ValueError):
    pass


def validate_init_data(raw: str, token: str, now: Optional[float] = None) -> Dict:
    if not raw or len(raw) > 16000 or not token:
        raise AuthError("Открой приложение через кнопку в Telegram-боте.")
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True, max_num_fields=30)
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError
        supplied = fields.pop("hash")
        if len(supplied) != 64:
            raise ValueError
        check = "\n".join("{}={}".format(key, value) for key, value in sorted(fields.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(supplied, expected):
            raise ValueError
        auth_date = int(fields["auth_date"])
        current = time.time() if now is None else now
        if auth_date < current - 3600 or auth_date > current + 30:
            raise ValueError
        user = json.loads(fields["user"])
        if (not isinstance(user, dict) or type(user.get("id")) is not int
                or user["id"] <= 0 or user.get("is_bot")):
            raise ValueError
        return {"id": user["id"], "first_name": str(user.get("first_name", "Фрилансер"))[:80]}
    except (ValueError, KeyError, TypeError):
        raise AuthError("Сессия истекла или не подтверждена Telegram. Закрой приложение и открой заново.") from None


class MiniApp:
    def __init__(self, radar: Radar, demo: bool = False, bot_username: str = "") -> None:
        self.radar = radar
        self.storage = radar.storage
        self.settings = radar.settings
        self.demo = demo
        self.bot_username = bot_username if re.fullmatch(r"[A-Za-z0-9_]{5,32}", bot_username) else ""

    def authenticate(self, headers: Dict) -> Dict:
        if self.demo:
            return {"id": 42, "first_name": "Фрилансер"}
        authorization = headers.get("authorization", "")
        if not authorization.startswith("tma "):
            raise AuthError("Открой приложение через Telegram-бота.")
        return validate_init_data(authorization[4:], self.settings.token)

    def profile_data(self, profile) -> Dict:
        return {"directions": profile.directions, "skill_ids": profile.skill_ids,
                "about": profile.about, "keywords": profile_keywords(profile), "excluded": profile.excluded,
                "min_budget": profile.min_budget, "enabled": profile.enabled, "extra_keywords": profile.extra_keywords}

    def source_data(self) -> list:
        return [{"id": source.id, "name": source.name, "kind": source.kind,
                 "last_success": self.storage.source_state(source).get("last_success"),
                 "error": self.storage.source_state(source).get("error")}
                for source in self.settings.sources]

    async def api(self, path: str, body: Dict, headers: Dict) -> Dict:
        user = self.authenticate(headers)
        chat_id = user["id"]
        profile = self.storage.ensure_user(chat_id)
        if path == "/api/session":
            status = self.radar.billing.status(chat_id)
            if self.demo:
                status["payments_available"] = False
            return {"user": user, "profile": self.profile_data(profile), "plan": status,
                    "catalog": catalog(), "sources": self.source_data(), "demo": self.demo}
        if path == "/api/profile":
            directions = body.get("directions", [])
            skills = body.get("skill_ids", [])
            extras = body.get("extra_keywords", [])
            if any(not isinstance(value, list) or len(value) > maximum or any(not isinstance(item, str) for item in value)
                   for value, maximum in ((directions, 8), (skills, 50), (extras, 20))):
                raise ValueError("Неверный список направлений или навыков.")
            budget = body.get("min_budget", 0)
            if type(budget) is not int or not 0 <= budget <= 100000000:
                raise ValueError("Бюджет: целое число от 0 до 100 000 000 ₽.")
            excluded = body.get("excluded", "")
            if not isinstance(excluded, str) or len(excluded) > 1500:
                raise ValueError("Слишком длинный список исключений.")
            values = preferences(directions, skills, body.get("about", ""), extras)
            profile = self.storage.save_preferences(chat_id, values, budget,
                                                    parse_terms(excluded) if excluded.strip() else ())
            return {"profile": self.profile_data(profile)}
        if path == "/api/jobs":
            matches, locked = await self.radar.visible_matches(chat_id)
            status = self.radar.billing.status(chat_id)
            if self.demo:
                status["payments_available"] = False
            return {"jobs": [{**asdict(job), "matched": terms} for job, terms in matches],
                    "locked_count": locked, "plan": status, "sources": self.source_data()}
        if path == "/api/notifications":
            enabled = body.get("enabled")
            if not isinstance(enabled, bool):
                raise ValueError("Укажи состояние уведомлений.")
            if profile.enabled != enabled:
                profile = self.storage.update_user(chat_id, "enabled", enabled)
            return {"profile": self.profile_data(profile)}
        if path == "/api/invoice":
            if self.demo:
                raise ValueError("В демоверсии платежи отключены.")
            if body.get("terms_version") != TERMS_VERSION:
                raise ValueError("Условия изменились. Обнови приложение перед оплатой.")
            url = await self.radar.billing.create_invoice(chat_id, agreed=body.get("agreed") is True)
            return {"url": url}
        if path == "/api/cancel-subscription":
            if self.demo:
                raise ValueError("В демоверсии нет реальной подписки.")
            await self.radar.billing.cancel(chat_id)
            return {"plan": self.radar.billing.status(chat_id)}
        raise ValueError("Неизвестная команда приложения.")

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        status = 200
        content_type = "application/json; charset=utf-8"
        try:
            header_bytes = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            if len(header_bytes) > 20000:
                raise ValueError("Слишком длинный запрос.")
            lines = header_bytes.decode("iso-8859-1").split("\r\n")
            method, target, version = lines[0].split(" ", 2)
            headers = {}
            for line in lines[1:]:
                if not line:
                    continue
                name, separator, value = line.partition(":")
                if not separator or name.lower() in headers:
                    raise ValueError("Неверные заголовки запроса.")
                headers[name.lower()] = value.strip()
            path = urlsplit(target).path
            length = int(headers.get("content-length", "0"))
            if length < 0 or length > 32000 or "transfer-encoding" in headers:
                raise ValueError("Неверная длина запроса.")
            if method == "GET" and path == "/health":
                result = {"ok": True, "service": "freelance-radar-miniapp"}
                data = json.dumps(result).encode()
            elif method == "GET" and path == "/api/launch":
                data = json.dumps({"demo": self.demo, "bot_url": "https://t.me/" + self.bot_username if self.bot_username else None}).encode()
            elif method == "GET" and path in ("/", "/index.html", "/app.js", "/styles.css", "/icon.svg"):
                files = {"/": ("index.html", "text/html"), "/index.html": ("index.html", "text/html"),
                         "/app.js": ("app.js", "text/javascript"), "/styles.css": ("styles.css", "text/css"),
                         "/icon.svg": ("icon.svg", "image/svg+xml")}
                filename, content_type = files[path]
                data = (ASSETS / filename).read_bytes()
                content_type += "; charset=utf-8"
            elif method == "POST" and path.startswith("/api/"):
                origin = headers.get("origin")
                expected = self.settings.webapp_url
                if origin and not self.demo and expected:
                    parsed = urlsplit(expected)
                    if origin != "{}://{}".format(parsed.scheme, parsed.netloc):
                        raise AuthError("Этот адрес приложения не разрешён.")
                if not headers.get("content-type", "").startswith("application/json"):
                    raise ValueError("Ожидается JSON.")
                raw = await asyncio.wait_for(reader.readexactly(length), 10)
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise ValueError("Ожидается объект JSON.")
                result = await self.api(path, body, headers)
                data = json.dumps(result, ensure_ascii=False).encode()
            else:
                status, data = 404, b'{"error":"Not found"}'
        except AuthError as exc:
            status, data = 401, json.dumps({"error": str(exc)}, ensure_ascii=False).encode()
        except (ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError) as exc:
            status, data = 400, json.dumps({"error": str(exc) if isinstance(exc, ValueError) else "Неверный запрос."}, ensure_ascii=False).encode()
        except TelegramError:
            status, data = 503, json.dumps({"error": "Telegram временно недоступен. Попробуй ещё раз."}, ensure_ascii=False).encode()
        except Exception as exc:
            LOGGER.error("Ошибка Mini App: %s", type(exc).__name__)
            status, data = 500, b'{"error":"Server error"}'
        try:
            reason = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 404: "Not Found",
                      500: "Internal Server Error", 503: "Service Unavailable"}[status]
            headers_out = (
                "HTTP/1.1 {} {}\r\nContent-Type: {}\r\nContent-Length: {}\r\n"
                "Connection: close\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n"
                "Referrer-Policy: no-referrer\r\n"
                "Content-Security-Policy: default-src 'self'; script-src 'self' https://telegram.org; "
                "style-src 'self'; img-src 'self' data:; connect-src 'self'; "
                "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org\r\n\r\n"
            ).format(status, reason, content_type, len(data))
            writer.write(headers_out.encode() + data)
            await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError):
                pass


async def start_server(app: MiniApp, host: str, port: int):
    if app.demo and host not in ("127.0.0.1", "::1"):
        raise ConfigError("Демонстрацию можно запускать только на локальном адресе.")
    try:
        server = await asyncio.start_server(app.handle, host, port, limit=20000)
    except OSError:
        raise ConfigError("Не удалось запустить Mini App на {}:{}. Проверь, что порт свободен.".format(host, port)) from None
    LOGGER.info("Mini App слушает %s:%s", host, port)
    return server
