from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class Job:
    id: str
    source_key: str
    source_name: str
    title: str
    description: str
    url: str
    categories: Tuple[str, ...] = ()
    published_at: Optional[float] = None
    budget_amount: Optional[int] = None
    budget_currency: Optional[str] = None
    budget_label: Optional[str] = None
    expires_at: Optional[float] = None


@dataclass(frozen=True)
class Profile:
    chat_id: int
    keywords: Tuple[str, ...] = ()
    excluded: Tuple[str, ...] = ()
    min_budget: int = 0
    enabled: bool = True
    notify_since: float = 0
    pending_field: Optional[str] = None
    directions: Tuple[str, ...] = ()
    skill_ids: Tuple[str, ...] = ()
    about: str = ""
    extra_keywords: Tuple[str, ...] = ()
