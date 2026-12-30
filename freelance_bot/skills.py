"""Каталог направлений и прозрачный подбор навыков из свободного описания."""
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, Iterable, Tuple

from .models import Profile
from .text import contains, normalize, parse_terms


@dataclass(frozen=True)
class Skill:
    id: str
    label: str
    terms: Tuple[str, ...]


@dataclass(frozen=True)
class Direction:
    id: str
    label: str
    icon: str
    description: str
    terms: Tuple[str, ...]
    skills: Tuple[Skill, ...]


DIRECTIONS = (
    Direction("development", "Программирование", "code", "Сайты, приложения и сервисы",
              ("разработка", "программирование", "сайт", "frontend", "backend"), (
        Skill("python", "Python", ("python", "django", "fastapi", "flask")),
        Skill("javascript", "JavaScript / React", ("javascript", "typescript", "react", "vue", "node.js")),
        Skill("websites", "Сайты и вёрстка", ("сайт", "верстка", "html", "css", "лендинг")),
        Skill("nocode", "Tilda / WordPress", ("tilda", "тильда", "wordpress", "вебфлоу", "webflow")),
        Skill("mobile", "Мобильные приложения", ("ios", "android", "flutter", "swift", "kotlin")),
        Skill("php", "PHP / 1C-Битрикс", ("php", "laravel", "битрикс", "bitrix")),
    )),
    Direction("automation", "Автоматизация", "bolt", "Боты, интеграции и бизнес-процессы",
              ("автоматизация", "бот", "интеграция", "n8n", "make", "zapier"), (
        Skill("bots", "Telegram-боты", ("бот", "telegram", "телеграм", "aiogram")),
        Skill("integrations", "API и CRM", ("api", "интеграция", "crm", "amocrm", "битрикс24")),
        Skill("workflows", "n8n / Make", ("n8n", "make", "zapier", "автоматизация")),
        Skill("parsing", "Парсинг данных", ("парсинг", "парсер", "scraping", "selenium")),
        Skill("ai", "ИИ и нейросети", ("ии", "нейросет", "chatgpt", "openai", "llm", "искусственный интеллект")),
    )),
    Direction("design", "Дизайн", "pen", "Интерфейсы, графика и айдентика",
              ("дизайн", "дизайнер", "логотип", "иллюстрация", "figma"), (
        Skill("ui", "UI / UX", ("ui", "ux", "figma", "дизайн интерфейса", "веб-дизайн")),
        Skill("branding", "Логотипы и брендинг", ("логотип", "брендинг", "айдентика", "фирменный стиль")),
        Skill("graphics", "Графика и иллюстрации", ("иллюстрация", "баннер", "photoshop", "illustrator")),
        Skill("three_d", "3D и визуализация", ("3d", "3д", "blender", "визуализация", "моделирование")),
        Skill("presentations", "Презентации", ("презентация", "powerpoint", "keynote")),
    )),
    Direction("databases", "Базы данных", "database", "SQL, проектирование и оптимизация",
              ("база данных", "базы данных", "sql", "postgresql", "mysql", "mongodb"), (
        Skill("sql", "SQL / PostgreSQL", ("sql", "postgresql", "postgres", "mysql")),
        Skill("nosql", "MongoDB / Redis", ("mongodb", "redis", "nosql")),
        Skill("data_architecture", "Архитектура и миграции", ("база данных", "базы данных", "миграция", "оптимизация запросов")),
        Skill("etl", "ETL и обработка данных", ("etl", "airflow", "dbt", "обработка данных")),
    )),
    Direction("writing", "Тексты и переводы", "text", "Статьи, редактура и локализация",
              ("копирайтинг", "текст", "статья", "редактор", "перевод"), (
        Skill("copywriting", "Копирайтинг", ("копирайтинг", "копирайтер", "текст", "статья")),
        Skill("editing", "Редактура", ("редактура", "редактор", "корректор", "корректура")),
        Skill("translation", "Переводы", ("перевод", "локализация", "переводчик")),
        Skill("technical_writing", "Документация", ("документация", "технический писатель", "инструкция")),
    )),
    Direction("marketing", "Маркетинг", "chart", "Соцсети, реклама и продвижение",
              ("маркетинг", "smm", "seo", "реклама", "продвижение"), (
        Skill("smm", "Соцсети и SMM", ("smm", "соцсет", "контент-план", "ведение канала")),
        Skill("ads", "Реклама и таргет", ("таргет", "реклама", "директ", "adwords", "контекст")),
        Skill("seo", "SEO", ("seo", "сео", "поисковое продвижение")),
        Skill("marketplaces", "Маркетплейсы", ("wildberries", "ozon", "маркетплейс", "карточка товара")),
    )),
    Direction("media", "Видео и аудио", "play", "Монтаж, анимация и звук",
              ("видео", "монтаж", "аудио", "анимация", "озвучка"), (
        Skill("video", "Видеомонтаж", ("монтаж", "видеомонтаж", "premiere", "davinci", "reels")),
        Skill("motion", "Motion-дизайн", ("motion", "анимация", "after effects")),
        Skill("audio", "Звук и озвучка", ("озвучка", "диктор", "аудио", "звук", "подкаст")),
    )),
    Direction("analytics", "Аналитика и таблицы", "table", "Отчёты, дашборды и исследования",
              ("аналитика", "анализ данных", "excel", "таблица", "дашборд"), (
        Skill("spreadsheets", "Excel / Google Sheets", ("excel", "таблица", "google sheets", "гугл таблицы")),
        Skill("bi", "Power BI / DataLens", ("power bi", "datalens", "дашборд", "tableau")),
        Skill("research", "Анализ данных", ("анализ данных", "pandas", "статистика", "аналитик")),
    )),
)
BY_DIRECTION = {direction.id: direction for direction in DIRECTIONS}
BY_SKILL = {skill.id: skill for direction in DIRECTIONS for skill in direction.skills}


