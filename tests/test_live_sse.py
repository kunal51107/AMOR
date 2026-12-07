import asyncio
import json
import socket

import httpx
import pytest
import uvicorn

from app.config import Settings
from app.main import create_app
from app.providers import Mock


@pytest.mark.asyncio
async def test_stream_yields_before_run_completion():
    release = asyncio.Event()

    class GatedMock(Mock):
        async def generate(self, task, data, budget):
            if task.name == "analyze":
                await release.wait()
            return await super().generate(task, data, budget)

    app = create_app(Settings(_env_file=None, legacy_local=True, database_url="sqlite://", default_llm_provider="mock"))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        worker = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(5):
                while not server.started:
                    await asyncio.sleep(0.02)
            app.state.router.providers["mock"] = GatedMock()
            async with httpx.AsyncClient(base_url=address, trust_env=False, timeout=5) as client:
                assert (await client.get("/health")).json()["status"] == "ok"
                pending = await client.post("/api/v1/research", json={"query": "What is the capital of France?"})
                path = f"/api/v1/research/{pending.json()['id']}"
                assert (await client.get(f"{path}/report")).status_code == 409
                observed = []
                async with client.stream("GET", f"{path}/events") as stream:
                    stream.raise_for_status()
                    async for line in stream.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        event = json.loads(line[6:])
                        observed.append(event["event"])
                        if event["event"] == "analyst.started":
                            state = (await client.get(path)).json()["status"]
                            assert state == "running"
                            release.set()
                assert observed[0] == "run.queued"
                assert observed[-1] == "run.completed"
                assert (await client.get(f"{path}/report")).json()["status"] == "completed"
        finally:
            release.set()
            server.should_exit = True
            await asyncio.wait_for(worker, timeout=5)
