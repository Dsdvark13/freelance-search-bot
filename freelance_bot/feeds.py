import hashlib
import re
import socket
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from .config import Source
from .models import Job


MAX_FEED_BYTES = 2 * 1024 * 1024
USER_AGENT = "FreelanceRadar/0.2 (public job sources reader)"


class FeedError(ValueError):
    pass


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("script", "style"):
            self.hidden += 1
        if tag in ("br", "p", "div", "li") and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)
        if tag in ("p", "div", "li") and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def plain_text(value: str) -> str:
    parser = TextExtractor()
    parser.feed(value)
    return "\n".join(
        line.strip() for line in re.sub(r"[^\S\n]+", " ", "".join(parser.parts)).splitlines()
        if line.strip()
    )


def canonical_url(value: str, base: str) -> Optional[str]:
    try:
        url = urlsplit(urljoin(base, value.strip()))
        if url.scheme not in ("https", "http") or not url.hostname or url.username or url.password:
            return None
        query = [(key, val) for key, val in parse_qsl(url.query, keep_blank_values=True)
                 if not key.lower().startswith("utm_") and key.lower() not in ("fbclid", "gclid")]
        return urlunsplit((url.scheme.lower(), url.netloc.lower(), url.path, urlencode(query), ""))
    except ValueError:
        return None


NUMBER = r"\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d{1,2})?"
MONEY = re.compile(
    r"(?:(?:от|до)\s+)?(?P<amount>" + NUMBER + r")"
    r"(?:\s*(?:[-–—]|до)\s*(?P<upper>" + NUMBER + r"))?\s*"
    r"(?P<currency>₽|руб(?:лей|ля|\.)?|RUB\b|RUR\b|UAH\b|грн\.?|USD\b|\$|EUR\b|€)",
    re.IGNORECASE,
)
PREFIX_MONEY = re.compile(r"(?P<currency>[$€])\s*(?P<amount>" + NUMBER + r")")


def extract_budget(title: str, description: str) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    candidates = [title]
    candidates += re.findall(r"(?:бюджет|оплата|стоимость)\s*[:—-]?\s*([^\n]{1,90})",
                             description, re.IGNORECASE)
    for candidate in candidates:
        match = MONEY.search(candidate) or PREFIX_MONEY.search(candidate)
        if not match:
            continue
        groups = match.groupdict()
        amount = groups.get("upper") or groups["amount"]
        amount = re.sub(r"\s", "", amount).replace(",", ".")
        currency = groups["currency"].lower()
        if currency in ("₽", "rub", "rur") or currency.startswith("руб"):
            currency = "RUB"
        elif currency.startswith("грн") or currency == "uah":
            currency = "UAH"
        elif currency in ("$", "usd"):
            currency = "USD"
        else:
            currency = "EUR"
        return int(float(amount)), currency, match.group(0).strip()
    return None, None, None


def parse_date(value: str) -> Optional[float]:
    if not value:
        return None
    try:
        try:
            date = parsedate_to_datetime(value)
        except (ValueError, TypeError):
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return date.timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def child_text(element: ET.Element, *names: str) -> str:
    for name in names:
        for child in element:
            if local_name(child.tag) == name:
                return " ".join(child.itertext()).strip()
    return ""


def parse_feed(data: bytes, source: Source) -> List[Job]:
    if len(data) > MAX_FEED_BYTES:
        raise FeedError("Лента превышает ограничение 2 МБ.")
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.IGNORECASE):
        raise FeedError("Лента содержит неподдерживаемые XML-объявления.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise FeedError("Источник вернул некорректный XML.") from exc
    if local_name(root.tag) not in ("rss", "RDF", "feed"):
        raise FeedError("Источник вернул не RSS/Atom-ленту.")
    jobs = []
    seen = set()
    for entry in root.iter():
        if local_name(entry.tag) not in ("item", "entry"):
            continue
        title = plain_text(child_text(entry, "title"))[:240]
        description = plain_text(child_text(entry, "encoded", "description", "summary", "content"))
        link = child_text(entry, "link")
        if not link:
            link = next((child.get("href", "") for child in entry
                         if local_name(child.tag) == "link" and child.get("rel", "alternate") == "alternate"), "")
        if not link:
            link = child_text(entry, "guid", "id")
        url = canonical_url(link, source.url) if link else None
        if not title or not url or url in seen:
            continue
        seen.add(url)
        categories = tuple(plain_text(child.get("term") or "".join(child.itertext()))[:120]
                           for child in entry if local_name(child.tag) == "category")[:20]
        amount, currency, label = extract_budget(title, description)
        jobs.append(Job(
            id=hashlib.sha256(url.encode("utf-8")).hexdigest(),
            source_key=source.key, source_name=source.name, title=title,
            description=description[:6000], url=url, categories=categories,
            published_at=parse_date(child_text(entry, "pubDate", "published", "date", "updated")),
            budget_amount=amount, budget_currency=currency, budget_label=label,
        ))
    return jobs


@dataclass(frozen=True)
class FeedResult:
    jobs: Tuple[Job, ...] = ()
    etag: Optional[str] = None
    modified: Optional[str] = None
    not_modified: bool = False


def fetch_feed(source: Source, timeout: int = 20,
               etag: Optional[str] = None, modified: Optional[str] = None) -> FeedResult:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"}
    if etag:
        headers["If-None-Match"] = etag
    if modified:
        headers["If-Modified-Since"] = modified
    try:
        with urlopen(Request(source.url, headers=headers), timeout=timeout) as response:
            data = response.read(MAX_FEED_BYTES + 1)
            return FeedResult(tuple(parse_feed(data, source)), response.headers.get("ETag"),
                              response.headers.get("Last-Modified"))
    except HTTPError as exc:
        if exc.code == 304:
            return FeedResult(etag=etag, modified=modified, not_modified=True)
        raise FeedError("Источник ответил HTTP {}.".format(exc.code)) from None
    except (URLError, OSError, socket.timeout) as exc:
        raise FeedError("Не удалось загрузить ленту: {}.".format(type(exc).__name__)) from None
