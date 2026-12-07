from ..retrieval import Retrieval, Search, SearchResult
from .base import SearchProvider


class ResearchRetrieval:
    def __init__(self, academic: Retrieval, web: SearchProvider | None, user_id: str):
        self.academic, self.web, self.user_id = academic, web, user_id

    @property
    def sources(self):
        return [*self.academic.sources, *([self.web.source] if self.web else [])]

    async def search(self, search: Search, allocation: int, budget, discovered):
        if search.source == "tavily":
            if self.web and self.web.source == search.source:
                return await self.web.search(search, allocation, budget, discovered)
            return SearchResult(search, error="unconfigured")
        return await self.academic.search(search, allocation, budget, discovered, cache_scope=self.user_id)
