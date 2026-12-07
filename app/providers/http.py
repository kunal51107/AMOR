import httpx
import httpx2


def sdk_http(timeout: float, transport: httpx.AsyncBaseTransport | None) -> httpx2.AsyncClient:
    if transport is None:
        return httpx2.AsyncClient(timeout=timeout)

    async def dispatch(request: httpx2.Request) -> httpx2.Response:
        compatible = httpx.Request(request.method, str(request.url), headers=list(request.headers.multi_items()),
                                   content=await request.aread())
        response = await transport.handle_async_request(compatible)
        try:
            return httpx2.Response(response.status_code, headers=response.headers.multi_items(),
                                   content=await response.aread())
        finally:
            await response.aclose()

    return httpx2.AsyncClient(transport=httpx2.MockTransport(dispatch), timeout=timeout)
