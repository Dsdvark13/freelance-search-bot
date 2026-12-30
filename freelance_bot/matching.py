import re
from typing import Tuple

from .models import Job, Profile
from .skills import profile_queries, recognized_directions
from .text import contains, normalize, parse_terms


def direction_matches(job: Job, direction: str) -> bool:
    categories = set()
    for category in job.categories:
        parent, _, child = category.partition(" / ")
        # «Сайты» — общий раздел: его подразделом может быть именно дизайн.
        label = child if normalize(parent) == "сайты" else parent
        categories.update(recognized_directions(label))
    if categories:
        return direction in categories
    title = re.sub(r"\bпо\s+(?:готов[а-я]*\s+)?(?:макет[а-я]*|дизайн[а-я]*)[^,.!?;\n]*", "", normalize(job.title))
    primary = set(recognized_directions(title))
    if primary:
        # Заголовок и категория важнее случайного упоминания навыка в описании.
        return direction in primary
    described = recognized_directions(job.description)
    # Редкие инструменты допустимы, если нет признаков другой категории.
    return not described or direction in described


def match_job(job: Job, profile: Profile) -> Tuple[str, ...]:
    text = " ".join((job.title, job.description, " ".join(job.categories)))
    if any(contains(text, word) for word in profile.excluded):
        return ()
    if profile.min_budget and (job.budget_currency != "RUB" or job.budget_amount is None
                               or job.budget_amount < profile.min_budget):
        return ()
    terms = []
    for direction, keywords in profile_queries(profile):
        if direction and not direction_matches(job, direction):
            continue
        terms.extend(word for word in keywords if contains(text, word))
    return tuple(dict.fromkeys(terms))


def relevance(job: Job, terms: Tuple[str, ...]) -> int:
    return len(terms) + 2 * sum(contains(job.title, term) for term in terms)
