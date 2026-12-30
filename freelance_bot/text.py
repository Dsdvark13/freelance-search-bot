"""Нормализация и поиск слов, общие для каталога навыков и подбора заказов."""
import re
import unicodedata
from typing import Tuple


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().replace("ё", "е").split())


def contains(text: str, phrase: str) -> bool:
    pieces = []
    for word in normalize(phrase).split():
        escaped = re.escape(word)
        # Русские основы находят «дизайнера», но «бот» не находит «работу».
        if re.fullmatch(r"[а-я]{3,}", word):
            stem = word
            if len(word) >= 4:
                for ending in ("иями", "ями", "ами", "ыми", "ими", "ого", "ему", "ах", "ях", "ов", "ев",
                               "ам", "ям", "ый", "ий", "ой", "ая", "яя", "ое", "ее", "ую", "юю", "ых", "их",
                               "ы", "и", "а", "я", "у", "ю", "е", "о"):
                    if word.endswith(ending) and len(word) - len(ending) >= 3:
                        stem = word[:-len(ending)]
                        break
            escaped = re.escape(stem) + "[а-я]*"
        pieces.append(escaped)
    if not pieces:
        return False
    expression = r"(?<![\w+#])" + r"[\s\-–—]+".join(pieces) + r"(?![\w+#])"
    return re.search(expression, normalize(text)) is not None


def parse_terms(value: str) -> Tuple[str, ...]:
    if value.strip() == "-":
        return ()
    terms = tuple(dict.fromkeys(normalize(term.strip()) for term in value.split(",") if term.strip()))
    if not terms:
        raise ValueError("Напиши слова через запятую, например: python, бот, автоматизация.")
    if len(terms) > 20 or any(len(term) > 60 for term in terms):
        raise ValueError("Можно указать до 20 слов или фраз, каждое длиной до 60 символов.")
    return terms
