import re
import unicodedata
from datetime import date
from difflib import SequenceMatcher
from functools import lru_cache
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from .budget import estimate_tokens
from .schemas import Evidence

STOP_WORDS = frozenset(
    "a an and are as at be been by can could did do does for from has have how in into is it its "
    "of on or our report research studies study than that the their them these this to was were "
    "what when where which who why will with would latest recent compare explain about".split()
)
SOURCE_PRIOR = {"primary": 0.9, "preprint": 0.65, "secondary": 0.55, "unknown": 0.4, "aggregator": 0.25}
MEASUREMENT = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(%|wh\s*/\s*kg|mah\s*/\s*g|mg\s*/\s*l|cycles?|kg|gpa|mpa|°c)(?!\w)", re.I
)


@lru_cache(maxsize=1024)
def text_key(value: str) -> str:
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", value).casefold()))


def terms(value: str) -> set[str]:
    return {word for word in text_key(value).split() if len(word) > 1 and word not in STOP_WORDS}


@lru_cache(maxsize=1024)
def canonical_url(value: str) -> str:
    if value.startswith("local:"):
        return value
    parsed = urlsplit(value)
    host = (parsed.hostname or "").casefold().removeprefix("www.").removeprefix("dx.")
    path = unquote(parsed.path).rstrip("/")
    if host == "doi.org":
        path = path.casefold()
    elif host == "arxiv.org":
        path = re.sub(r"v\d+$", "", path).replace("/pdf/", "/abs/").removesuffix(".pdf")
    filters = [(name, val) for name, val in parse_qsl(parsed.query, keep_blank_values=True)
               if not name.casefold().startswith("utm_") and name.casefold() not in {"fbclid", "gclid"}]
    return f"{host}{path}?{urlencode(sorted(filters))}"


def quantities(text: str) -> dict[str, set[float]]:
    found: dict[str, set[float]] = {}
    for number, unit in MEASUREMENT.findall(text):
        key = unit.casefold().replace(" ", "").removesuffix("s")
        found.setdefault(key, set()).add(float(number))
    return found


def conflicts(left: Evidence, right: Evidence) -> bool:
    words, other = terms(left.title), terms(right.title)
    if len(words & other) < 2 or len(words & other) / len(words | other) < 0.5:
        return False
    lhs, rhs = quantities(left.text), quantities(right.text)
    return any(lhs[unit].isdisjoint(rhs[unit]) for unit in lhs.keys() & rhs.keys())


def duplicates(left: Evidence, right: Evidence) -> bool:
    right_urls = {canonical_url(item.url) for item in right.provenance}
    if left.id == right.id or any(canonical_url(item.url) in right_urls for item in left.provenance):
        return True
    if left.doi and right.doi:
        return left.doi == right.doi
    if left.arxiv_id and right.arxiv_id:
        return re.sub(r"v\d+$", "", left.arxiv_id).casefold() == re.sub(r"v\d+$", "", right.arxiv_id).casefold()
    if left.source == right.source == "local":
        return False
    lhs, rhs = text_key(left.title), text_key(right.title)
    if left.text and right.text and (len(left.text) >= 60 or lhs == rhs):
        if text_key(left.text) == text_key(right.text):
            return True
    if min(len(lhs), len(rhs)) < 25 or conflicts(left, right):
        return False
    if lhs == rhs:
        return True
    words, other = terms(lhs), terms(rhs)
    return bool(words & other) and len(words & other) / len(words | other) >= 0.7 and (
        SequenceMatcher(None, lhs, rhs, autojunk=False).ratio() >= 0.91
    )


def merge(left: Evidence, right: Evidence, preserve_text: bool) -> Evidence:
    preferred = left
    if (not preserve_text or not left.text) and len(right.text) > len(left.text):
        preferred = right
    provenance = {
        (item.source, item.url, item.query, item.content_hash): item
        for item in [*left.provenance, *right.provenance]
    }
    return preferred.model_copy(update={
        "id": left.id, "provenance": list(provenance.values()),
        "doi": left.doi or right.doi, "arxiv_id": left.arxiv_id or right.arxiv_id,
        "authors": preferred.authors or left.authors or right.authors,
        "publication_date": preferred.publication_date or left.publication_date or right.publication_date,
    })


def relevance(item: Evidence, questions: list[str]) -> float:
    title_words, passage_words = terms(item.title), terms(item.text[:3500])
    question_words = [terms(question) for question in questions]
    return max((
        (0.65 * len(title_words & words) + 0.35 * len((title_words | passage_words) & words)) / len(words)
        for words in question_words if words
    ), default=0.0)


def recency(item: Evidence) -> float:
    if not item.publication_date:
        return 0.0
    year, *parts = item.publication_date.split("-")
    month, day = (parts + ["1", "1"])[:2]
    age_days = (date.today() - date(int(year), int(month), int(day))).days
    return 1 / (1 + age_days / 730) if age_days >= 0 else 0.0


def fuse(existing: list[Evidence], incoming: list[Evidence], questions: list[str], fresh: bool) -> list[Evidence]:
    ledger = list(existing)
    pinned = {item.id for item in existing}
    for candidate in incoming:
        for index, item in enumerate(ledger):
            if duplicates(item, candidate):
                ledger[index] = merge(item, candidate, item.id in pinned)
                break
        else:
            ledger.append(candidate)

    ranked = []
    for item in ledger:
        rel = relevance(item, questions)
        prior = SOURCE_PRIOR[item.source_type]
        freshness = 0.15 * recency(item) if fresh else 0
        score = (0.72 if fresh else 0.87) * rel + 0.13 * prior + freshness
        if not item.text:
            score *= 0.6
        ranked.append(item.model_copy(update={
            "relevance": round(rel, 4), "credibility_prior": prior, "ranking_score": round(score, 4),
            "conflict_ids": sorted(other.id for other in ledger if other.id != item.id and conflicts(item, other)),
        }))
    return sorted(ranked, key=lambda item: (-item.ranking_score, item.id))


def context(item: Evidence, questions: list[str], size: int = 900) -> dict:
    words = terms(" ".join(questions))
    text = item.text
    if len(text) > size:
        windows = [text[start:start + size] for start in range(0, len(text), size * 3 // 4)]
        text = max(windows, key=lambda excerpt: len(words & terms(excerpt)))
    return {
        "id": item.id, "title": item.title, "text": text, "content_type": item.content_type,
        "source_type": item.source_type, "publication_date": item.publication_date,
        "conflicts": item.conflict_ids,
    }


def select(items: list[Evidence], questions: list[str], token_cap: int, maximum: int = 14) -> list[dict]:
    remaining = [item for item in items if item.text]
    selected: list[dict] = []
    uncovered = [terms(question) for question in questions]
    while remaining and len(selected) < maximum:
        def priority(item: Evidence) -> float:
            words = terms(item.title + " " + item.text[:3500])
            coverage = sum(len(part & words) / len(part) for part in uncovered if part)
            return item.ranking_score + 0.3 * coverage

        item = max(remaining, key=priority)
        remaining.remove(item)
        passage = context(item, questions)
        cost = estimate_tokens(str(passage)) + 15
        if cost <= token_cap:
            selected.append(passage)
            token_cap -= cost
            words = terms(passage["title"] + " " + passage["text"])
            uncovered = [part - words for part in uncovered]
    return selected
