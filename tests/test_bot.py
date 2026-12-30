import json
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from freelance_bot.config import ConfigError, Settings, Source, load_sources, read_env
from freelance_bot.feeds import FeedError, FeedResult, canonical_url, extract_budget, parse_feed
from freelance_bot.formatting import job_card
from freelance_bot.handlers import Handlers
from freelance_bot.matching import contains, match_job, parse_terms
from freelance_bot.models import Job, Profile
from freelance_bot.service import Radar
from freelance_bot.storage import Storage
from freelance_bot.telegram import Telegram, TelegramError


SOURCE = Source("test", "Тестовая площадка", "https://example.com/feed.xml")
RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Тестовая лента</title><item>
  <title>Сделать Telegram-бота на Python (Бюджет: 15 000 ₽)</title>
  <link>https://example.com/jobs/1?utm_source=rss&amp;ref=feed#comments</link>
  <description><![CDATA[<p>Запись клиентов.</p><p>Интеграция с календарём.</p><script>bad()</script>]]></description>
  <category>Разработка ботов</category><pubDate>Mon, 14 Dec 2026 09:00:00 GMT</pubDate>
</item><item><title>Безопасность ссылок</title><link>javascript:alert(1)</link></item>
</channel></rss>""".encode("utf-8")


def make_job(identifier="new", **kwargs):
    return replace(Job(identifier, SOURCE.key, SOURCE.name, "Бот на Python", "Запись клиентов",
                       "https://example.com/jobs/" + identifier, published_at=time.time()), **kwargs)


class FeedTests(unittest.TestCase):
    def test_rss_parses_text_budget_date_and_safe_url(self):
        jobs = parse_feed(RSS, SOURCE)
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.budget_amount, 15000)
        self.assertEqual(job.budget_currency, "RUB")
        self.assertEqual(job.url, "https://example.com/jobs/1?ref=feed")
        self.assertIn("Запись клиентов.\nИнтеграция", job.description)
        self.assertNotIn("bad", job.description)
        self.assertIsNotNone(job.published_at)

    def test_atom_handles_namespaces_relative_links_and_xhtml(self):
        atom = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>Python API</title><link href="/jobs/2"/>
        <updated>2026-12-14T12:00:00+03:00</updated>
        <content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml"><p>First</p><p>Second</p></div></content>
        <category term="Backend"/></entry></feed>'''
        job = parse_feed(atom, SOURCE)[0]
        self.assertEqual(job.url, "https://example.com/jobs/2")
        self.assertEqual(job.description, "First Second")
        self.assertEqual(job.categories, ("Backend",))

    def test_empty_valid_feed_is_accepted(self):
        self.assertEqual(parse_feed(b"<rss><channel/></rss>", SOURCE), [])

    def test_duplicate_links_are_collapsed(self):
        item = "<item><title>Python</title><link>https://example.com/1</link></item>"
        self.assertEqual(len(parse_feed(("<rss><channel>" + item * 2 + "</channel></rss>").encode(), SOURCE)), 1)

    def test_html_or_invalid_xml_is_reported(self):
        for data in (b"<html><body>Captcha</body></html>", b"<rss>"):
            with self.subTest(data=data), self.assertRaises(FeedError):
                parse_feed(data, SOURCE)

    def test_entity_declarations_are_rejected(self):
        with self.assertRaises(FeedError):
            parse_feed(b'<!DOCTYPE rss [<!ENTITY x "hello">]><rss>&x;</rss>', SOURCE)

    def test_canonical_url_preserves_meaningful_query(self):
        self.assertEqual(canonical_url("/task?id=42&utm_medium=rss#x", SOURCE.url),
                         "https://example.com/task?id=42")
        self.assertIsNone(canonical_url("https://name:password@example.com/task", SOURCE.url))

    def test_budget_is_not_guessed_from_dates_or_random_prices(self):
        self.assertEqual(extract_budget("Нужен бот", "Дедлайн 14.12.2026; лицензия стоит 5000 руб."),
                         (None, None, None))

    def test_workspace_budget_and_ranges(self):
        self.assertEqual(extract_budget("Дизайн", "Бюджет: до 300 000 руб\nОписание проекта: …")[:2],
                         (300000, "RUB"))
        self.assertEqual(extract_budget("Бюджет: 10 000–20 000 ₽", "")[:2], (20000, "RUB"))

    def test_other_currencies_are_preserved(self):
        self.assertEqual(extract_budget("Design - 10000UAH", "")[:2], (10000, "UAH"))
        self.assertEqual(extract_budget("Design $500", "")[:2], (500, "USD"))


class MatchingTests(unittest.TestCase):
    def test_russian_endings_and_word_boundaries(self):
        self.assertTrue(contains("Разработка ботов", "бот"))
        self.assertTrue(contains("Нужен дизайнер", "дизайн"))
        self.assertFalse(contains("работа и забота", "бот"))
        self.assertTrue(contains("ТЕЛЕГРАМ-БОТА", "телеграм бот"))

    def test_programming_languages_and_case(self):
        self.assertTrue(contains("Нужен разработчик C++", "c++"))
        self.assertFalse(contains("Нужен C#", "c++"))
        self.assertTrue(contains("Python-разработчик", "python"))
        self.assertFalse(contains("JavaScript", "java"))

    def test_or_search_and_exclusions(self):
        profile = Profile(1, keywords=("python", "figma"), excluded=("бесплатно",))
        self.assertEqual(match_job(make_job(), profile), ("python",))
        self.assertFalse(match_job(make_job(description="Нужно сделать бесплатно"), profile))

    def test_categories_are_searchable(self):
        self.assertEqual(match_job(make_job(title="Нужна помощь", description="",
                                           categories=("Дизайн",)), Profile(1, keywords=("дизайн",))), ("дизайн",))

    def test_budget_never_compares_different_currencies(self):
        profile = Profile(1, keywords=("python",), min_budget=10000)
        for currency, amount in (("USD", 20000), (None, None), ("RUB", 9999)):
            with self.subTest(currency=currency, amount=amount):
                self.assertFalse(match_job(make_job(budget_currency=currency, budget_amount=amount), profile))
        self.assertTrue(match_job(make_job(budget_currency="RUB", budget_amount=10000), profile))

    def test_terms_are_normalized_deduplicated_and_limited(self):
        self.assertEqual(parse_terms("Python, PYTHON, вёрстка"), ("python", "верстка"))
        self.assertEqual(parse_terms("-"), ())
        with self.assertRaises(ValueError):
            parse_terms("x" * 61)

    def test_feed_html_cannot_inject_telegram_formatting(self):
        card = job_card(make_job(title='<a href="https://bad.example">Click</a>'), ("python",))
        self.assertIn("&lt;a", card)
        self.assertNotIn('<a href=', card)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "bot.sqlite3"
        self.db = Storage(self.path)

    def tearDown(self):
        self.db.close()
        self.directory.cleanup()

    def subscribe(self, chat_id=1):
        self.db.ensure_user(chat_id)
        return self.db.update_user(chat_id, "keywords", ("python",))

    def test_initial_feed_is_searchable_but_silent(self):
        profile = self.subscribe()
        self.db.ingest(SOURCE, FeedResult((make_job("seed"),)))
        self.assertEqual(len(self.db.jobs(7)), 1)
        self.assertEqual(self.db.jobs(7, profile), [])

    def test_delivery_is_separate_for_each_user_and_persists(self):
        first = self.subscribe(1)
        second = self.subscribe(2)
        self.db.ingest(SOURCE, FeedResult())
        job = make_job()
        self.db.ingest(SOURCE, FeedResult((job,)))
        self.db.mark_delivered(first.chat_id, job.id)
        self.db.close()
        self.db = Storage(self.path)
        self.assertEqual(self.db.jobs(7, first), [])
        self.assertEqual(len(self.db.jobs(7, second)), 1)
        self.assertEqual(self.db.get_user(1).keywords, ("python",))

    def test_paused_history_is_not_sent_on_resume(self):
        self.subscribe()
        self.db.ingest(SOURCE, FeedResult())
        self.db.update_user(1, "enabled", False)
        self.db.ingest(SOURCE, FeedResult((make_job("while-paused"),)))
        profile = self.db.update_user(1, "enabled", True)
        self.assertFalse(self.db.jobs(7, profile))

    def test_stale_and_future_orders_are_hidden(self):
        self.db.ingest(SOURCE, FeedResult((make_job("old", published_at=time.time() - 10 * 86400),
                                         make_job("future", published_at=time.time() + 86400))))
        self.assertEqual(self.db.jobs(7), [])

    def test_error_does_not_initialize_source(self):
        self.db.source_error(SOURCE, "HTTP 503")
        profile = self.subscribe()
        self.db.ingest(SOURCE, FeedResult((make_job(),)))
        self.assertFalse(self.db.jobs(7, profile))
        self.assertIsNone(self.db.source_state(SOURCE)["error"])

    def test_changing_feed_url_preserves_search_without_old_notifications(self):
        profile = self.subscribe()
        self.db.ingest(SOURCE, FeedResult((make_job(),)))
        changed = replace(SOURCE, url="https://example.com/new-feed.xml")
        self.db.ingest(changed, FeedResult((replace(make_job(), source_key=changed.key),)))
        self.assertEqual(self.db.jobs(7)[0].source_key, changed.key)
        self.assertFalse(self.db.jobs(7, profile))

    def test_delete_removes_profile_and_delivery_history(self):
        self.subscribe()
        self.db.ingest(SOURCE, FeedResult((make_job(),)))
        self.db.mark_delivered(1, "new")
        self.db.delete_user(1)
        self.assertIsNone(self.db.get_user(1))
        self.assertFalse(self.db.was_delivered(1, "new"))


class FakeTelegram:
    def __init__(self):
        self.messages = []
        self.error = None

    async def send(self, chat_id, text, reply_markup=None):
        if self.error:
            raise self.error
        self.messages.append((chat_id, text, reply_markup))
        return {"message_id": len(self.messages)}


class FlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "bot.sqlite3"
        self.db = Storage(self.path)
        self.telegram = FakeTelegram()
        self.radar = Radar(Settings("", (SOURCE,), self.path), self.db, self.telegram)
        self.handlers = Handlers(self.radar)

    async def asyncTearDown(self):
        self.db.close()
        self.directory.cleanup()

    async def message(self, text, chat_id=1, chat_type="private"):
        await self.handlers.dispatch({"message": {"chat": {"id": chat_id, "type": chat_type}, "text": text}})

    async def seed_and_add(self):
        self.db.ingest(SOURCE, FeedResult())
        self.db.ingest(SOURCE, FeedResult((make_job(),)))

    async def test_onboarding_to_notification_without_repeats(self):
        await self.message("/start")
        await self.message("python, бот")
        await self.seed_and_add()
        self.telegram.messages.clear()
        await self.radar.notify_once()
        await self.radar.notify_once()
        self.assertEqual(len(self.telegram.messages), 1)
        self.assertIn("Совпало: python, бот", self.telegram.messages[0][1])

    async def test_failed_delivery_is_retried_instead_of_lost(self):
        await self.message("/skills python")
        await self.seed_and_add()
        self.telegram.messages.clear()
        self.telegram.error = TelegramError("sendMessage", 500)
        with self.assertLogs("freelance_bot.service", level="WARNING"):
            await self.radar.notify_once()
        self.assertFalse(self.db.was_delivered(1, "new"))
        self.telegram.error = None
        await self.radar.notify_once()
        self.assertTrue(self.db.was_delivered(1, "new"))
        self.assertEqual(len(self.telegram.messages), 1)

    async def test_blocked_bot_disables_subscription(self):
        await self.message("/skills python")
        await self.seed_and_add()
        self.telegram.error = TelegramError("sendMessage", 403)
        await self.radar.notify_once()
        self.assertFalse(self.db.get_user(1).enabled)

    async def test_manual_search_prevents_later_automatic_duplicate(self):
        await self.message("/skills python")
        await self.seed_and_add()
        self.telegram.messages.clear()
        await self.message("/find")
        await self.radar.notify_once()
        self.assertEqual(len(self.telegram.messages), 1)

    async def test_invalid_budget_can_be_corrected_in_dialogue(self):
        await self.message("/budget -10")
        self.assertEqual(self.db.get_user(1).pending_field, "min_budget")
        await self.message("10 000")
        self.assertEqual(self.db.get_user(1).min_budget, 10000)
        self.assertIsNone(self.db.get_user(1).pending_field)

    async def test_groups_do_not_create_subscribers(self):
        await self.message("/start", chat_type="group")
        self.assertIsNone(self.db.get_user(1))
        self.assertFalse(self.telegram.messages)

    async def test_filter_change_invalidates_already_queued_notification(self):
        await self.message("/skills python")
        await self.seed_and_add()
        job, terms = self.radar.matches(self.db.get_user(1), notifications=True)[0]
        await self.message("/skills python, бот")
        self.assertFalse(await self.radar.send_job(1, job, terms))

    async def test_one_failed_source_does_not_stop_another(self):
        other = Source("other", "Другая площадка", "https://example.org/feed.xml")
        radar = Radar(Settings("", (SOURCE, other), self.path), self.db, self.telegram)

        def fake_fetch(source, *args):
            if source.id == SOURCE.id:
                raise FeedError("HTTP 503")
            return FeedResult((replace(make_job(), source_key=other.key),))

        with patch("freelance_bot.service.fetch_feed", side_effect=fake_fetch):
            with self.assertLogs("freelance_bot.service", level="WARNING"):
                await radar.collect_once()
        self.assertIn("503", self.db.source_state(SOURCE)["error"])
        self.assertTrue(self.db.source_state(other)["initialized"])
        self.assertEqual(len(self.db.jobs(7)), 1)


class ConfigurationTests(unittest.TestCase):
    def test_env_is_read_as_data_without_interpolation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text('BOT_TOKEN="$(never-execute)"\n# comment\n', encoding="utf-8")
            self.assertEqual(read_env(path)["BOT_TOKEN"], "$(never-execute)")

    def test_invalid_source_scheme_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sources.json"
            path.write_text(json.dumps([{"id": "x", "name": "x", "url": "file:///etc/passwd"}]))
            with self.assertRaises(ConfigError):
                load_sources(path)

    def test_network_errors_do_not_expose_bot_token(self):
        token = "123456:test-private-token"
        telegram = Telegram(token)
        with patch("freelance_bot.telegram.urlopen", side_effect=URLError("https://example.com/" + token)):
            with self.assertRaises(TelegramError) as caught:
                telegram._request("getMe", {})
        self.assertNotIn(token, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
