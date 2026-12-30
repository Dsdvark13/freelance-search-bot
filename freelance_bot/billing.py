import asyncio
import secrets
import time
from html import escape
from typing import Dict

from .config import Settings
from .formatting import date_label
from .storage import Storage
from .telegram import Telegram


TERMS_VERSION = "2026-12-14-v1"
SUBSCRIPTION_PERIOD = 30 * 24 * 60 * 60


class Billing:
    def __init__(self, settings: Settings, storage: Storage, telegram: Telegram) -> None:
        self.settings = settings
        self.storage = storage
        self.telegram = telegram
        self._lock = asyncio.Lock()

    @property
    def ready(self) -> bool:
        return bool(self.settings.subscription_stars and self.settings.payment_support)

    def terms(self) -> str:
        return (
            "<b>Условия Радар Pro</b>\n\n"
            "Стоимость: {} Stars за 30 дней. Подписка продлевается автоматически за ту же сумму, "
            "пока ты не отключишь продление. Отключить его можно командой /unsubscribe или в Mini App. "
            "После отключения оплаченный доступ сохраняется до конца периода.\n\n"
            "Pro снимает дневной лимит: доступны все найденные подходящие объявления из подключённых "
            "источников и уведомления о новых совпадениях. Наличие заказов зависит от площадок и твоих навыков; "
            "подписка не гарантирует заказ, доход или возможность отклика на площадке.\n\n"
            "Бесплатный план — {} новых заказов в день, по московскому времени. "
            "Дневной лимит общий для Mini App и сообщений бота.\n\n"
            "Вопросы об оплате и возврате: {}. Укажи идентификатор платежа из квитанции Telegram.\n"
            "Версия условий: {}."
        ).format(self.settings.subscription_stars, self.settings.free_daily_limit,
                 escape(self.settings.payment_support or "контакт пока не указан"), TERMS_VERSION)

    def status(self, chat_id: int) -> Dict:
        subscription = self.storage.subscription(chat_id)
        used = self.storage.free_usage(chat_id)
        return {"is_pro": bool(subscription), "subscription": subscription,
                "free_limit": self.settings.free_daily_limit, "used_today": used,
                "remaining_today": max(0, self.settings.free_daily_limit - used),
                "stars": self.settings.subscription_stars, "payments_available": self.ready,
                "support": self.settings.payment_support, "terms_version": TERMS_VERSION,
                "terms": self.terms(), "resets_at": "00:00 МСК"}

    async def create_invoice(self, chat_id: int, agreed: bool = False) -> str:
        if not self.ready:
            raise ValueError("Оплата подписки пока недоступна.")
        if not agreed:
            raise ValueError("Перед оплатой подтверди условия подписки и автоматического продления.")
        async with self._lock:
            if self.storage.subscription(chat_id):
                raise ValueError("У тебя уже есть активная подписка.")
            payload = "pro:" + secrets.token_urlsafe(24)
            self.storage.create_invoice(payload, chat_id, self.settings.subscription_stars, TERMS_VERSION)
            return await self.telegram.call(
                "createInvoiceLink", title="Радар Pro · 30 дней",
                description="Все найденные подходящие заказы и уведомления без дневного лимита. Автопродление каждые 30 дней.",
                payload=payload, provider_token="", currency="XTR",
                prices=[{"label": "Радар Pro · 30 дней", "amount": self.settings.subscription_stars}],
                subscription_period=SUBSCRIPTION_PERIOD)

    async def pre_checkout(self, query: Dict) -> None:
        async with self._lock:
            user_id = query.get("from", {}).get("id")
            query_id = query.get("id", "")
            invoice = self.storage.invoice(query.get("invoice_payload", ""))
            error = "Счёт устарел или не соответствует выбранной подписке. Создай новый через /subscribe."
            valid = bool(self.ready and invoice and invoice["chat_id"] == user_id
                         and invoice["stars"] == query.get("total_amount") and query.get("currency") == "XTR"
                         and invoice["terms_version"] == TERMS_VERSION
                         and invoice["created_at"] >= time.time() - 86400
                         and not invoice["first_charge_id"])
            if valid and self.storage.subscription(user_id):
                valid, error = False, "У тебя уже есть активная подписка. Повторная оплата не нужна."
            if valid and self.storage.checkout_in_progress(user_id, query_id):
                valid, error = False, "Другой платёж ещё обрабатывается. Подожди немного."
            if valid:
                self.storage.reserve_checkout(invoice["payload"], query_id)
            await self.telegram.call("answerPreCheckoutQuery", pre_checkout_query_id=query_id, ok=valid,
                                     **({"error_message": error} if not valid else {}))

    async def successful_payment(self, chat_id: int, payment: Dict) -> bool:
        async with self._lock:
            invoice = self.storage.invoice(payment.get("invoice_payload", ""))
            expires_at = payment.get("subscription_expiration_date")
            charge_id = payment.get("telegram_payment_charge_id")
            if not (invoice and invoice["chat_id"] == chat_id and payment.get("currency") == "XTR"
                    and payment.get("total_amount") == invoice["stars"] and payment.get("is_recurring")
                    and isinstance(charge_id, str) and charge_id
                    and isinstance(expires_at, int) and expires_at > 0):
                raise ValueError("Платёж не соответствует сохранённому счёту.")
            return self.storage.record_payment(charge_id, invoice["payload"], chat_id,
                                               invoice["stars"], expires_at)

    async def cancel(self, chat_id: int) -> bool:
        async with self._lock:
            subscription = self.storage.subscription(chat_id)
            if not subscription:
                return False
            if subscription["renewal_state"] != "canceled":
                await self.telegram.call("editUserStarSubscription", user_id=chat_id,
                                         telegram_payment_charge_id=subscription["first_charge_id"], is_canceled=True)
                self.storage.set_renewal_state(chat_id, subscription["payload"], "canceled")
            return True

    def update_subscription(self, update: Dict) -> None:
        chat_id = update.get("user", {}).get("id")
        payload = update.get("invoice_payload", "")
        state = update.get("state")
        if isinstance(chat_id, int) and state in ("active", "canceled", "failed"):
            self.storage.set_renewal_state(chat_id, payload, state)

    def refund(self, chat_id: int, payment: Dict) -> None:
        invoice = self.storage.invoice(payment.get("invoice_payload", ""))
        if invoice and invoice["chat_id"] == chat_id and payment.get("currency") == "XTR":
            self.storage.refund_payment(chat_id, payment.get("telegram_payment_charge_id", ""))

    def summary(self, chat_id: int) -> str:
        status = self.status(chat_id)
        if status["is_pro"]:
            subscription = status["subscription"]
            return "<b>Радар Pro активен</b>\nДо {}.\nПродление: {}.\n/unsubscribe — отключить продление.".format(
                date_label(subscription["expires_at"]),
                "отключено" if subscription["renewal_state"] == "canceled" else "автоматически")
        return "<b>Бесплатный план</b>\nНовых заказов сегодня: {} из {}.\n/subscribe — Радар Pro за {} Stars / 30 дней.".format(
            status["used_today"], status["free_limit"], status["stars"])
