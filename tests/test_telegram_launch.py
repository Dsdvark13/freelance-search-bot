import json
import io
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.error import URLError
from unittest.mock import patch

from freelance_bot.config import ConfigError, Settings, Source
from freelance_bot.handlers import Handlers
from freelance_bot.miniapp import app_markup, app_menu, connect_menu
from freelance_bot.service import Radar
from freelance_bot.storage import Storage
from freelance_bot.webapp import MiniApp
from freelance_bot.tunnel import _edge_addresses, _localhost_event_url


class TelegramClient:
    def __init__(self):
        self.messages = []
        self.calls = []
        self.menu = {"type": "commands"}

    async def send(self, chat_id, text, reply_markup=None):
        self.messages.append({"text": text, "markup": reply_markup})
        return {}

    async def call(self, method, **payload):
        self.calls.append(method)
        if method == "setChatMenuButton":
            self.menu = payload["menu_button"]
        return self.menu if method == "getChatMenuButton" else True


class NativeLaunchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "test.sqlite3"
        self.db = Storage(self.path)
        self.telegram = TelegramClient()
        self.settings = Settings("test-token", (Source("test", "Тест", "https://example.com/feed"),),
                                 self.path, webapp_url="https://miniapp.example.com")
        self.radar = Radar(self.settings, self.db, self.telegram)
        self.handlers = Handlers(self.radar)

    async def asyncTearDown(self):
        self.db.close()
        self.directory.cleanup()

    async def command(self, text):
        await self.handlers.dispatch({"message": {"chat": {"id": 1, "type": "private"}, "text": text}})
        return self.telegram.messages[-1]

    def assert_native_screen(self, message, screen):
        button = message["markup"]["inline_keyboard"][0][0]
        self.assertIn("web_app", button)
        self.assertNotIn("url", button)
        self.assertEqual(parse_qs(urlsplit(button["web_app"]["url"]).query)["screen"], [screen])

    async def test_start_opens_skills_inside_telegram(self):
        self.assert_native_screen(await self.command("/start"), "skills")
        self.assertEqual(len(self.telegram.messages), 1)

    async def test_returning_user_opens_feed(self):
        self.db.ensure_user(1)
        self.db.update_user(1, "keywords", ("python",))
        self.assert_native_screen(await self.command("/start"), "feed")

    async def test_skills_and_profile_open_the_right_miniapp_screen(self):
        for command in ("/skills", "/profile", "/directions", "/about"):
            with self.subTest(command=command):
                self.assert_native_screen(await self.command(command), "skills")

    async def test_subscription_opens_native_miniapp_without_external_invoice(self):
        self.assert_native_screen(await self.command("/subscribe"), "plan")
        self.assertNotIn("createInvoiceLink", self.telegram.calls)

    async def test_app_command_uses_web_app_button(self):
        self.assert_native_screen(await self.command("/app"), "feed")

    async def test_menu_is_confirmed_by_telegram(self):
        await connect_menu(self.telegram, self.settings.webapp_url)
        self.assertEqual(self.telegram.menu, app_menu(self.settings.webapp_url))
        self.assertEqual(self.telegram.calls, ["setChatMenuButton", "getChatMenuButton"])

    async def test_unconfirmed_menu_is_not_reported_as_connected(self):
        class WrongMenu(TelegramClient):
            async def call(self, method, **payload):
                return {"type": "commands"}
        with self.assertRaises(ConfigError):
            await connect_menu(WrongMenu(), self.settings.webapp_url)

    async def test_telegram_can_normalize_trailing_slash_in_menu_url(self):
        class NormalizedMenu(TelegramClient):
            async def call(self, method, **payload):
                return {"type": "web_app", "web_app": {"url": "https://miniapp.example.com/"}}
        await connect_menu(NormalizedMenu(), self.settings.webapp_url)

    async def test_launch_metadata_contains_only_public_bot_link(self):
        app = MiniApp(self.radar, bot_username="FreelanceTestBot")
        reader = __import__("asyncio").StreamReader()
        reader.feed_data(b"GET /api/launch HTTP/1.1\r\nHost: localhost\r\n\r\n")
        reader.feed_eof()

        class Writer:
            def __init__(self): self.data = b""
            def write(self, data): self.data += data
            async def drain(self): pass
            def close(self): pass
            async def wait_closed(self): pass

        writer = Writer()
        await app.handle(reader, writer)
        body = json.loads(writer.data.partition(b"\r\n\r\n")[2])
        self.assertEqual(body, {"demo": False, "bot_url": "https://t.me/FreelanceTestBot"})
        self.assertNotIn(b"test-token", writer.data)


class TunnelDNSTests(unittest.TestCase):
    def test_tunnel_uses_complete_event_hostname_not_marketing_address(self):
        line = json.dumps({"type": "run.localhost.tunnel.notice", "subject": "abc123.app.lhr.life",
                           "data": {"message": "See https://admin.localhost.run and app.lhr.life"}})
        self.assertEqual(_localhost_event_url(line), "https://abc123.app.lhr.life")

    def test_service_banner_or_unrelated_subject_cannot_become_app_url(self):
        for line in ("Welcome: https://app.lhr.life", json.dumps({"type": "other", "subject": "abc.app.lhr.life"}),
                     json.dumps({"type": "run.localhost.tunnel.notice", "subject": "example.org"})):
            self.assertIsNone(_localhost_event_url(line))

    def test_https_resolver_accepts_only_public_cloudflare_addresses(self):
        replies = [
            {"Answer": [{"type": 33, "data": "0 1 7844 region1.v2.argotunnel.com."},
                        {"type": 33, "data": "0 1 7844 unrelated.example.com."}]},
            {"Answer": [{"type": 1, "data": "198.41.192.167"}, {"type": 1, "data": "127.0.0.1"}]},
        ]
        with patch("freelance_bot.tunnel.urlopen", side_effect=[io.BytesIO(json.dumps(item).encode()) for item in replies]):
            self.assertEqual(_edge_addresses(), ["198.41.192.167:7844"])

    def test_https_dns_failure_allows_normal_resolver_fallback(self):
        with patch("freelance_bot.tunnel.urlopen", side_effect=URLError("network unavailable")):
            self.assertEqual(_edge_addresses(), [])


if __name__ == "__main__":
    unittest.main()
