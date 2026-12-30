from html import escape
from typing import Dict

from .formatting import date_label, menu, profile_card
from .matching import parse_terms
from .service import Radar
from .skills import DIRECTIONS, BY_DIRECTION, preferences, from_description
from .miniapp import app_markup
import logging


BUTTONS = {
    "Открыть Радар": "/app",
    "🔎 Найти заказы": "/find",
    "⚙️ Мой профиль": "/profile",
    "🧩 Навыки": "/skills",
    "⏸ Пауза": "/pause",
    "▶️ Возобновить": "/resume",
}
PROMPTS = {
    "about": "Выбери направления ниже или расскажи, что умеешь.\n"
             "Например: делаю Telegram-ботов на Python, автоматизирую таблицы и работаю с SQL.\n"
             "/cancel — отменить.",
    "keywords": "Напиши навыки или типы задач через запятую.\nНапример: python, бот, автоматизация.\n"
                "Заказ подойдёт, если встретится хотя бы одно слово или фраза.\n/cancel — отменить.",
    "excluded": "Какие слова исключить? Например: бесплатно, стажировка, криптовалюта.\n"
                "Слова разделяй запятыми. Знак «-» уберёт исключения.\n/cancel — отменить.",
    "min_budget": "Напиши минимальный бюджет в рублях, например: 10000.\n"
                  "0 — любой бюджет. При пороге больше нуля заказы без суммы или в другой валюте скрываются.\n"
                  "В диапазоне сумм сравнивается верхняя граница, гарантированный гонорар не определяется.\n"
                  "/cancel — отменить.",
}
HELP = (
    "<b>Помогаю находить заказы по твоим навыкам.</b>\n\n"
    "/skills python, бот — слова для поиска\n"
    "/exclude бесплатно, стажировка — исключения\n"
    "/budget 10000 — бюджет от 10 000 ₽; /budget 0 — любой\n"
    "/find — до 5 подходящих заказов из базы\n"
    "/profile — текущие настройки\n"
    "/app — мини-приложение\n/directions — выбрать направления\n/about — описать навыки\n"
    "/subscribe — подписка Pro\n/unsubscribe — отключить продление\n"
    "/terms — условия подписки\n/paysupport — помощь с оплатой\n"
    "/sources — состояние источников\n"
    "/pause — приостановить уведомления\n"
    "/resume — получать новые заказы\n"
    "/cancel — отменить ввод\n"
    "/delete — удалить профиль и историю отправок\n\n"
    "Проверяю заголовок, описание и категории из открытых RSS-лент. "
    "Слова через запятую работают как «или», русские слова ищутся с учётом окончаний. "
    "Открой ссылку на площадке, чтобы проверить актуальность и условия заказа."
)


