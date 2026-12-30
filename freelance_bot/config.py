import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Tuple
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent.parent


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    url: str
    kind: str = "rss"

    @property
    def key(self) -> str:
        # При изменении URL новый источник сначала заполняет кэш без рассылки.
        return self.id + ":" + self.url


def read_env(path: Path) -> Dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or not key.strip().replace("_", "").isalnum():
            raise ConfigError("Неверная строка {} в .env".format(number))
        value = value.strip()
        if value[:1] in ("'", '"') and value[-1:] == value[:1]:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def load_sources(path: Path) -> Tuple[Source, ...]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError("Не удалось прочитать список источников: {}".format(path)) from exc
    if not isinstance(raw, list):
        raise ConfigError("В sources.json должен быть список источников.")
    sources = []
    ids = set()
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("enabled", True), bool):
            raise ConfigError("Неверная запись в sources.json.")
        if not item.get("enabled", True):
            continue
        if any(not isinstance(item.get(key), str) or not item[key].strip()
               for key in ("id", "name", "url")):
            raise ConfigError("Каждому источнику нужны id, name и url.")
        url = urlsplit(item["url"])
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ConfigError("Источнику нужен открытый HTTPS-адрес без логина и пароля.")
        if item["id"] in ids:
            raise ConfigError("Повторяющийся id источника: {}".format(item["id"]))
        ids.add(item["id"])
        kind = item.get("kind", "rss")
        if kind not in ("rss", "kwork"):
            raise ConfigError("Неизвестный тип источника: {}".format(kind))
        if kind == "kwork" and (url.hostname != "kwork.ru" or url.path != "/projects" or url.query):
            raise ConfigError("Для Kwork поддерживается открытая страница https://kwork.ru/projects.")
        sources.append(Source(item["id"], item["name"], item["url"], kind))
    if not sources:
        raise ConfigError("В sources.json должен быть включён хотя бы один источник.")
    return tuple(sources)


@dataclass(frozen=True)
class Settings:
    token: str = field(repr=False)
    sources: Tuple[Source, ...]
    database_path: Path
    poll_interval: int = 300
    request_timeout: int = 20
    max_job_age_days: int = 7
    log_level: str = "INFO"
    free_daily_limit: int = 3
    subscription_stars: int = 200
    payment_support: str = "@your_support"
    webapp_url: str = ""
    webapp_host: str = "127.0.0.1"
    webapp_port: int = 8080
    tunnel_provider: str = "localhost"

    @classmethod
    def load(cls, root: Path = ROOT) -> "Settings":
        values = read_env(root / ".env")

        def value(key: str, default: str) -> str:
            return os.environ.get(key, values.get(key, default))

        def integer(key: str, default: int, minimum: int, maximum: int) -> int:
            try:
                result = int(value(key, str(default)))
            except ValueError as exc:
                raise ConfigError("{} должен быть целым числом.".format(key)) from exc
            if not minimum <= result <= maximum:
                raise ConfigError("{} должен быть от {} до {}.".format(key, minimum, maximum))
            return result

        log_level = value("LOG_LEVEL", "INFO").upper()
        if log_level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            raise ConfigError("LOG_LEVEL: выбери DEBUG, INFO, WARNING или ERROR.")
        webapp_url = value("WEBAPP_URL", "").strip().rstrip("/")
        if webapp_url:
            parsed = urlsplit(webapp_url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ConfigError("WEBAPP_URL должен быть публичным HTTPS-адресом без параметров.")
        support = value("PAYMENT_SUPPORT", "@your_support").strip()
        if support and not (support.startswith("@") or ("@" in support and " " not in support)):
            raise ConfigError("PAYMENT_SUPPORT: укажи Telegram @username или email.")
        provider = value("TUNNEL_PROVIDER", "localhost").strip()
        if provider not in ("localhost", "cloudflare"):
            raise ConfigError("TUNNEL_PROVIDER: выбери localhost или cloudflare.")
        return cls(
            token=value("BOT_TOKEN", "").strip(),
            sources=load_sources(root / value("SOURCES_PATH", "sources.json")),
            database_path=root / value("DATABASE_PATH", "data/bot.sqlite3"),
            poll_interval=integer("POLL_INTERVAL_SECONDS", 300, 60, 86400),
            request_timeout=integer("REQUEST_TIMEOUT_SECONDS", 20, 5, 120),
            max_job_age_days=integer("MAX_JOB_AGE_DAYS", 7, 1, 30),
            log_level=log_level,
            free_daily_limit=integer("FREE_DAILY_LIMIT", 3, 1, 100),
            subscription_stars=integer("SUBSCRIPTION_STARS", 200, 0, 10000),
            payment_support=support,
            webapp_url=webapp_url,
            webapp_host=value("WEBAPP_HOST", "127.0.0.1"),
            webapp_port=integer("WEBAPP_PORT", 8080, 1, 65535),
            tunnel_provider=provider,
        )
