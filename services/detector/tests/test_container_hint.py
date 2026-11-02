"""Inside a container, localhost is the container: say so when a connection to it fails."""
import asyncio
import logging

from detector import config
from detector.config import HubConfig, container_hint
from detector.hub_client import HubClient
from tools.demo import free_port


def test_localhost_in_a_container_gets_a_hint():
    assert "host.docker.internal" in container_hint("ws://127.0.0.1:8765", in_docker=True)
    assert "service name" in container_hint("http://localhost:5000", in_docker=True)
    assert container_hint("ws://[::1]:8765", in_docker=True)


def test_no_hint_when_the_address_is_fine_or_not_in_a_container():
    assert container_hint("ws://hub:8765", in_docker=True) is None
    assert container_hint("ws://host.docker.internal:8765", in_docker=True) is None
    assert container_hint("ws://192.168.1.10:8765", in_docker=True) is None
    assert container_hint("ws://127.0.0.1:8765", in_docker=False) is None


def test_a_refused_hub_in_a_container_logs_the_hint_once(monkeypatch, caplog):
    monkeypatch.setattr(config, "in_container", lambda: True)

    async def scenario():
        cfg = HubConfig(url=f"ws://127.0.0.1:{free_port()}", reconnect_min_s=0.05, reconnect_max_s=0.1)
        task = asyncio.create_task(HubClient(cfg, lambda scenes, cams: None, lambda head, jpeg: None).run())
        await asyncio.sleep(0.8)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    with caplog.at_level(logging.INFO, logger="detector.hub"):
        asyncio.run(scenario())
    messages = [r.getMessage() for r in caplog.records]
    assert sum("ConnectionRefusedError" in m for m in messages) >= 3      # it kept retrying...
    assert sum("host.docker.internal" in m for m in messages) == 1        # ...and explained once
