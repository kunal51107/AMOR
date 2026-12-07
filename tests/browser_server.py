"""An isolated browser-test backend. All upstream provider endpoints use fixtures."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
import uvicorn

from app.main import create_app
from test_api import search_fixture
from test_byok import remote, settings


async def dispatch(request):
    await asyncio.sleep(0.04)
    return remote(request) if request.method == "POST" else search_fixture(request)


if __name__ == "__main__":
    app = create_app(settings(enable_academic=True, retrieval_pages=1), transport=httpx.MockTransport(dispatch))
    uvicorn.run(app, host="127.0.0.1", port=8000, access_log=False)
