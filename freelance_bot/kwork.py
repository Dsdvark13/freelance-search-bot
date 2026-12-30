"""Читает только данные, встроенные в публичную страницу биржи Kwork."""
import hashlib
import json
import re
from datetime import datetime
from typing import List, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .config import Source
from .feeds import FeedError, FeedResult, USER_AGENT, plain_text
from .formatting import MSK
from .models import Job


MAX_PAGE_BYTES = 3 * 1024 * 1024


def kwork_date(value: object) -> Optional[float]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=MSK).timestamp()
    except ValueError:
        return None


def parse_kwork(data: bytes, source: Source) -> List[Job]:
    if len(data) > MAX_PAGE_BYTES:
        raise FeedError("Страница Kwork превышает ограничение 3 МБ.")
    page = data.decode("utf-8", errors="replace")
    match = re.search(r"\bwindow\.stateData\s*=\s*(?=\{)", page)
    if not match:
        raise FeedError("Kwork не отдал открытые данные проектов. Вход и обход защиты не используются.")
    try:
        state, _ = json.JSONDecoder().raw_decode(page, match.end())
        projects = state["wantsListData"]["pagination"]["data"]
        if not isinstance(projects, list):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        raise FeedError("Формат публичной страницы Kwork изменился.") from None
    jobs = []
    for item in projects:
        if not isinstance(item, dict) or item.get("status") != "active" or item.get("isWantArchive"):
            continue
        identifier = str(item.get("id", ""))
        title = item.get("name")
        description = item.get("description", "")
        if not identifier.isdigit() or not isinstance(title, str) or not isinstance(description, str):
            continue
        url = "https://kwork.ru/projects/{}/view".format(identifier)
        try:
            amount = int(float(item["priceLimit"]))
            if amount <= 0:
                amount = None
        except (ValueError, TypeError, KeyError, OverflowError):
            amount = None
        jobs.append(Job(
            id=hashlib.sha256(url.encode()).hexdigest(), source_key=source.key, source_name=source.name,
            title=plain_text(title)[:240], description=plain_text(description)[:6000], url=url,
            published_at=kwork_date(item.get("date_active")) or kwork_date(item.get("date_create")),
            expires_at=kwork_date(item.get("date_expire")), budget_amount=amount,
            budget_currency="RUB" if amount is not None else None,
            budget_label="до {:,} ₽".format(amount).replace(",", " ") if amount is not None else None,
        ))
    return jobs


def fetch_kwork(source: Source, timeout: int = 20, etag: Optional[str] = None,
                modified: Optional[str] = None) -> FeedResult:
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html"}
    if etag:
        headers["If-None-Match"] = etag
    if modified:
        headers["If-Modified-Since"] = modified
    try:
        with urlopen(Request(source.url, headers=headers), timeout=timeout) as response:
            return FeedResult(tuple(parse_kwork(response.read(MAX_PAGE_BYTES + 1), source)),
                              response.headers.get("ETag"), response.headers.get("Last-Modified"))
    except HTTPError as exc:
        if exc.code == 304:
            return FeedResult(etag=etag, modified=modified, not_modified=True)
        raise FeedError("Kwork ответил HTTP {}.".format(exc.code)) from None
    except (URLError, OSError) as exc:
        raise FeedError("Не удалось загрузить открытую страницу Kwork: {}.".format(type(exc).__name__)) from None
