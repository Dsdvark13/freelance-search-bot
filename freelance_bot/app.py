import asyncio
import logging
from dataclasses import replace

from .config import ConfigError, Settings
from .handlers import Handlers
from .service import Radar
from .storage import Storage
from .telegram import Telegram, TelegramError
from .webapp import MiniApp, start_server
from .miniapp import connect_menu
from .tunnel import start_tunnel


LOGGER = logging.getLogger(__name__)
COMMANDS = [
    {"command": "start", "description": "Начать и настроить профиль"},
    {"command": "find", "description": "Найти подходящие заказы"},
    {"command": "app", "description": "Открыть мини-приложение"},
    {"command": "directions", "description": "Выбрать направления работы"},
    {"command": "about", "description": "Описать навыки своими словами"},
    {"command": "subscribe", "description": "Подписка Радар Pro"},
    {"command": "unsubscribe", "description": "Отключить продление подписки"},
    {"command": "terms", "description": "Условия подписки"},
    {"command": "paysupport", "description": "Помощь с оплатой"},
    {"command": "skills", "description": "Настроить навыки"},
    {"command": "exclude", "description": "Исключить слова"},
    {"command": "budget", "description": "Минимальный бюджет в рублях"},
    {"command": "profile", "description": "Мои настройки"},
    {"command": "sources", "description": "Состояние площадок"},
    {"command": "pause", "description": "Пауза уведомлений"},
    {"command": "resume", "description": "Включить уведомления"},
    {"command": "cancel", "description": "Отменить ввод"},
    {"command": "help", "description": "Справка"},
    {"command": "delete", "description": "Удалить мой профиль"},
]


async def poll(telegram: Telegram, storage: Storage, handlers: Handlers) -> None:
    offset = storage.get_offset()
    while True:
        try:
            updates = await telegram.call("getUpdates", timeout=25,
                                          allowed_updates=["message", "callback_query", "pre_checkout_query", "subscription"],
                                          **({"offset": offset} if offset is not None else {}))
            for update in updates:
                try:
                    await handlers.dispatch(update)
                except TelegramError as exc:
                    if exc.code != 403:
                        raise
                    message = update.get("message", {})
                    chat_id = message.get("chat", {}).get("id")
                    if isinstance(chat_id, int) and storage.get_user(chat_id):
                        storage.update_user(chat_id, "enabled", False)
                offset = update["update_id"] + 1
                storage.set_offset(offset)
        except TelegramError as exc:
            if exc.code in (401, 409):
                raise
            LOGGER.warning("Приём команд временно недоступен: %s", exc)
            await asyncio.sleep(max(5, exc.retry_after))


async def run(settings: Settings, telegram_mode: bool = False) -> None:
    if not settings.token:
        raise ConfigError("Не задан BOT_TOKEN. Скопируй .env.example в .env и добавь токен от @BotFather.")
    telegram = Telegram(settings.token, settings.request_timeout)
    me = await telegram.call("getMe")
    webhook = await telegram.call("getWebhookInfo")
    if webhook.get("url"):
        raise ConfigError("У бота уже настроен webhook. Используй отдельного бота или отключи webhook перед запуском.")
    storage = Storage(settings.database_path)
    radar = Radar(settings, storage, telegram)
    handlers = Handlers(radar)
    LOGGER.info("Токен @%s проверен. Подготавливаю запуск Mini App.", me.get("username", "bot"))
    tasks = []
    server = None
    tunnel = None
    previous_menu = None
    try:
        miniapp = MiniApp(radar, bot_username=me.get("username", ""))
        server = await start_server(miniapp, settings.webapp_host, settings.webapp_port)
        if telegram_mode and not settings.webapp_url:
            LOGGER.info("Подключаю временный HTTPS-адрес Mini App…")
            tunnel = await start_tunnel(settings.webapp_port, settings.tunnel_provider)
            LOGGER.info("Временный HTTPS-адрес: %s", tunnel.url)
            settings = replace(settings, webapp_url=tunnel.url)
            radar.settings = settings
            radar.billing.settings = settings
            miniapp.settings = settings
            previous_menu = await telegram.call("getChatMenuButton")
        await telegram.call("setMyCommands", commands=COMMANDS)
        if settings.webapp_url:
            try:
                await connect_menu(telegram, settings.webapp_url)
                LOGGER.info("Кнопка меню Mini App подтверждена Telegram.")
            except ConfigError:
                LOGGER.warning("Кнопка меню ещё не подтверждена; Mini App доступен через /start и /app.")
            LOGGER.info("Mini App готов: @%s → /start → Открыть приложение.", me.get("username", "bot"))
        tasks = [asyncio.create_task(radar.run()), asyncio.create_task(poll(telegram, storage, handlers)),
                 asyncio.create_task(server.serve_forever())]
        if tunnel:
            tasks.append(asyncio.create_task(tunnel.watch()))
        LOGGER.info("Бот запущен. Ctrl+C — остановить.")
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if server:
            server.close()
            await server.wait_closed()
        if tunnel:
            await tunnel.close()
            if isinstance(previous_menu, dict):
                try:
                    await telegram.call("setChatMenuButton", menu_button=previous_menu)
                except TelegramError:
                    LOGGER.warning("Не удалось восстановить прежнюю кнопку меню после остановки.")
        storage.close()
