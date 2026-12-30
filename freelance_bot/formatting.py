from datetime import datetime, timedelta, timezone
from html import escape
from typing import Dict, Tuple

from .models import Job, Profile
from .skills import profile_keywords


MSK = timezone(timedelta(hours=3))


def date_label(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, MSK).strftime("%d.%m %H:%M МСК")


def job_card(job: Job, terms: Tuple[str, ...]) -> str:
    lines = ["<b>" + escape(job.title) + "</b>", escape(job.source_name)]
    if job.budget_label:
        lines.append("💰 " + escape(job.budget_label))
    else:
        lines.append("💰 Бюджет в ленте не указан")
    if job.published_at is not None:
        lines.append("🕒 " + date_label(job.published_at))
    if job.categories:
        lines.append("📂 " + escape(", ".join(job.categories)[:250]))
    if job.description:
        lines.extend(["", escape(job.description[:650]) + ("…" if len(job.description) > 650 else "")])
    lines.extend(["", "Совпало: " + escape(", ".join(terms)[:250])])
    return "\n".join(lines)


def job_button(job: Job) -> Dict:
    return {"inline_keyboard": [[{"text": "Открыть заказ ↗", "url": job.url}]]}


def menu(profile: Profile, webapp_url: str = "") -> Dict:
    toggle = "⏸ Пауза" if profile.enabled else "▶️ Возобновить"
    keyboard = {"keyboard": [[{"text": "🔎 Найти заказы"}, {"text": "⚙️ Мой профиль"}],
                         [{"text": "🧩 Навыки"}, {"text": toggle}]], "resize_keyboard": True}
    if webapp_url:
        # Подписанный initData есть у inline/menu-запуска; обычная кнопка вызывает /app.
        keyboard["keyboard"].insert(0, [{"text": "Открыть Радар"}])
    return keyboard


def profile_card(profile: Profile) -> str:
    keywords = profile_keywords(profile)
    status = "включены" if profile.enabled and keywords else "на паузе"
    if not keywords:
        status = "ожидают настройки навыков"
    return (
        "<b>Твой профиль</b>\n\n"
        "Навыки: {}\nИсключения: {}\nМинимальный бюджет: {}\nУведомления: {}\n\n"
        "/skills — изменить навыки\n/exclude — исключить слова\n/budget — изменить бюджет\n"
        "/find — последние подходящие заказы\n/sources — состояние площадок\n"
        "/pause и /resume — управлять уведомлениями\n/delete — удалить профиль"
    ).format(escape(", ".join(keywords)[:1100]) or "не заданы",
             escape(", ".join(profile.excluded)) or "нет",
             "{:,} ₽".format(profile.min_budget).replace(",", " ") if profile.min_budget else "любой",
             status)
