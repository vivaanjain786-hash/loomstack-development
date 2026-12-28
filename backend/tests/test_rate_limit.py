import sys
from unittest.mock import MagicMock

from app.security.rate_limit import check_rate_limit, reset_memory_rate_limits


def test_memory_rate_limit_blocks_after_threshold_and_expires():
    reset_memory_rate_limits()
    assert check_rate_limit("k1", limit=2, window_seconds=60, now=100.0) is True
    assert check_rate_limit("k1", limit=2, window_seconds=60, now=110.0) is True
    assert check_rate_limit("k1", limit=2, window_seconds=60, now=120.0) is False
    # After the window elapses, requests are allowed again.
    assert check_rate_limit("k1", limit=2, window_seconds=60, now=171.0) is True


def test_redis_rate_limit_uses_shared_pipeline(monkeypatch):
    fake_pipe = MagicMock()
    fake_pipe.execute.side_effect = [(1, -1), (21, 500)]
    fake_client = MagicMock()
    fake_client.pipeline.return_value = fake_pipe
    fake_redis = MagicMock()
    fake_redis.from_url.return_value = fake_client
    monkeypatch.setitem(sys.modules, "redis", fake_redis)

    assert (
        check_rate_limit(
            "enquiry:solo:1.2.3.4",
            limit=20,
            window_seconds=600,
            redis_url="redis://localhost:6379/0",
        )
        is True
    )
    fake_client.expire.assert_called_once_with("loomstack:rl:enquiry:solo:1.2.3.4", 600)
    assert (
        check_rate_limit(
            "enquiry:solo:1.2.3.4",
            limit=20,
            window_seconds=600,
            redis_url="redis://localhost:6379/0",
        )
        is False
    )


def test_redis_failure_falls_back_to_memory(monkeypatch):
    reset_memory_rate_limits()
    fake_redis = MagicMock()
    fake_redis.from_url.side_effect = RuntimeError("redis down")
    monkeypatch.setitem(sys.modules, "redis", fake_redis)

    assert (
        check_rate_limit(
            "fallback-key",
            limit=1,
            window_seconds=60,
            redis_url="redis://localhost:6379/0",
            now=10.0,
        )
        is True
    )
    assert (
        check_rate_limit(
            "fallback-key",
            limit=1,
            window_seconds=60,
            redis_url="redis://localhost:6379/0",
            now=11.0,
        )
        is False
    )
