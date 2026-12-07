import asyncio
import hashlib
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

from .budget import Budget, BudgetExhausted
from .config import Settings, secret
from .network import Network, ServiceError
from .schemas import ACADEMIC, Evidence, Provenance, Source

ATOM = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
INTERVAL = {"arxiv": 3.1, "openalex": 0.25, "crossref": 1.05, "semantic_scholar": 1.05, "tavily": 0.25}


class TextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str):
        self.parts.append(data)


def plain(value: str | None) -> str:
    parser = TextParser()
    parser.feed(value or "")
    return " ".join(" ".join(parser.parts).split())[:6000]


def valid_url(value: str | None) -> bool:
    if not isinstance(value, str) or re.search(r"[\s<>\\\x00-\x1f]", value):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme in {"http", "https"} and bool(parsed.hostname) and not parsed.username and not parsed.password
    except ValueError:
        return False


def publication(value: str | None) -> str | None:
    if not value:
        return None
    match = re.match(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", value)
    if not match:
        return None
    year, month, day = match.groups()
    try:
        date(int(year), int(month or 1), int(day or 1))
    except ValueError:
        return None
    return "-".join(part for part in (year, month, day) if part)


def normalize_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", doi.strip(), flags=re.I).casefold()
    return value if re.fullmatch(r"10\.\d{4,9}/\S+", value) else None


def paper_type(value: str | None) -> str:
    value = (value or "").casefold()
    if value in {"preprint", "posted-content"}:
        return "preprint"
    if value in {"review", "book", "editorial", "news"}:
        return "secondary"
    if value in {"article", "journal-article", "proceedings-article", "conference-paper", "report",
                 "dataset", "journalarticle", "conference", "clinicaltrial"}:
        return "primary"
    return "unknown"


def record(
    source: Source, query: str, *, title: str, url: str, text: str = "", authors: list[str] | None = None,
    published: str | None = None, doi: str | None = None, arxiv_id: str | None = None,
    source_type: str = "unknown", content_type: str = "abstract",
) -> Evidence | None:
    clean_title = plain(title)[:500]
    if not clean_title or (source != "local" and not valid_url(url)):
        return None
    clean_text = " ".join(text.split())[:6000] if source == "local" else plain(text)
    digest = hashlib.sha256(clean_text.casefold().encode()).hexdigest()
    identity = hashlib.sha256(f"{source}\0{url}".encode()).hexdigest()[:24]
    pub = publication(published)
    normalized_doi = normalize_doi(doi)
    return Evidence(
        id=f"E-{identity}", title=clean_title, source=source, url=url,
        authors=[name for name in (authors or []) if isinstance(name, str) and name][:50],
        publication_date=pub, doi=normalized_doi, arxiv_id=arxiv_id,
        text=clean_text, content_type=content_type if clean_text else "metadata", source_type=source_type,
        provenance=[Provenance(
            source=source, url=url, query=query, publication_date=pub, doi=normalized_doi,
            arxiv_id=arxiv_id, content_hash=digest,
        )],
    )


@dataclass(frozen=True)
class Page:
    evidence: list[Evidence]
    cursor: str | None


@dataclass(frozen=True)
class Search:
    source: Source
    query: str
    fresh: bool = False


@dataclass
class SearchResult:
    search: Search
    evidence: list[Evidence] = field(default_factory=list)
    error: str | None = None


def search_request(search: Search, cursor: str | None, limit: int, settings: Settings) -> tuple[str, str, dict]:
    source, query, fresh = search.source, search.query, search.fresh
    year = date.today().year - 3
    if source == "arxiv":
        from .fusion import terms

        keywords = terms(query)
        words = list(dict.fromkeys(word for word in re.findall(r"\w+", query.casefold()) if word in keywords))[:8]
        if not words:
            words = re.findall(r"\w+", query)[:4]
        expression = " AND ".join(f'all:"{word}"' for word in words)
        return "GET", "https://export.arxiv.org/api/query", {"params": {
            "search_query": expression, "start": int(cursor or 0), "max_results": limit, "sortBy": "relevance",
        }}
    if source == "openalex":
        params = {"search": query, "per_page": limit}
        if fresh:
            params["filter"] = f"from_publication_date:{year}-01-01"
        if key := secret(settings.openalex_api_key):
            params["api_key"] = key
            params["cursor"] = cursor or "*"
        return "GET", "https://api.openalex.org/works", {"params": params}
    if source == "crossref":
        params = {"query.bibliographic": query, "rows": limit, "cursor": cursor or "*"}
        if fresh:
            params["filter"] = f"from-pub-date:{year}-01-01"
        if settings.crossref_mailto:
            params["mailto"] = settings.crossref_mailto
        return "GET", "https://api.crossref.org/works", {"params": params}
    if source == "semantic_scholar":
        params = {
            "query": query, "offset": int(cursor or 0), "limit": limit,
            "fields": "title,url,abstract,authors,publicationDate,year,externalIds,publicationTypes",
        }
        if fresh:
            params["year"] = f"{year}-"
        key = secret(settings.semantic_scholar_api_key)
        return "GET", "https://api.semanticscholar.org/graph/v1/paper/search", {
            "params": params, "headers": {"x-api-key": key} if key else {},
        }
    if source == "tavily":
        payload = {
            "query": query, "max_results": limit, "search_depth": "basic",
            "include_published_date": True, "include_answer": False, "auto_parameters": False,
        }
        if fresh:
            payload["time_range"] = "year"
        return "POST", "https://api.tavily.com/search", {
            "json": payload, "headers": {"Authorization": f"Bearer {secret(settings.tavily_api_key)}"},
        }
    raise ValueError("No HTTP endpoint for this source")


def normalize_arxiv(entry: ElementTree.Element, query: str) -> Evidence | None:
    url = entry.findtext("a:id", default="", namespaces=ATOM)
    match = re.search(r"/abs/(.+?)(?:v\d+)?$", url)
    return record(
        "arxiv", query, title=entry.findtext("a:title", default="", namespaces=ATOM), url=url,
        text=entry.findtext("a:summary", default="", namespaces=ATOM),
        published=entry.findtext("a:published", namespaces=ATOM),
        authors=[item.text or "" for item in entry.findall("a:author/a:name", ATOM)],
        doi=entry.findtext("arxiv:doi", namespaces=ATOM), arxiv_id=match.group(1) if match else None,
        source_type="preprint",
    )


def normalize_openalex(item: dict, query: str) -> Evidence | None:
    inverted = item.get("abstract_inverted_index") or {}
    positions = sorted((position, word) for word, offsets in inverted.items() for position in offsets)
    location = item.get("primary_location") or {}
    url = next((value for value in (location.get("landing_page_url"), item.get("doi"), item.get("id"))
                if valid_url(value)), "")
    return record(
        "openalex", query, title=item.get("display_name") or item.get("title"), url=url,
        text=" ".join(word for _, word in positions), doi=item.get("doi"), published=item.get("publication_date"),
        authors=[(entry.get("author") or {}).get("display_name") for entry in item.get("authorships") or []],
        source_type=paper_type(item.get("type")),
    )


def normalize_crossref(item: dict, query: str) -> Evidence | None:
    doi = item.get("DOI")
    published = item.get("published") or item.get("published-online") or item.get("published-print") or {}
    parts = (published.get("date-parts") or [[]])[0]
    return record(
        "crossref", query, title=(item.get("title") or [""])[0],
        url=item.get("URL") or (f"https://doi.org/{doi}" if doi else ""), doi=doi,
        text=item.get("abstract") or "", published="-".join(f"{int(part):02d}" for part in parts),
        authors=[" ".join(filter(None, (entry.get("given"), entry.get("family")))) or entry.get("name")
                 for entry in item.get("author") or []],
        source_type=paper_type(item.get("type")),
    )


def normalize_semantic_scholar(item: dict, query: str) -> Evidence | None:
    ids = item.get("externalIds") or {}
    return record(
        "semantic_scholar", query, title=item.get("title"), url=item.get("url"), text=item.get("abstract") or "",
        doi=ids.get("DOI"), arxiv_id=ids.get("ArXiv"),
        published=item.get("publicationDate") or (str(item["year"]) if item.get("year") else None),
        authors=[entry.get("name") for entry in item.get("authors") or []],
        source_type=paper_type((item.get("publicationTypes") or [None])[0]),
    )


def normalize_tavily(item: dict, query: str) -> Evidence | None:
    url = item.get("url")
    if not valid_url(url):
        return None
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    kind = "unknown"
    if host in {"arxiv.org", "www.arxiv.org"}:
        kind = "preprint"
    elif host.endswith((".gov", ".gov.in")) or host in {"who.int", "www.who.int", "www.iea.org"}:
        kind = "primary"
    elif host in {"en.wikipedia.org", "scholar.google.com"}:
        kind = "aggregator"
    elif host in {"www.reuters.com", "apnews.com", "www.bbc.com"}:
        kind = "secondary"
    arxiv_id = parsed.path.removeprefix("/abs/") if kind == "preprint" and parsed.path.startswith("/abs/") else None
    doi = parsed.path.lstrip("/") if host in {"doi.org", "dx.doi.org"} else None
    return record(
        "tavily", query, title=item.get("title"), url=url, text=item.get("content") or "",
        published=item.get("published_date"), source_type=kind, content_type="excerpt", doi=doi, arxiv_id=arxiv_id,
    )


def decode_page(response: httpx.Response, search: Search, cursor: str | None, limit: int) -> Page:
    source = search.source
    try:
        if source == "arxiv":
            root = ElementTree.fromstring(response.content)
            if root.tag != f'{{{ATOM["a"]}}}feed':
                raise ValueError("Expected an Atom feed")
            entries = root.findall("a:entry", ATOM)
            if any("/api/errors" in item.findtext("a:id", "", ATOM) for item in entries):
                raise ServiceError(source, "invalid_search_query")
            next_cursor = str(int(cursor or 0) + len(entries))
            normalize = normalize_arxiv
        else:
            payload = response.json()
            if source == "openalex":
                entries, next_cursor = payload["results"], (payload.get("meta") or {}).get("next_cursor")
                normalize = normalize_openalex
            elif source == "crossref":
                message = payload["message"]
                entries, next_cursor = message["items"], message.get("next-cursor")
                normalize = normalize_crossref
            elif source == "semantic_scholar":
                entries, next_cursor = payload.get("data", []), payload.get("next")
                normalize = normalize_semantic_scholar
            else:
                entries, next_cursor = payload["results"], None
                normalize = normalize_tavily
            if not isinstance(entries, list):
                raise TypeError("Expected a result list")
    except (ValueError, KeyError, TypeError, AttributeError, ElementTree.ParseError):
        raise ServiceError(source, "malformed_response") from None

    records = []
    malformed = 0
    for item in entries[:limit]:
        try:
            evidence = normalize(item, search.query)
            if evidence is not None:
                records.append(evidence)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            malformed += 1
    if entries and malformed == min(len(entries), limit):
        raise ServiceError(source, "malformed_records")
    return Page(records, str(next_cursor) if next_cursor is not None and len(entries) >= limit else None)


def read_local(directory: Path, search: Search, limit: int) -> list[Evidence]:
    from .fusion import terms

    words = terms(search.query)
    candidates: list[tuple[int, Evidence]] = []
    for path in sorted(directory.resolve().iterdir())[:1000]:
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in {".txt", ".md"}:
            continue
        try:
            with path.open(encoding="utf-8", errors="replace") as document:
                text = document.read(128_000)
        except OSError:
            continue
        for index in range(0, len(text), 3200):
            chunk = text[index:index + 3500]
            overlap = len(words & terms(f"{path.stem} {chunk}"))
            if overlap:
                item = record(
                    "local", search.query, title=path.name, url=f"local:{path.name}#chunk-{index // 3200 + 1}",
                    text=chunk, source_type="unknown", content_type="excerpt",
                )
                if item:
                    candidates.append((overlap, item))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [item for _, item in candidates[:limit]]


class Retrieval:
    def __init__(self, settings: Settings, network: Network):
        self.settings = settings
        self.network = network
        self.locks = {source: asyncio.Lock() for source in INTERVAL}
        self.next_request: dict[Source, float] = {}
        self.cache: OrderedDict[tuple, tuple[float, Page]] = OrderedDict()

    @property
    def sources(self) -> list[Source]:
        sources = list(ACADEMIC) if self.settings.enable_academic else []
        if self.settings.enable_tavily and secret(self.settings.tavily_api_key):
            sources.append("tavily")
        if self.settings.local_corpus_dir and self.settings.local_corpus_dir.is_dir():
            sources.append("local")
        return sources

    async def _page(self, search: Search, cursor: str | None, limit: int, budget: Budget, cache_scope: str | None) -> Page:
        source = search.source
        key = (cache_scope, search, cursor, limit)
        async with asyncio.timeout(budget.time_left()):
            async with self.locks[source]:
                cached = self.cache.get(key)
                now = time.monotonic()
                if cached and cached[0] > now:
                    budget.usage.cache_hits += 1
                    self.cache.move_to_end(key)
                    return cached[1]
                delay = max(0, self.next_request.get(source, 0) - now)
                if delay:
                    await asyncio.sleep(delay)
                method, url, kwargs = search_request(search, cursor, limit, self.settings)
                interval = INTERVAL[source]

                def before() -> None:
                    budget.start_retrieval()
                    self.next_request[source] = time.monotonic() + interval

                response = await self.network.request(
                    source, budget, method, url, before=before, minimum_retry_delay=interval,
                    on_throttle=lambda delay: self._cooldown(source, delay), **kwargs,
                )
                page = decode_page(response, search, cursor, limit)
                if self.settings.retrieval_cache_seconds:
                    expires = time.monotonic() + self.settings.retrieval_cache_seconds
                    self.cache[key] = (expires, page)
                    self.cache.move_to_end(key)
                    if len(self.cache) > 256:
                        self.cache.popitem(last=False)
                return page

    def _cooldown(self, source: Source, delay: float) -> None:
        self.next_request[source] = max(self.next_request.get(source, 0), time.monotonic() + delay)

    async def search(
        self, search: Search, allocation: int, budget: Budget, discovered: Callable[[list[Evidence]], None],
        *, cache_scope: str | None = None,
    ) -> SearchResult:
        result = SearchResult(search)
        try:
            if search.source == "local":
                directory = self.settings.local_corpus_dir
                if directory is None:
                    raise ServiceError("local", "unconfigured")
                budget.start_retrieval()
                async with asyncio.timeout(budget.time_left()):
                    result.evidence = await asyncio.to_thread(read_local, directory, search, allocation)
                if result.evidence:
                    discovered(result.evidence)
                return result
            cursor = None
            for _ in range(self.settings.retrieval_pages):
                limit = min(allocation - len(result.evidence), self.settings.retrieval_page_size)
                if limit <= 0:
                    break
                page = await self._page(search, cursor, limit, budget, cache_scope)
                result.evidence.extend(page.evidence)
                if page.evidence:
                    discovered(page.evidence)
                anonymous_openalex = search.source == "openalex" and not secret(self.settings.openalex_api_key)
                if page.cursor is None or page.cursor == cursor or search.source == "tavily" or anonymous_openalex:
                    break
                cursor = page.cursor
        except ServiceError as error:
            result.error = error.code
        except (TimeoutError, BudgetExhausted):
            result.error = "execution_budget"
        except OSError:
            result.error = "unavailable"
        return result

    def clear_account_cache(self, user_id: str) -> None:
        for key in [key for key in self.cache if key[0] == user_id]:
            del self.cache[key]
