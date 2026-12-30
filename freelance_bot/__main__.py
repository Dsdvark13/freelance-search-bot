import argparse
import asyncio
import logging
import sys

from .app import run
from .config import ConfigError, Settings, Source
from .feeds import FeedError, fetch_feed, parse_feed
from .formatting import job_card
from .matching import match_job
from .models import Profile
from .telegram import TelegramError
from .kwork import fetch_kwork


def demo() -> None:
    source = Source("demo", "Демонстрационный источник", "https://example.com/feed.xml")
    feed = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Демонстрация</title><item>
      <title>Разработать Telegram-бота на Python (Бюджет: 25 000 ₽)</title>
      <link>https://example.com/demo-order</link>
      <description>Нужен бот для записи клиентов и напоминаний о встречах.</description>
      <category>Разработка ботов</category>
    </item></channel></rss>""".encode("utf-8")
    profile = Profile(chat_id=1, keywords=("python", "бот"), min_budget=10000)
    job = parse_feed(feed, source)[0]
    terms = match_job(job, profile)
    print("ДЕМОНСТРАЦИЯ: вымышленный заказ, без Telegram и без сети.\n")
    print(job_card(job, terms).replace("<b>", "").replace("</b>", ""))
    print("\nСовпадение найдено. Для реального запуска выполни инструкцию в README.md.")


async def check_sources(settings: Settings) -> int:
    async def check(source: Source) -> bool:
        try:
            fetcher = fetch_kwork if source.kind == "kwork" else fetch_feed
            result = await asyncio.to_thread(fetcher, source, settings.request_timeout)
            print("OK: {} — {} заказов".format(source.name, len(result.jobs)))
            return True
        except FeedError as exc:
            print("ОШИБКА: {} — {}".format(source.name, exc), file=sys.stderr)
            return False
    results = await asyncio.gather(*(check(source) for source in settings.sources))
    return 0 if all(results) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Telegram-бот для поиска открытых фриланс-заказов")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="Демонстрация без токена и доступа к сети")
    mode.add_argument("--check-sources", action="store_true", help="Проверить живые RSS-ленты без токена")
    mode.add_argument("--web-demo", action="store_true", help="Открыть локальную демонстрацию Mini App без платежей")
    mode.add_argument("--telegram", action="store_true", help="Запустить Mini App внутри бота (режим по умолчанию)")
    mode.add_argument("--install-tunnel", action="store_true", help="Установить официальный cloudflared для локального запуска в Telegram")
    arguments = parser.parse_args()
    try:
        if arguments.demo:
            demo()
            return 0
        if arguments.install_tunnel:
            from .tunnel import install_cloudflared
            install_cloudflared()
            return 0
        settings = Settings.load()
        logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(message)s")
        if arguments.check_sources:
            return asyncio.run(check_sources(settings))
        if arguments.web_demo:
            from .demo import run_web_demo
            asyncio.run(run_web_demo(settings))
            return 0
        asyncio.run(run(settings, telegram_mode=True))
        return 0
    except (ConfigError, FeedError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except TelegramError as exc:
        print(str(exc), file=sys.stderr)
        if exc.code == 401:
            print("Проверь токен в .env.", file=sys.stderr)
        elif exc.code == 409:
            print("Останови другую копию бота и проверь, что webhook отключён.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nБот остановлен.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
