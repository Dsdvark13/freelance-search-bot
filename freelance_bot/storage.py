import json
import sqlite3
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import Source
from .feeds import FeedResult
from .models import Job, Profile
from .formatting import MSK
from datetime import datetime


class Storage:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(path))
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                chat_id INTEGER PRIMARY KEY,
                keywords TEXT NOT NULL DEFAULT '[]',
                excluded TEXT NOT NULL DEFAULT '[]',
                min_budget INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                notify_since REAL NOT NULL,
                pending_field TEXT
            );
            CREATE TABLE IF NOT EXISTS source_state (
                source_key TEXT PRIMARY KEY,
                initialized INTEGER NOT NULL DEFAULT 0,
                etag TEXT,
                modified TEXT,
                last_success REAL,
                error TEXT
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                source_key TEXT NOT NULL,
                source_name TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                url TEXT NOT NULL UNIQUE,
                categories TEXT NOT NULL,
                published_at REAL,
                budget_amount INTEGER,
                budget_currency TEXT,
                budget_label TEXT,
                discovered_at REAL NOT NULL,
                notifiable INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS jobs_discovered ON jobs(discovered_at);
            CREATE TABLE IF NOT EXISTS deliveries (
                chat_id INTEGER NOT NULL REFERENCES users(chat_id) ON DELETE CASCADE,
                job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                sent_at REAL NOT NULL,
                PRIMARY KEY (chat_id, job_id)
            );
            CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS job_access (
                chat_id INTEGER NOT NULL,
                job_id TEXT NOT NULL,
                day TEXT NOT NULL,
                plan TEXT NOT NULL,
                PRIMARY KEY (chat_id, job_id)
            );
            CREATE INDEX IF NOT EXISTS access_day ON job_access(chat_id, day, plan);
            CREATE TABLE IF NOT EXISTS quota_notices (
                chat_id INTEGER NOT NULL, day TEXT NOT NULL,
                PRIMARY KEY (chat_id, day)
            );
            CREATE TABLE IF NOT EXISTS invoices (
                payload TEXT PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                stars INTEGER NOT NULL,
                created_at REAL NOT NULL,
                terms_version TEXT NOT NULL,
                first_charge_id TEXT,
                checkout_at REAL,
                checkout_id TEXT,
                renewal_state TEXT NOT NULL DEFAULT 'pending'
            );
            CREATE TABLE IF NOT EXISTS payments (
                charge_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL REFERENCES invoices(payload),
                chat_id INTEGER NOT NULL,
                stars INTEGER NOT NULL,
                paid_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                refunded INTEGER NOT NULL DEFAULT 0
            );
        """)
        # Добавления совместимы с базой первой версии; существующие записи сохраняются.
        migrations = {"users": {"directions": "TEXT NOT NULL DEFAULT '[]'",
                                "skill_ids": "TEXT NOT NULL DEFAULT '[]'",
                                "extra_keywords": "TEXT NOT NULL DEFAULT '[]'",
                                "about": "TEXT NOT NULL DEFAULT ''"},
                      "jobs": {"expires_at": "REAL"},
                      "invoices": {"checkout_at": "REAL", "checkout_id": "TEXT"}}
        with self.connection:
            for table, columns in migrations.items():
                existing = {row[1] for row in self.connection.execute("PRAGMA table_info({})".format(table))}
                for name, declaration in columns.items():
                    if name not in existing:
                        self.connection.execute("ALTER TABLE {} ADD COLUMN {} {}".format(table, name, declaration))

    def close(self) -> None:
        self.connection.close()

    @staticmethod
    def _profile(row: sqlite3.Row) -> Profile:
        return Profile(row["chat_id"], tuple(json.loads(row["keywords"])),
                       tuple(json.loads(row["excluded"])), row["min_budget"],
                       bool(row["enabled"]), row["notify_since"], row["pending_field"],
                       tuple(json.loads(row["directions"])), tuple(json.loads(row["skill_ids"])), row["about"],
                       tuple(json.loads(row["extra_keywords"])))

    def get_user(self, chat_id: int) -> Optional[Profile]:
        row = self.connection.execute("SELECT * FROM users WHERE chat_id = ?", (chat_id,)).fetchone()
        return self._profile(row) if row else None

    def ensure_user(self, chat_id: int, now: Optional[float] = None) -> Profile:
        with self.connection:
            self.connection.execute(
                "INSERT OR IGNORE INTO users(chat_id, notify_since) VALUES (?, ?)",
                (chat_id, time.time() if now is None else now))
        profile = self.get_user(chat_id)
        assert profile is not None
        return profile

    def update_user(self, chat_id: int, field: str, value: object,
                    now: Optional[float] = None) -> Profile:
        if field not in ("keywords", "excluded", "min_budget", "enabled"):
            raise ValueError("Неизвестное поле профиля.")
        if field in ("keywords", "excluded"):
            value = json.dumps(value, ensure_ascii=False)
        with self.connection:
            self.connection.execute(
                "UPDATE users SET {} = ?, pending_field = NULL, notify_since = ? WHERE chat_id = ?".format(field),
                (value, time.time() if now is None else now, chat_id))
        profile = self.get_user(chat_id)
        assert profile is not None
        return profile

    def set_pending(self, chat_id: int, field: Optional[str]) -> None:
        with self.connection:
            self.connection.execute("UPDATE users SET pending_field = ? WHERE chat_id = ?", (field, chat_id))

    def save_preferences(self, chat_id: int, values: Dict, min_budget: Optional[int] = None,
                         excluded: Optional[Tuple[str, ...]] = None) -> Profile:
        self.ensure_user(chat_id)
        current = self.get_user(chat_id)
        assert current is not None
        with self.connection:
            self.connection.execute("""
                UPDATE users SET directions = ?, skill_ids = ?, about = ?, keywords = ?, extra_keywords = ?,
                    min_budget = ?, excluded = ?, notify_since = ?, pending_field = NULL WHERE chat_id = ?
            """, (json.dumps(values["directions"]), json.dumps(values["skill_ids"]), values["about"],
                  json.dumps(values["keywords"], ensure_ascii=False),
                  json.dumps(values.get("extra_keywords", ()), ensure_ascii=False),
                  current.min_budget if min_budget is None else min_budget,
                  json.dumps(current.excluded if excluded is None else excluded, ensure_ascii=False),
                  time.time(), chat_id))
        result = self.get_user(chat_id)
        assert result is not None
        return result

    def subscribers(self) -> List[Profile]:
        rows = self.connection.execute("SELECT * FROM users WHERE enabled = 1 AND keywords != '[]'").fetchall()
        return [self._profile(row) for row in rows]

    def delete_user(self, chat_id: int) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM users WHERE chat_id = ?", (chat_id,))

    def source_state(self, source: Source) -> Dict:
        row = self.connection.execute("SELECT * FROM source_state WHERE source_key = ?", (source.key,)).fetchone()
        return dict(row) if row else {}

    def source_error(self, source: Source, error: str) -> None:
        with self.connection:
            self.connection.execute("""
                INSERT INTO source_state(source_key, error) VALUES (?, ?)
                ON CONFLICT(source_key) DO UPDATE SET error = excluded.error
            """, (source.key, error))

    def ingest(self, source: Source, result: FeedResult, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        initialized = bool(self.source_state(source).get("initialized"))
        inserted = 0
        with self.connection:
            for job in result.jobs:
                cursor = self.connection.execute("""
                    INSERT OR IGNORE INTO jobs (
                        id, source_key, source_name, title, description, url, categories,
                        published_at, budget_amount, budget_currency, budget_label, discovered_at, notifiable
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (job.id, job.source_key, job.source_name, job.title, job.description, job.url,
                      json.dumps(job.categories, ensure_ascii=False), job.published_at,
                      job.budget_amount, job.budget_currency, job.budget_label, now, int(initialized)))
                inserted += cursor.rowcount
                # Изменения текста и бюджета обновляются без повторной рассылки.
                self.connection.execute("""
                    UPDATE jobs SET title = ?, description = ?, categories = ?,
                        budget_amount = ?, budget_currency = ?, budget_label = ?,
                        notifiable = CASE WHEN source_key != ? AND ? = 0 THEN 0 ELSE notifiable END,
                        source_key = ?, source_name = ?, published_at = ?, expires_at = ? WHERE id = ?
                """, (job.title, job.description, json.dumps(job.categories, ensure_ascii=False),
                      job.budget_amount, job.budget_currency, job.budget_label, source.key, int(initialized),
                      job.source_key, job.source_name, job.published_at, job.expires_at, job.id))
            self.connection.execute("""
                INSERT INTO source_state(source_key, initialized, etag, modified, last_success, error)
                VALUES (?, 1, ?, ?, ?, NULL)
                ON CONFLICT(source_key) DO UPDATE SET initialized = 1,
                    etag = excluded.etag, modified = excluded.modified,
                    last_success = excluded.last_success, error = NULL
            """, (source.key, result.etag, result.modified, now))
        return inserted

    def jobs(self, max_age_days: int, profile: Optional[Profile] = None,
             now: Optional[float] = None) -> List[Job]:
        now = time.time() if now is None else now
        sql = """
            SELECT j.* FROM jobs j
            WHERE COALESCE(j.published_at, j.discovered_at) >= ?
              AND COALESCE(j.published_at, j.discovered_at) <= ?
              AND (j.expires_at IS NULL OR j.expires_at > ?)
        """
        values: Tuple = (now - max_age_days * 86400, now + 300, now)
        if profile is not None:
            sql += """
                AND j.notifiable = 1 AND j.discovered_at >= ?
                AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.chat_id = ? AND d.job_id = j.id)
            """
            values += (profile.notify_since, profile.chat_id)
        sql += " ORDER BY COALESCE(j.published_at, j.discovered_at) DESC, j.id"
        return [Job(
            id=row["id"], source_key=row["source_key"], source_name=row["source_name"],
            title=row["title"], description=row["description"], url=row["url"],
            categories=tuple(json.loads(row["categories"])), published_at=row["published_at"],
            budget_amount=row["budget_amount"], budget_currency=row["budget_currency"], budget_label=row["budget_label"],
            expires_at=row["expires_at"],
        ) for row in self.connection.execute(sql, values).fetchall()]

    def mark_delivered(self, chat_id: int, job_id: str) -> None:
        with self.connection:
            self.connection.execute("INSERT OR IGNORE INTO deliveries VALUES (?, ?, ?)",
                                    (chat_id, job_id, time.time()))

    def was_delivered(self, chat_id: int, job_id: str) -> bool:
        return self.connection.execute(
            "SELECT 1 FROM deliveries WHERE chat_id = ? AND job_id = ?", (chat_id, job_id)
        ).fetchone() is not None

    def is_pending(self, profile: Profile, job_id: str) -> bool:
        return self.connection.execute("""
            SELECT 1 FROM jobs j WHERE j.id = ? AND j.notifiable = 1 AND j.discovered_at >= ?
            AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.chat_id = ? AND d.job_id = j.id)
        """, (job_id, profile.notify_since, profile.chat_id)).fetchone() is not None

    @staticmethod
    def day(now: Optional[float] = None) -> str:
        return datetime.fromtimestamp(time.time() if now is None else now, MSK).strftime("%Y-%m-%d")

    def free_usage(self, chat_id: int, now: Optional[float] = None) -> int:
        return self.connection.execute(
            "SELECT COUNT(*) FROM job_access WHERE chat_id = ? AND day = ? AND plan = 'free'",
            (chat_id, self.day(now))).fetchone()[0]

    def has_access(self, chat_id: int, job_id: str) -> bool:
        return self.connection.execute("SELECT 1 FROM job_access WHERE chat_id = ? AND job_id = ?",
                                       (chat_id, job_id)).fetchone() is not None

    def grant_access(self, chat_id: int, job_id: str, paid: bool, now: Optional[float] = None) -> None:
        with self.connection:
            self.connection.execute("INSERT OR IGNORE INTO job_access VALUES (?, ?, ?, ?)",
                                    (chat_id, job_id, self.day(now), "pro" if paid else "free"))

    def notice_sent(self, chat_id: int) -> bool:
        return self.connection.execute("SELECT 1 FROM quota_notices WHERE chat_id = ? AND day = ?",
                                       (chat_id, self.day())).fetchone() is not None

    def mark_notice(self, chat_id: int) -> None:
        with self.connection:
            self.connection.execute("INSERT OR IGNORE INTO quota_notices VALUES (?, ?)", (chat_id, self.day()))

    def create_invoice(self, payload: str, chat_id: int, stars: int, terms_version: str) -> None:
        with self.connection:
            self.connection.execute("INSERT INTO invoices(payload, chat_id, stars, created_at, terms_version) VALUES (?, ?, ?, ?, ?)",
                                    (payload, chat_id, stars, time.time(), terms_version))

    def invoice(self, payload: str) -> Optional[Dict]:
        row = self.connection.execute("SELECT * FROM invoices WHERE payload = ?", (payload,)).fetchone()
        return dict(row) if row else None

    def record_payment(self, charge_id: str, payload: str, chat_id: int, stars: int, expires_at: float) -> bool:
        with self.connection:
            cursor = self.connection.execute("INSERT OR IGNORE INTO payments VALUES (?, ?, ?, ?, ?, ?, 0)",
                                             (charge_id, payload, chat_id, stars, time.time(), expires_at))
            if cursor.rowcount:
                self.connection.execute("""
                    UPDATE invoices SET first_charge_id = COALESCE(first_charge_id, ?),
                        renewal_state = CASE WHEN renewal_state = 'canceled' THEN renewal_state ELSE 'active' END
                    WHERE payload = ?
                """, (charge_id, payload))
            return bool(cursor.rowcount)

    def checkout_in_progress(self, chat_id: int, query_id: str) -> bool:
        return self.connection.execute("""
            SELECT 1 FROM invoices WHERE chat_id = ? AND checkout_at > ?
                AND first_charge_id IS NULL AND checkout_id != ?
        """, (chat_id, time.time() - 600, query_id)).fetchone() is not None

    def reserve_checkout(self, payload: str, query_id: str) -> None:
        with self.connection:
            self.connection.execute("UPDATE invoices SET checkout_at = ?, checkout_id = ? WHERE payload = ?",
                                    (time.time(), query_id, payload))

    def subscription(self, chat_id: int, now: Optional[float] = None) -> Optional[Dict]:
        row = self.connection.execute("""
            SELECT p.expires_at, p.payload, i.first_charge_id, i.renewal_state, i.stars
            FROM payments p JOIN invoices i ON i.payload = p.payload
            WHERE p.chat_id = ? AND p.refunded = 0 AND p.expires_at > ?
            ORDER BY p.expires_at DESC LIMIT 1
        """, (chat_id, time.time() if now is None else now)).fetchone()
        return dict(row) if row else None

    def set_renewal_state(self, chat_id: int, payload: str, state: str) -> None:
        if state not in ("active", "canceled", "failed"):
            raise ValueError("Неизвестный статус подписки.")
        with self.connection:
            self.connection.execute("UPDATE invoices SET renewal_state = ? WHERE chat_id = ? AND payload = ?",
                                    (state, chat_id, payload))

    def refund_payment(self, chat_id: int, charge_id: str) -> None:
        with self.connection:
            self.connection.execute("UPDATE payments SET refunded = 1 WHERE chat_id = ? AND charge_id = ?",
                                    (chat_id, charge_id))

    def cleanup(self, max_age_days: int) -> None:
        cutoff = time.time() - (max_age_days + 2) * 86400
        with self.connection:
            self.connection.execute("""
                DELETE FROM jobs WHERE discovered_at < ? AND COALESCE(published_at, discovered_at) < ?
            """, (cutoff, cutoff))

    def get_offset(self) -> Optional[int]:
        row = self.connection.execute("SELECT value FROM metadata WHERE key = 'offset'").fetchone()
        return int(row[0]) if row else None

    def set_offset(self, value: int) -> None:
        with self.connection:
            self.connection.execute("""
                INSERT INTO metadata VALUES ('offset', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """, (str(value),))