class Handlers:
    def __init__(self, radar: Radar) -> None:
        self.radar = radar
        self.storage = radar.storage
        self.telegram = radar.telegram
        self.billing = radar.billing

    def menu(self, profile):
        return menu(profile, self.radar.settings.webapp_url)

    def directions_markup(self, profile):
        if self.radar.settings.webapp_url:
            return app_markup(self.radar.settings.webapp_url, "skills")
        buttons = [{"text": ("✓ " if direction.id in profile.directions else "") + direction.label,
                    "callback_data": "direction:" + direction.id} for direction in DIRECTIONS]
        rows = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
        if self.radar.settings.webapp_url:
            rows.insert(0, [{"text": "Открыть мини-приложение", "web_app": {"url": self.radar.settings.webapp_url}}])
        rows.append([{"text": "Готово → показать заказы", "callback_data": "directions:done"}])
        return {"inline_keyboard": rows}

    async def show_plan(self, chat_id):
        if self.radar.settings.webapp_url:
            await self.open_app(chat_id, "plan")
            return
        if self.storage.subscription(chat_id):
            await self.telegram.send(chat_id, self.billing.summary(chat_id))
            return
        if not self.billing.ready:
            await self.telegram.send(chat_id, "Оплата подписки пока недоступна.")
            return
        await self.telegram.send(chat_id, self.billing.terms(), {"inline_keyboard": [[{
            "text": "Согласен, оплатить {} Stars".format(self.radar.settings.subscription_stars),
            "callback_data": "subscribe:agree"}]]})

    async def open_app(self, chat_id, screen="feed", welcome=False):
        profile = self.storage.ensure_user(chat_id)
        if welcome:
            text = ("Привет! Это Радар — подходящие заказы по твоим навыкам.\n\n"
                    "Открой приложение прямо в Telegram: выбери направления, расскажи, что умеешь, "
                    "и посмотри свою подборку.\n\n"
                    "Бесплатно — {} новых заказа в день. Pro — {} Stars за 30 дней.").format(
                        self.radar.settings.free_daily_limit, self.radar.settings.subscription_stars)
            screen = "feed" if profile.keywords else "skills"
        else:
            text = {"feed": "Твоя подборка заказов — в приложении внутри Telegram.",
                    "skills": "Выбери направления и расскажи о своих навыках в приложении.",
                    "plan": "Подписка и управление продлением — в приложении внутри Telegram."}[screen]
        await self.telegram.send(chat_id, text, app_markup(self.radar.settings.webapp_url, screen))

    async def callback(self, query):
        message = query.get("message", {})
        chat = message.get("chat", {})
        chat_id = query.get("from", {}).get("id")
        if chat.get("type") != "private" or chat.get("id") != chat_id or not isinstance(chat_id, int):
            return
        await self.telegram.call("answerCallbackQuery", callback_query_id=query["id"])
        profile = self.storage.ensure_user(chat_id)
        action = query.get("data", "")
        if action.startswith("subscribe") and self.radar.settings.webapp_url:
            await self.open_app(chat_id, "plan")
            return
        if action.startswith("direction:"):
            direction_id = action.partition(":")[2]
            if direction_id not in BY_DIRECTION:
                return
            selected = list(profile.directions)
            selected.remove(direction_id) if direction_id in selected else selected.append(direction_id)
            skills = [skill_id for direction in selected for skill_id in profile.skill_ids
                      if skill_id in {skill.id for skill in BY_DIRECTION[direction].skills}]
            values = preferences(selected, skills, profile.about) if selected else {
                "directions": (), "skill_ids": (), "about": "", "keywords": ()}
            profile = self.storage.save_preferences(chat_id, values)
            await self.telegram.call("editMessageReplyMarkup", chat_id=chat_id, message_id=message["message_id"],
                                     reply_markup=self.directions_markup(profile))
        elif action == "directions:done":
            if not profile.keywords:
                await self.telegram.send(chat_id, "Сначала выбери направление или опиши свои навыки.")
                return
            self.storage.set_pending(chat_id, None)
            await self.telegram.send(chat_id, "Поиск настроен.\n\n" + profile_card(profile), self.menu(profile))
            await self.dispatch({"message": {"chat": chat, "text": "/find"}})
        elif action == "subscribe":
            await self.show_plan(chat_id)
        elif action == "subscribe:agree":
            try:
                link = await self.billing.create_invoice(chat_id, agreed=True)
                await self.telegram.send(chat_id, "Оплати подписку в окне Telegram. Pro включится после подтверждения платежа.",
                    {"inline_keyboard": [[{"text": "Оплатить {} Stars / 30 дней".format(self.radar.settings.subscription_stars), "url": link}]]})
            except ValueError as exc:
                await self.telegram.send(chat_id, escape(str(exc)))

    async def dispatch(self, update: Dict) -> None:
        if "pre_checkout_query" in update:
            await self.billing.pre_checkout(update["pre_checkout_query"])
            return
        if "subscription" in update:
            self.billing.update_subscription(update["subscription"])
            return
        if "callback_query" in update:
            await self.callback(update["callback_query"])
            return
        message = update.get("message", {})
        chat = message.get("chat", {})
        if chat.get("type") != "private" or message.get("from", {}).get("is_bot"):
            return
        chat_id = chat.get("id")
        if isinstance(chat_id, int) and message.get("successful_payment"):
            try:
                added = await self.billing.successful_payment(chat_id, message["successful_payment"])
            except ValueError:
                logging.getLogger(__name__).error("Платёж не соответствует сохранённому счёту; требуется проверка через /paysupport.")
                await self.telegram.send(chat_id, "Не удалось автоматически проверить платёж. /paysupport — помощь.")
                return
            if added:
                self.storage.ensure_user(chat_id)
                await self.telegram.send(chat_id, "Подписка включена!\n\n" + self.billing.summary(chat_id))
            return
        if isinstance(chat_id, int) and message.get("refunded_payment"):
            self.billing.refund(chat_id, message["refunded_payment"])
            return
        text = message.get("text")
        if not isinstance(chat_id, int) or not isinstance(text, str) or not text.strip():
            return
        text = BUTTONS.get(text.strip(), text.strip())
        profile = self.storage.ensure_user(chat_id)
        if not text.startswith("/"):
            if profile.pending_field:
                await self.save_field(chat_id, profile.pending_field, text)
            elif not profile.keywords:
                await self.save_field(chat_id, "about", text)
            else:
                await self.telegram.send(chat_id, "Чтобы изменить навыки, нажми «🧩 Навыки».\n/help — все команды.", self.menu(profile))
            return
        command, _, argument = text.partition(" ")
        command = command.split("@", 1)[0].lower()
        argument = argument.strip()
        self.storage.set_pending(chat_id, None)
        if self.radar.settings.webapp_url:
            if command == "/start":
                await self.open_app(chat_id, welcome=True)
                return
            screen = {"/app": "feed", "/profile": "skills", "/directions": "skills", "/about": "skills",
                      "/skills": "skills", "/subscribe": "plan"}.get(command)
            if screen and not argument:
                await self.open_app(chat_id, screen)
                return
        if command == "/start":
            if profile.keywords:
                await self.telegram.send(chat_id, profile_card(profile) + "\n\n" + self.billing.summary(chat_id), self.menu(profile))
            else:
                self.storage.set_pending(chat_id, "about")
                await self.telegram.send(chat_id,
                    "Привет! Я Радар — подбираю заказы с FL.ru, Workspace и Kwork.\n"
                    "Бесплатно — 3 новых заказа в день, Pro — без дневного лимита.\n\n"
                    + PROMPTS["about"], self.directions_markup(profile))
        elif command in ("/app", "/directions", "/about"):
            if command == "/app" and self.radar.settings.webapp_url:
                await self.telegram.send(chat_id, "Подборка заказов, навыки и подписка — в мини-приложении.",
                    {"inline_keyboard": [[{"text": "Открыть Радар", "web_app": {"url": self.radar.settings.webapp_url}}]]})
            elif command == "/app":
                await self.telegram.send(chat_id, "Мини-приложение ещё не опубликовано. Навыки можно выбрать здесь.", self.directions_markup(profile))
            else:
                self.storage.set_pending(chat_id, "about")
                await self.telegram.send(chat_id, PROMPTS["about"], self.directions_markup(profile))
        elif command in ("/skills", "/exclude", "/budget"):
            field = {"/skills": "keywords", "/exclude": "excluded", "/budget": "min_budget"}[command]
            if argument:
                await self.save_field(chat_id, field, argument)
            else:
                self.storage.set_pending(chat_id, "about" if field == "keywords" else field)
                await self.telegram.send(chat_id, PROMPTS["about"] if field == "keywords" else PROMPTS[field],
                                         self.directions_markup(profile) if field == "keywords" else None)
        elif command == "/profile":
            await self.telegram.send(chat_id, profile_card(profile) + "\n\n" + self.billing.summary(chat_id), self.menu(profile))
        elif command in ("/pause", "/stop", "/resume"):
            enabled = command == "/resume"
            profile = self.storage.update_user(chat_id, "enabled", enabled)
            reply = "Уведомления включены. Буду присылать новые заказы после этого момента." if enabled else "Уведомления на паузе. /resume — включить."
            if enabled and not profile.keywords:
                reply += "\nСначала укажи навыки: /skills"
            await self.telegram.send(chat_id, reply, self.menu(profile))
        elif command == "/find":
            if not profile.keywords:
                await self.telegram.send(chat_id, "Сначала укажи навыки: /skills")
                return
            matches = self.radar.matches(profile)[:5]
            if not matches:
                await self.telegram.send(chat_id,
                    "Подходящих заказов в базе пока нет. Попробуй добавить навыки или уменьшить бюджет.\n"
                    "Проверка площадок может ещё идти — /sources покажет её состояние.")
            else:
                sent = 0
                for job, terms in matches:
                    sent += bool(await self.radar.send_job(chat_id, job, terms, manual=True))
                if sent < len(matches) and not self.storage.subscription(chat_id):
                    await self.radar.limit_notice(chat_id)
        elif command == "/sources":
            lines = ["<b>Источники</b>"]
            for source in self.radar.settings.sources:
                state = self.storage.source_state(source)
                status = "ожидает первой проверки"
                if state.get("last_success"):
                    status = "обновлён " + date_label(state["last_success"])
                if state.get("error"):
                    status += "; " + state["error"]
                lines.append("• {}: {}".format(escape(source.name), escape(status)))
            lines.append("\nИнтервал: {} сек. В базе — заказы за последние {} дн.\n"
                         "RSS содержит часть объявлений площадок и может сокращать описания.".format(
                             self.radar.settings.poll_interval, self.radar.settings.max_job_age_days))
            await self.telegram.send(chat_id, "\n".join(lines))
        elif command == "/cancel":
            await self.telegram.send(chat_id, "Ввод отменён.", self.menu(profile))
        elif command in ("/subscribe", "/terms", "/paysupport", "/unsubscribe"):
            if command == "/subscribe":
                await self.show_plan(chat_id)
            elif command == "/terms":
                await self.telegram.send(chat_id, self.billing.terms())
            elif command == "/paysupport":
                await self.telegram.send(chat_id, "Поддержка оплаты: {}.\nПриложи идентификатор платежа из квитанции Telegram.".format(escape(self.radar.settings.payment_support)))
            else:
                canceled = await self.billing.cancel(chat_id)
                await self.telegram.send(chat_id, "Продление отключено, оплаченный доступ сохраняется до конца периода." if canceled else "Активной подписки нет.")
        elif command == "/delete":
            await self.billing.cancel(chat_id)
            self.storage.delete_user(chat_id)
            await self.telegram.send(chat_id, "Профиль и история отправок удалены. Продление подписки отключено.\n"
                                     "/start — настроить заново.", {"remove_keyboard": True})
        else:
            await self.telegram.send(chat_id, HELP, self.menu(profile))

    async def save_field(self, chat_id: int, field: str, argument: str) -> None:
        try:
            if field == "about":
                values = from_description(argument)
                profile = self.storage.save_preferences(chat_id, values)
                await self.telegram.send(chat_id, "Сохранил навыки. /find — посмотреть заказы.\n\n" + profile_card(profile), self.menu(profile))
                return
            elif field == "min_budget":
                cleaned = "".join(argument.split())
                if not cleaned.isascii() or not cleaned.isdigit() or len(cleaned) > 9:
                    raise ValueError("Напиши целое число от 0 до 100 000 000, например: 10000.")
                value = int(cleaned)
                if value > 100000000:
                    raise ValueError("Максимальный порог — 100 000 000 ₽.")
            else:
                value = parse_terms(argument)
        except ValueError as exc:
            self.storage.set_pending(chat_id, field)
            await self.telegram.send(chat_id, escape(str(exc)) + "\n/cancel — отменить.")
            return
        if field == "keywords":
            profile = self.storage.save_preferences(chat_id, {"directions": (), "skill_ids": (), "about": "",
                                                               "keywords": value, "extra_keywords": value})
        else:
            profile = self.storage.update_user(chat_id, field, value)
        await self.telegram.send(chat_id, "Сохранил настройки. /find — посмотреть подходящие заказы.\n\n"
                                 + profile_card(profile), self.menu(profile))
