"""Кнопки запуска Telegram Mini App: всегда открывают WebView внутри Telegram."""
from urllib.parse import urlencode

from .config import ConfigError


SCREENS = {"feed", "skills", "plan"}


def app_url(base: str, screen: str = "feed") -> str:
    if screen not in SCREENS:
        raise ValueError("Неизвестный экран Mini App.")
    return base.rstrip("/") + "/?" + urlencode({"screen": screen})


def app_markup(base: str, screen: str = "feed") -> dict:
    return {"inline_keyboard": [[{"text": "Открыть приложение", "web_app": {"url": app_url(base, screen)}}]]}


def app_menu(base: str) -> dict:
    return {"type": "web_app", "text": "Открыть приложение", "web_app": {"url": base}}


async def connect_menu(telegram, base: str) -> None:
    await telegram.call("setChatMenuButton", menu_button=app_menu(base))
    result = await telegram.call("getChatMenuButton")
    actual_url = result.get("web_app", {}).get("url", "") if isinstance(result, dict) else ""
    if not isinstance(result, dict) or result.get("type") != "web_app" or actual_url.rstrip("/") != base.rstrip("/"):
        raise ConfigError("Telegram не подтвердил кнопку Mini App. Попробуй подключить приложение ещё раз.")
