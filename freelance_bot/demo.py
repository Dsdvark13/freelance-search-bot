import tempfile
import time
from dataclasses import replace
from pathlib import Path

from .config import Settings, Source
from .feeds import FeedResult
from .models import Job
from .service import Radar
from .storage import Storage
from .webapp import MiniApp, start_server


class PreviewTelegram:
    async def send(self, *args, **kwargs):
        return {}

    async def call(self, *args, **kwargs):
        raise ValueError("В демоверсии нет подключения к Telegram.")


async def run_web_demo(settings: Settings) -> None:
    sources = (Source("demo-fl", "FL.ru", "https://example.com/fl"),
               Source("demo-workspace", "Workspace", "https://example.com/workspace"),
               Source("demo-kwork", "Kwork", "https://example.com/kwork"))
    examples = (
        (0, "Telegram-бот для студии керамики", "Бот на Python: запись на занятия, календарь и напоминания. Есть готовые тексты и сценарии.", 25000),
        (2, "Автоматизация отчётов в Google Sheets", "Собирать показатели из CRM в таблицы. Нужен специалист по n8n или Make и API-интеграциям.", 12000),
        (1, "Интерфейс личного кабинета в Figma", "Нужен UI/UX-дизайнер: продумать сценарии и создать дизайн пяти экранов веб-сервиса.", 45000),
        (2, "Бот для небольшого интернет-магазина", "Создать Telegram-бота с каталогом и заявками на Python. Товары и описание уже подготовлены.", 18000),
        (0, "Оптимизация базы данных PostgreSQL", "Проверить SQL-запросы, добавить индексы и подготовить план миграции. Схема базы предоставляется.", 30000),
        (1, "Интеграция CRM с сайтом и Telegram", "Автоматизация: передавать заявки с сайта через API в CRM и отправлять уведомления команде.", 22000),
        (0, "Дизайн презентации образовательного курса", "Оформить презентацию из 20 слайдов. Нужен аккуратный дизайн и единый визуальный стиль.", 14000),
        (2, "Лендинг на Tilda для цветочной мастерской", "Собрать адаптивный сайт на Tilda. Нужен дизайнер с опытом вёрстки в Zero Block.", 28000),
        (1, "Дашборд продаж в Power BI", "Аналитика по выгрузке продаж: очистка данных в Excel, визуализация показателей и фильтры.", 35000),
        (0, "Монтаж видео для мастерской", "Смонтировать три коротких ролика Reels из готовых материалов. Требуются субтитры и работа со звуком.", 8000),
        (2, "Статьи для блога о городской среде", "Нужен копирайтер: три статьи по готовым темам, редактура и проверка фактов.", 9000),
        (1, "Python-скрипт для обработки данных", "Автоматизация обработки CSV на Python и pandas. На выходе — таблица с результатами и короткая инструкция.", 16000),
    )
    with tempfile.TemporaryDirectory(prefix="radar-demo-") as directory:
        demo_settings = replace(settings, token="", database_path=Path(directory) / "demo.sqlite3",
                                sources=sources, webapp_host="127.0.0.1", webapp_url="")
        storage = Storage(demo_settings.database_path)
        try:
            now = time.time()
            for source_index, source in enumerate(sources):
                jobs = tuple(Job("demo-{}".format(index), source.key, source.name, title, description,
                                 "https://example.com/demo-{}".format(index), published_at=now - index * 480,
                                 budget_amount=budget, budget_currency="RUB",
                                 budget_label="{:,} ₽".format(budget).replace(",", " "))
                             for index, (group, title, description, budget) in enumerate(examples) if group == source_index)
                storage.ingest(source, FeedResult(jobs))
            radar = Radar(demo_settings, storage, PreviewTelegram())
            server = await start_server(MiniApp(radar, demo=True), "127.0.0.1", settings.webapp_port)
            print("Демо Mini App: http://127.0.0.1:{}/".format(settings.webapp_port), flush=True)
            print("Тестовые заказы; реальные платежи и рассылка отключены. Ctrl+C — остановить.", flush=True)
            async with server:
                await server.serve_forever()
        finally:
            storage.close()