def direction_terms(direction: Direction) -> Tuple[str, ...]:
    return tuple(dict.fromkeys(direction.terms + tuple(term for skill in direction.skills for term in skill.terms)))


@lru_cache(maxsize=1024)
def recognized_directions(text: str) -> Tuple[str, ...]:
    return tuple(direction.id for direction in DIRECTIONS
                 if any(contains(text, term) for term in direction_terms(direction)))


@lru_cache(maxsize=256)
def _queries(directions: Tuple[str, ...], selected: Tuple[str, ...], about: str,
             extras: Tuple[str, ...]) -> Tuple[Tuple[str, Tuple[str, ...]], ...]:
    inferred = {skill.id for direction in DIRECTIONS if not directions or direction.id in directions
                for skill in direction.skills if any(contains(about, term) for term in skill.terms)}
    if not directions:
        terms = tuple(term for skill_id, skill in BY_SKILL.items() if skill_id in inferred for term in skill.terms)
        return (("", tuple(dict.fromkeys(terms + extras))),)
    queries = []
    for direction_id in directions:
        direction = BY_DIRECTION[direction_id]
        specific = [skill for skill in direction.skills if skill.id in selected or skill.id in inferred]
        terms = tuple(term for skill in specific for term in skill.terms) if specific else direction_terms(direction)
        # Сохранённые слова другого направления не расширяют выбранную категорию.
        compatible = tuple(word for word in extras
                           if not recognized_directions(word) or direction_id in recognized_directions(word))
        queries.append((direction_id, tuple(dict.fromkeys(terms + compatible))))
    return tuple(queries)


def profile_queries(profile: Profile) -> Tuple[Tuple[str, Tuple[str, ...]], ...]:
    # Старые профили пересчитываются по выбору пользователя, а не по кэшу keywords.
    if profile.directions:
        return _queries(profile.directions, profile.skill_ids, profile.about, profile.extra_keywords)
    return (("", profile.keywords),)


def profile_keywords(profile: Profile) -> Tuple[str, ...]:
    return tuple(dict.fromkeys(word for _, words in profile_queries(profile) for word in words))


def catalog() -> list:
    return [{"id": direction.id, "label": direction.label, "icon": direction.icon,
             "description": direction.description,
             "skills": [{"id": skill.id, "label": skill.label} for skill in direction.skills]}
            for direction in DIRECTIONS]


def preferences(directions: Iterable[str], skill_ids: Iterable[str], about: str = "",
                extra_keywords: Iterable[str] = ()) -> Dict:
    directions = tuple(dict.fromkeys(directions))
    selected = tuple(dict.fromkeys(skill_ids))
    if any(item not in BY_DIRECTION for item in directions) or any(item not in BY_SKILL for item in selected):
        raise ValueError("Выбери направления и навыки из списка.")
    if not isinstance(about, str) or len(about) > 1000:
        raise ValueError("Описание навыков должно быть короче 1000 символов.")
    for skill_id in selected:
        if not any(skill_id in {skill.id for skill in BY_DIRECTION[item].skills} for item in directions):
            raise ValueError("Выбранный навык должен относиться к выбранному направлению.")
    extra_keywords = tuple(extra_keywords)
    for item in extra_keywords:
        if not isinstance(item, str) or len(item) > 60:
            raise ValueError("Ключевое слово должно быть короче 60 символов.")
    extra_keywords = tuple(dict.fromkeys(normalize(item) for item in extra_keywords if item.strip()))
    queries = _queries(directions, selected, about.strip(), extra_keywords)
    terms = tuple(dict.fromkeys(word for _, words in queries for word in words))
    if not terms:
        raise ValueError("Выбери направление или укажи навыки, например: Python, Figma, SQL.")
    return {"directions": directions, "skill_ids": selected, "about": about.strip(), "keywords": terms,
            "extra_keywords": extra_keywords}


def from_description(text: str) -> Dict:
    normalized = normalize(text)
    directions = [direction.id for direction in DIRECTIONS
                  if any(contains(normalized, term) for term in direction.terms)
                  or any(any(contains(normalized, term) for term in skill.terms) for skill in direction.skills)]
    inferred = [skill.id for direction in DIRECTIONS if direction.id in directions
                for skill in direction.skills if any(contains(normalized, term) for term in skill.terms)]
    extras = ()
    if not inferred and not directions:
        extras = parse_terms(text)
    return preferences(directions, inferred, text, extras)
