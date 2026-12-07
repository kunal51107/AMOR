from collections.abc import Callable

from ..budget import Budget, BudgetExhausted
from ..network import Network, ServiceError
from ..providers.base import KeyResolver
from ..retrieval import Search, SearchResult, decode_page
from ..schemas import Evidence, Source


class Tavily:
    source: Source = "tavily"

    def __init__(self, network: Network, key: KeyResolver):
        self.network, self.key = network, key

    async def search(self, search: Search, allocation: int, budget: Budget, discovered: Callable[[list[Evidence]], None]):
        request = {
            "query": search.query, "max_results": min(10, allocation), "search_depth": "basic",
            "include_published_date": True, "include_answer": False, "auto_parameters": False,
        }
        if search.fresh:
            request["time_range"] = "year"
        headers = {}

        def before():
            headers["Authorization"] = f"Bearer {self.key()}"
            budget.start_retrieval()

        try:
            response = await self.network.request(
                self.source, budget, "POST", "https://api.tavily.com/search",
                headers=headers, json=request, before=before,
            )
            evidence = decode_page(response, search, None, request["max_results"]).evidence
        except ServiceError as error:
            return SearchResult(search, error=error.code)
        except BudgetExhausted:
            return SearchResult(search, error="execution_budget")
        if evidence:
            discovered(evidence)
        return SearchResult(search, evidence=evidence)
