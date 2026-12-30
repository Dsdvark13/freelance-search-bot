import asyncio
import logging
from typing import List, Tuple

from .config import Settings, Source
from .billing import Billing
from .feeds import FeedError, FeedResult, fetch_feed
from .formatting import job_button, job_card
from .matching import match_job, relevance
from .models import Job, Profile
from .storage import Storage
from .telegram import Telegram, TelegramError
from .kwork import fetch_kwork


LOGGER = logging.getLogger(__name__)


class Radar:
    def __init__(self, settings: Settings, storage: Storage, telegram: Telegram) -> None:
        self.settings = settings
        self.storage = storage
        self.telegram = telegram
        self.billing = Billing(settings, storage, telegram)
        self.active_sources = {source.key for source in settings.sources}
        self._delivery_lock = asyncio.Lock()

    def matches(self, profile: Profile, notifications: bool = False) -> List[Tuple[Job, Tuple[str, ...]]]:
        jobs = self.storage.jobs(self.settings.max_job_age_days, profile if notifications else None)
        matches = [(job, match_job(job, profile)) for job in jobs if job.source_key in self.active_sources]
        matches = [(job, terms) for job, terms in matches if terms]
        return sorted(matches, key=lambda match: (relevance(*match), match[0].published_at or 0), reverse=True)

    async def collect_once(self) -> None:
        async def collect(source: Source) -> Tuple[Source, object]:
            state = self.storage.source_state(source)
            try:
                fetcher = fetch_kwork if source.kind == "kwork" else fetch_feed
                result = await asyncio.to_thread(fetcher, source, self.settings.request_timeout,
                                                 state.get("etag"), state.get("modified"))
                return source, result
            except FeedError as exc:
                return source, exc

        for source, result in await asyncio.gather(*(collect(source) for source in self.settings.sources)):
            if isinstance(result, FeedError):
                self.storage.source_error(source, str(result))
                LOGGER.warning("%s: %s", source.name, result)
            else:
                assert isinstance(result, FeedResult)
                count = self.storage.ingest(source, result)
                LOGGER.info("%s: %s заказов в ответе, %s новых в базе", source.name, len(result.jobs), count)
        self.storage.cleanup(self.settings.max_job_age_days)

    async def send_job(self, chat_id: int, job: Job, terms: Tuple[str, ...], manual: bool = False) -> bool:
        async with self._delivery_lock:
            profile = self.storage.get_user(chat_id)
            if profile is None:
                return False
            if not manual and (not profile.enabled or not self.storage.is_pending(profile, job.id)):
                return False
            terms = match_job(job, profile)
            if not terms:
                return False
            paid = bool(self.storage.subscription(chat_id))
            if not self.storage.has_access(chat_id, job.id) and not paid:
                if self.storage.free_usage(chat_id) >= self.settings.free_daily_limit:
                    return False
            await self.telegram.send(chat_id, job_card(job, terms), job_button(job))
            self.storage.grant_access(chat_id, job.id, paid)
            if self.storage.get_user(chat_id) is not None:
                self.storage.mark_delivered(chat_id, job.id)
            return True

    async def visible_matches(self, chat_id: int) -> Tuple[List, int]:
        async with self._delivery_lock:
            profile = self.storage.get_user(chat_id)
            if profile is None:
                return [], 0
            matches = self.matches(profile)
            visible = []
            paid = bool(self.storage.subscription(chat_id))
            for job, terms in matches:
                if (paid or self.storage.has_access(chat_id, job.id)
                        or self.storage.free_usage(chat_id) < self.settings.free_daily_limit):
                    if len(visible) < 100:
                        self.storage.grant_access(chat_id, job.id, paid)
                        self.storage.mark_delivered(chat_id, job.id)
                        visible.append((job, terms))
            return visible, max(0, len(matches) - len(visible)) if not paid else 0

    async def limit_notice(self, chat_id: int, automatic: bool = False) -> None:
        if automatic and self.storage.notice_sent(chat_id):
            return
        await self.telegram.send(chat_id,
            "На сегодня доступны {} новых заказа. Завтра в 00:00 МСК лимит обновится.\n"
            "Радар Pro за {} Stars / 30 дней открывает все найденные совпадения без дневного лимита.".format(
                self.settings.free_daily_limit, self.settings.subscription_stars),
            {"inline_keyboard": [[{"text": "Радар Pro · подписка", "callback_data": "subscribe"}]]})
        self.storage.mark_notice(chat_id)

    async def notify_once(self) -> None:
        for profile in self.storage.subscribers():
            for job, terms in self.matches(profile, notifications=True):
                try:
                    delivered = await self.send_job(profile.chat_id, job, terms)
                    if (not delivered and not self.storage.subscription(profile.chat_id)
                            and self.storage.free_usage(profile.chat_id) >= self.settings.free_daily_limit):
                        await self.limit_notice(profile.chat_id, automatic=True)
                        break
                except TelegramError as exc:
                    if exc.code == 403:
                        if self.storage.get_user(profile.chat_id) is not None:
                            self.storage.update_user(profile.chat_id, "enabled", False)
                    elif exc.code == 401:
                        raise
                    else:
                        LOGGER.warning("Уведомление отложено: %s", exc)
                    # Отмечаем доставку только после успешного sendMessage.
                    break

    async def run(self) -> None:
        while True:
            await self.collect_once()
            await self.notify_once()
            await asyncio.sleep(self.settings.poll_interval)
