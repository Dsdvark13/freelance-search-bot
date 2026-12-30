import asyncio
import hashlib
import hmac
import json
import sqlite3
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from freelance_bot.billing import SUBSCRIPTION_PERIOD, TERMS_VERSION
from freelance_bot.config import ConfigError, Settings, Source
from freelance_bot.feeds import FeedError, FeedResult
from freelance_bot.handlers import Handlers
from freelance_bot.kwork import parse_kwork
from freelance_bot.matching import contains, match_job
from freelance_bot.models import Job, Profile
from freelance_bot.service import Radar
from freelance_bot.skills import DIRECTIONS, from_description, preferences, profile_keywords
from freelance_bot.storage import Storage
from freelance_bot.telegram import TelegramError
from freelance_bot.webapp import AuthError, MiniApp, start_server, validate_init_data


TOKEN = "123456:test-token-for-signature-tests"
SOURCE = Source("test", "Тест", "https://example.com/feed.xml")


def signed_data(user_id=1, **overrides):
    fields = {"auth_date": str(int(time.time())), "user": json.dumps({"id": user_id, "first_name": "Тест"}), **overrides}
    check = "\n".join("{}={}".format(key, value) for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


class SkillTests(unittest.TestCase):
    def test_description_recognizes_bots_python_and_database_work(self):
        values = from_description("Делаю Telegram-ботов на Python и работаю с базами данных PostgreSQL")
        self.assertIn("development", values["directions"])
        self.assertIn("automation", values["directions"])
        self.assertIn("databases", values["directions"])
        self.assertIn("sql", values["skill_ids"])

    def test_russian_noun_endings_cover_typical_descriptions(self):
        self.assertTrue(contains("Автоматизирую таблицы", "таблица"))
        self.assertTrue(contains("Работаю с базами данных", "база данных"))
        self.assertFalse(contains("работа", "бот"))

    def test_specific_skills_narrow_a_broad_direction(self):
        values = preferences(["development"], ["python"])
        profile = Profile(1, keywords=values["keywords"])
        self.assertFalse(match_job(Job("1", SOURCE.key, SOURCE.name, "Сайт на PHP", "", "https://example.com/1"), profile))
        self.assertTrue(match_job(Job("2", SOURCE.key, SOURCE.name, "Django API", "", "https://example.com/2"), profile))

    def test_skill_must_belong_to_selected_direction(self):
        with self.assertRaises(ValueError):
            preferences(["design"], ["python"])

    def job(self, title, description="", categories=()):
        return Job("example", SOURCE.key, SOURCE.name, title, description, "https://example.com/job", categories)

    def test_selected_design_scopes_old_keywords_and_description(self):
        profile = Profile(1, keywords=("дизайн", "автоматизация", "программирование"),
                          directions=("design",), about="Дизайн в Figma, Python и Telegram-боты",
                          extra_keywords=("автоматизация", "программирование"))
        for title in ("Автоматизация игры", "Программа для поиска товара на складе", "трейдинг через Api"):
            with self.subTest(title=title):
                self.assertFalse(match_job(self.job(title, "Программирование и автоматизация"), profile))
        self.assertTrue(match_job(self.job("Дизайн интерфейса в Figma"), profile))
        self.assertNotIn("python", profile_keywords(profile))
        self.assertNotIn("автоматизация", profile_keywords(profile))

    def test_preference_compilation_keeps_extra_text_but_ignores_other_directions(self):
        values = preferences(["design"], [], "Умею дизайн и Python", ["автоматизация", "программирование", "Framer"])
        self.assertEqual(values["extra_keywords"], ("автоматизация", "программирование", "framer"))
        self.assertIn("framer", values["keywords"])
        for word in ("python", "автоматизация", "программирование"):
            self.assertNotIn(word, values["keywords"])

    def test_ready_design_does_not_turn_programming_work_into_a_design_job(self):
        profile = Profile(1, directions=("design",))
        for categories in ((), ("Программирование / Веб-программирование",)):
            with self.subTest(categories=categories):
                job = self.job("Верстка сайта на React", "Дизайн уже готов в Figma, нужен разработчик.", categories)
                self.assertFalse(match_job(job, profile))
        self.assertTrue(match_job(self.job("Дизайн интерфейса Telegram-бота", "Макет в Figma"), profile))

    def test_existing_figma_layout_is_not_a_request_for_new_design(self):
        profile = Profile(1, directions=("design",))
        for categories in ((), ("Сайты / WordPress",)):
            with self.subTest(categories=categories):
                job = self.job("Верстка главной страницы WordPress по готовому макету Figma", "Нужна верстка", categories)
                self.assertFalse(match_job(job, profile))
        self.assertTrue(match_job(self.job("Разработать макет дизайна сайта", "В Figma", ("Сайты / Дизайн сайтов",)), profile))

    def test_category_distinguishes_presentation_design_from_promotion_and_writing(self):
        profile = Profile(1, directions=("design",))
        for title, category in (("Продвижение книги и привлечение аудитории на презентацию", "Реклама и Маркетинг / PR"),
                                ("Текст для презентации", "Тексты / Тексты для презентаций")):
            with self.subTest(category=category):
                self.assertFalse(match_job(self.job(title, "", (category,)), profile))
        self.assertTrue(match_job(self.job("Сделать презентацию", "", ("Дизайн / Презентации",)), profile))

    def test_unknown_custom_tool_cannot_bypass_an_unselected_category(self):
        profile = Profile(1, directions=("design",), extra_keywords=("framer",))
        self.assertTrue(match_job(self.job("Проект во Framer"), profile))
        self.assertFalse(match_job(self.job("Автоматизация выгрузки из Framer"), profile))

    def test_multiple_directions_keep_their_own_skill_filters(self):
        profile = Profile(1, directions=("development", "design"), skill_ids=("python", "branding"))
        self.assertTrue(match_job(self.job("Django приложение"), profile))
        self.assertTrue(match_job(self.job("Логотип для бота"), profile))
        self.assertFalse(match_job(self.job("Сайт на PHP", "Логотип и дизайн уже готовы"), profile))

    def test_broad_design_includes_banners_and_all_directions_can_be_selected(self):
        values = preferences([direction.id for direction in DIRECTIONS], [])
        self.assertEqual(len(values["directions"]), len(DIRECTIONS))
        self.assertTrue(match_job(self.job("Нужны баннеры в Photoshop"), Profile(1, directions=("design",))))


class AuthTests(unittest.TestCase):
    def test_valid_signed_telegram_user(self):
        self.assertEqual(validate_init_data(signed_data(), TOKEN)["id"], 1)

    def test_forged_identity_is_rejected(self):
        raw = signed_data().replace("%22id%22%3A+1", "%22id%22%3A+2")
        self.assertNotEqual(raw, signed_data())
        with self.assertRaises(AuthError):
            validate_init_data(raw, TOKEN)

    def test_old_and_future_sessions_are_rejected(self):
        for date in (int(time.time()) - 3601, int(time.time()) + 100):
            with self.subTest(date=date), self.assertRaises(AuthError):
                validate_init_data(signed_data(auth_date=str(date)), TOKEN)

    def test_duplicate_parameters_and_wrong_token_are_rejected(self):
        for raw, token in ((signed_data() + "&user=other", TOKEN), (signed_data(), "other-token")):
            with self.subTest(raw=raw), self.assertRaises(AuthError):
                validate_init_data(raw, token)


class KworkTests(unittest.TestCase):
    def page(self, projects):
        return ("<html><script>window.stateData=" + json.dumps({"wantsListData": {"pagination": {"data": projects}}})
                + ";throw new Error('this JavaScript must never run');</script></html>").encode()

    def project(self, **changes):
        return {"id": 1234, "status": "active", "name": "Бот на Python", "description": "<p>Настройка бота</p>",
                "priceLimit": "1500.00", "possiblePriceLimit": 4500,
                "date_active": "2026-12-14 12:00:00", "date_expire": "2026-12-15 12:00:00", **changes}

    def test_public_embedded_data_budget_dates_and_links(self):
        source = Source("kwork", "Kwork", "https://kwork.ru/projects", "kwork")
        job = parse_kwork(self.page([self.project()]), source)[0]
        self.assertEqual(job.budget_amount, 1500)
        self.assertEqual(job.url, "https://kwork.ru/projects/1234/view")
        self.assertIsNotNone(job.expires_at)
        self.assertNotIn("<p>", job.description)

    def test_closed_and_archived_projects_are_skipped(self):
        self.assertFalse(parse_kwork(self.page([self.project(status="closed"), self.project(isWantArchive=True)]), SOURCE))

    def test_login_or_protection_page_is_reported_as_unavailable(self):
        with self.assertRaises(FeedError):
            parse_kwork(b"<html>Login or CAPTCHA</html>", SOURCE)


class FakeTelegram:
    def __init__(self):
        self.messages = []
        self.calls = []
        self.error = None

    async def send(self, chat_id, text, reply_markup=None):
        if self.error:
            raise self.error
        await asyncio.sleep(0)
        self.messages.append((chat_id, text))
        return {}

    async def call(self, method, **payload):
        self.calls.append((method, payload))
        if method == "createInvoiceLink":
            return "https://t.me/$test-invoice"
        return True


class MiniAppTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "test.sqlite3"
        self.db = Storage(self.path)
        self.telegram = FakeTelegram()
        self.settings = Settings(TOKEN, (SOURCE,), self.path)
        self.radar = Radar(self.settings, self.db, self.telegram)
        self.app = MiniApp(self.radar)
        self.headers = {"authorization": "tma " + signed_data()}
        self.db.ensure_user(1)
        self.db.update_user(1, "keywords", ("python",))
        self.db.ingest(SOURCE, FeedResult())
        self.jobs = tuple(Job("job-{}".format(index), SOURCE.key, SOURCE.name, "Python проект {}".format(index),
                              "Разработка API", "https://example.com/{}".format(index), published_at=time.time())
                          for index in range(6))
        self.db.ingest(SOURCE, FeedResult(self.jobs))

    async def asyncTearDown(self):
        self.db.close()
        self.directory.cleanup()

    def invoice(self):
        payload = "pro:test"
        self.db.create_invoice(payload, 1, 200, TERMS_VERSION)
        return payload

    def payment(self, payload, **changes):
        return {"invoice_payload": payload, "currency": "XTR", "total_amount": 200,
                "is_recurring": True, "is_first_recurring": True,
                "telegram_payment_charge_id": "charge-1", "subscription_expiration_date": int(time.time()) + SUBSCRIPTION_PERIOD,
                **changes}

    async def test_api_cannot_use_an_unsigned_user_id(self):
        with self.assertRaises(AuthError):
            await self.app.api("/api/session", {"chat_id": 1}, {})

    async def test_signed_user_cannot_choose_another_account(self):
        data = await self.app.api("/api/session", {"chat_id": 999}, self.headers)
        self.assertEqual(data["user"]["id"], 1)
        self.assertIsNone(self.db.get_user(999))

    async def test_bot_and_miniapp_share_three_new_jobs_per_day(self):
        await self.radar.send_job(1, self.jobs[0], ("python",), manual=True)
        await self.radar.send_job(1, self.jobs[1], ("python",), manual=True)
        data = await self.app.api("/api/jobs", {}, self.headers)
        self.assertEqual(len(data["jobs"]), 3)
        self.assertEqual(data["locked_count"], 3)
        self.assertEqual(data["plan"]["remaining_today"], 0)
        shown = {job["id"] for job in data["jobs"]}
        locked_job = next(job for job in self.jobs if job.id not in shown)
        self.assertFalse(await self.radar.send_job(1, locked_job, ("python",), manual=True))

    async def test_concurrent_refresh_does_not_double_the_free_quota(self):
        first, second = await asyncio.gather(self.radar.visible_matches(1), self.radar.visible_matches(1))
        self.assertEqual(self.db.free_usage(1), 3)
        self.assertEqual({job.id for job, terms in first[0]}, {job.id for job, terms in second[0]})

    async def test_failed_telegram_send_does_not_spend_quota(self):
        self.telegram.error = TelegramError("sendMessage", 500)
        with self.assertRaises(TelegramError):
            await self.radar.send_job(1, self.jobs[0], ("python",), manual=True)
        self.assertEqual(self.db.free_usage(1), 0)

    async def test_quota_survives_profile_deletion_and_restart(self):
        await self.radar.visible_matches(1)
        self.db.delete_user(1)
        self.db.close()
        self.db = Storage(self.path)
        self.db.ensure_user(1)
        self.assertEqual(self.db.free_usage(1), 3)

    async def test_quota_resets_at_moscow_midnight(self):
        before = datetime(2026, 12, 14, 20, 59, 59, tzinfo=timezone.utc).timestamp()
        self.db.grant_access(1, "night-job", False, now=before)
        self.assertEqual(self.db.free_usage(1, now=before), 1)
        self.assertEqual(self.db.free_usage(1, now=before + 2), 0)

    async def test_pro_receives_all_matches_without_spending_free_quota(self):
        payload = self.invoice()
        await self.radar.billing.successful_payment(1, self.payment(payload))
        await self.radar.notify_once()
        self.assertEqual(len(self.telegram.messages), 6)
        self.assertEqual(self.db.free_usage(1), 0)

    async def test_expired_subscription_returns_to_free_plan(self):
        payload = self.invoice()
        self.db.record_payment("old-charge", payload, 1, 200, time.time() - 1)
        data = await self.app.api("/api/jobs", {}, self.headers)
        self.assertFalse(data["plan"]["is_pro"])
        self.assertEqual(len(data["jobs"]), 3)

    async def test_save_category_skills_and_custom_keywords(self):
        await self.app.api("/api/profile", {"directions": ["design"], "skill_ids": ["ui"],
                           "about": "Дизайн в Figma", "extra_keywords": ["framer"], "excluded": "бесплатно",
                           "min_budget": 10000}, self.headers)
        profile = self.db.get_user(1)
        self.assertEqual(profile.directions, ("design",))
        self.assertEqual(profile.extra_keywords, ("framer",))
        self.assertEqual(profile.min_budget, 10000)

    async def test_switching_to_design_hides_old_jobs_even_when_quota_is_exhausted(self):
        await self.radar.visible_matches(1)
        design_job = Job("design", SOURCE.key, SOURCE.name, "Дизайн логотипа", "Брендинг компании",
                         "https://example.com/design", published_at=time.time())
        self.db.ingest(SOURCE, FeedResult((design_job,)))
        saved = await self.app.api("/api/profile", {"directions": ["design"], "skill_ids": [],
                                   "extra_keywords": ["программирование", "автоматизация"]}, self.headers)
        self.assertNotIn("программирование", saved["profile"]["keywords"])
        data = await self.app.api("/api/jobs", {}, self.headers)
        self.assertEqual(data["jobs"], [])
        self.assertEqual(data["locked_count"], 1)
        self.assertEqual(data["plan"]["used_today"], 3)
        self.assertFalse(await self.radar.send_job(1, self.jobs[0], ("python",), manual=True))
        self.assertEqual(self.telegram.messages, [])

    async def test_existing_profile_is_corrected_without_saving_or_spending_quota(self):
        self.db.save_preferences(1, {"directions": ("design",), "skill_ids": (), "about": "Дизайн",
                                   "keywords": ("дизайн", "программирование", "автоматизация"),
                                   "extra_keywords": ("программирование", "автоматизация")})
        session = await self.app.api("/api/session", {}, self.headers)
        self.assertNotIn("автоматизация", session["profile"]["keywords"])
        self.assertEqual((await self.app.api("/api/jobs", {}, self.headers))["jobs"], [])
        self.assertEqual(self.db.free_usage(1), 0)
        self.assertFalse(await self.radar.send_job(1, self.jobs[0], ("python",), manual=True))
        self.assertEqual(self.telegram.messages, [])

    async def test_invoice_uses_server_price_and_requires_terms(self):
        with self.assertRaises(ValueError):
            await self.radar.billing.create_invoice(1)
        await self.app.api("/api/invoice", {"agreed": True, "terms_version": TERMS_VERSION, "total_amount": 1}, self.headers)
        method, payload = self.telegram.calls[-1]
        self.assertEqual(method, "createInvoiceLink")
        self.assertEqual(payload["prices"][0]["amount"], 200)
        self.assertEqual(payload["currency"], "XTR")
        self.assertEqual(payload["subscription_period"], SUBSCRIPTION_PERIOD)
        self.assertFalse(self.db.subscription(1))

    async def test_precheckout_checks_price_and_user_without_granting_pro(self):
        payload = self.invoice()
        for amount, user_id, expected in ((199, 1, False), (200, 2, False), (200, 1, True)):
            await self.radar.billing.pre_checkout({"id": "query", "from": {"id": user_id},
                 "invoice_payload": payload, "currency": "XTR", "total_amount": amount})
            self.assertEqual(self.telegram.calls[-1][1]["ok"], expected)
            self.assertFalse(self.db.subscription(1))

    async def test_second_checkout_is_rejected_while_first_is_processing(self):
        first = self.invoice()
        self.db.create_invoice("pro:second", 1, 200, TERMS_VERSION)
        for query_id, payload in (("first-query", first), ("second-query", "pro:second")):
            await self.radar.billing.pre_checkout({"id": query_id, "from": {"id": 1},
                 "invoice_payload": payload, "currency": "XTR", "total_amount": 200})
        self.assertFalse(self.telegram.calls[-1][1]["ok"])

    async def test_duplicate_payment_does_not_extend_twice(self):
        payload = self.invoice()
        payment = self.payment(payload)
        self.assertTrue(await self.radar.billing.successful_payment(1, payment))
        self.assertFalse(await self.radar.billing.successful_payment(1, payment))
        self.assertEqual(self.db.subscription(1)["expires_at"], payment["subscription_expiration_date"])

    async def test_wrong_payment_amount_does_not_activate_pro(self):
        with self.assertRaises(ValueError):
            await self.radar.billing.successful_payment(1, self.payment(self.invoice(), total_amount=1))
        self.assertFalse(self.db.subscription(1))

    async def test_renewal_uses_receipt_expiry_and_initial_charge_for_cancel(self):
        payload = self.invoice()
        first = self.payment(payload)
        await self.radar.billing.successful_payment(1, first)
        renewal = self.payment(payload, telegram_payment_charge_id="charge-2", is_first_recurring=False,
                               subscription_expiration_date=first["subscription_expiration_date"] + SUBSCRIPTION_PERIOD)
        await self.radar.billing.successful_payment(1, renewal)
        await self.radar.billing.cancel(1)
        self.assertEqual(self.telegram.calls[-1][1]["telegram_payment_charge_id"], "charge-1")
        self.assertEqual(self.db.subscription(1)["expires_at"], renewal["subscription_expiration_date"])
        self.assertEqual(self.db.subscription(1)["renewal_state"], "canceled")

    async def test_refund_removes_paid_entitlement(self):
        payload = self.invoice()
        payment = self.payment(payload)
        await self.radar.billing.successful_payment(1, payment)
        self.radar.billing.refund(1, payment)
        self.assertFalse(self.db.subscription(1))

    async def test_payment_message_without_text_activates_subscription(self):
        payload = self.invoice()
        await Handlers(self.radar).dispatch({"message": {"chat": {"id": 1, "type": "private"},
                                                         "successful_payment": self.payment(payload)}})
        self.assertTrue(self.db.subscription(1))

    async def test_demo_cannot_be_bound_to_a_public_interface(self):
        with self.assertRaises(ConfigError):
            await start_server(MiniApp(self.radar, demo=True), "0.0.0.0", 8080)

    async def test_http_does_not_serve_env_files(self):
        reader = asyncio.StreamReader()
        reader.feed_data(b"GET /.env HTTP/1.1\r\nHost: localhost\r\n\r\n")
        reader.feed_eof()

        class Writer:
            def __init__(self): self.data = b""
            def write(self, data): self.data += data
            async def drain(self): pass
            def close(self): pass
            async def wait_closed(self): pass

        writer = Writer()
        await self.app.handle(reader, writer)
        self.assertIn(b"404 Not Found", writer.data)
        self.assertNotIn(TOKEN.encode(), writer.data)

    async def test_existing_database_migrates_without_losing_filters(self):
        path = Path(self.directory.name) / "old.sqlite3"
        connection = sqlite3.connect(path)
        connection.executescript("""CREATE TABLE users(chat_id INTEGER PRIMARY KEY, keywords TEXT NOT NULL DEFAULT '[]',
            excluded TEXT NOT NULL DEFAULT '[]', min_budget INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1,
            notify_since REAL NOT NULL, pending_field TEXT);
            INSERT INTO users(chat_id, keywords, notify_since) VALUES(7, '["python"]', 100);""")
        connection.close()
        migrated = Storage(path)
        try:
            self.assertEqual(migrated.get_user(7).keywords, ("python",))
            self.assertEqual(migrated.get_user(7).directions, ())
        finally:
            migrated.close()


if __name__ == "__main__":
    unittest.main()
