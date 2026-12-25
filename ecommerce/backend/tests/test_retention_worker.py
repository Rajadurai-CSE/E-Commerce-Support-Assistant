"""Exercise the periodic worker without waiting or contacting either database."""

from unittest.mock import Mock

import anyio
import pytest

from ecommerce_api.ai import retention
from ecommerce_api.config import Settings


def test_cleanup_worker_retries_after_an_unavailable_service(monkeypatch):
    settings = Settings(general_chat_cleanup_interval_seconds=17)
    sweep = Mock(side_effect=[RuntimeError("Support offline"), None])
    intervals = []

    class StopWorker(Exception):
        pass

    async def sleep(seconds):
        intervals.append(seconds)
        if len(intervals) == 3:
            raise StopWorker

    monkeypatch.setattr(retention, "sweep", sweep)
    monkeypatch.setattr(retention.anyio, "sleep", sleep)
    with pytest.raises(StopWorker):
        anyio.run(retention.run_cleanup, object(), settings, object())
    assert intervals == [17, 17, 17]
    assert sweep.call_count == 2
