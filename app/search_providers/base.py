from collections.abc import Callable
from typing import Protocol

from ..budget import Budget
from ..retrieval import Search, SearchResult
from ..schemas import Evidence, Source


class SearchProvider(Protocol):
    source: Source

    async def search(
        self, search: Search, allocation: int, budget: Budget, discovered: Callable[[list[Evidence]], None],
    ) -> SearchResult: ...
