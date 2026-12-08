"""Rate limiting (RATE_LIMIT_REDIS=1) and Prometheus metrics (METRICS_ENABLED=1).
The Redis Lua script runs against a real Redis when TEST_REDIS_URL is set (CI has one)."""
import asyncio
import json
import os
import re
import sys
import uuid
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("aiosqlite")
httpx = pytest.importorskip("httpx")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))


def fresh_app(tmp_path, **env):
    os.environ.update(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path}/{uuid.uuid4().hex}.db",
                      STORAGE_DIR=str(tmp_path / "storage"), JWT_SECRET="test-secret-" + "x" * 40,
                      CORS_ORIGINS="http://localhost:3000")
    for k in ("REDIS_URL", "RATE_LIMIT_REDIS", "METRICS_ENABLED"):
        os.environ.pop(k, None)
    os.environ.update(env)
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    from app.db import Base, engine
    from app.main import app

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    return app


@pytest.fixture(autouse=True)
def _clean_env():
    yield
    for k in ("RATE_LIMIT_REDIS", "METRICS_ENABLED", "RATE_LIMIT_IP_BURST", "RATE_LIMIT_IP_PER_MINUTE",
              "RATE_LIMIT_USER_BURST", "RATE_LIMIT_USER_PER_MINUTE", "AUTH_RATE_PER_MINUTE"):
        os.environ.pop(k, None)


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


# ── token bucket ────────────────────────────────────────────────────────────
def test_memory_bucket_bursts_refuses_then_refills():
    from app.services.ratelimit import Limit, MemoryBuckets

    now = [100.0]
    b = MemoryBuckets(clock=lambda: now[0])
    lim = Limit(per_minute=60, burst=3)               # 1 token a second
    results = [asyncio.run(b.take("k", lim)) for _ in range(4)]
    assert [ok for ok, _ in results] == [True, True, True, False]
    assert results[-1][1] == pytest.approx(1.0)
    now[0] += 1.0
    assert asyncio.run(b.take("k", lim))[0] is True
    assert asyncio.run(b.take("other", lim))[0] is True   # buckets are separate


@pytest.mark.skipif(not os.getenv("TEST_REDIS_URL"), reason="set TEST_REDIS_URL to test the Lua script")
def test_redis_bucket_is_atomic_and_shared():
    from app.services.ratelimit import Limit, RedisBuckets

    async def go():
        a, b = RedisBuckets(os.environ["TEST_REDIS_URL"], prefix=f"t{uuid.uuid4().hex}:"), None
        b = RedisBuckets(os.environ["TEST_REDIS_URL"], prefix=a.prefix)     # a second "replica"
        lim = Limit(per_minute=6, burst=5)
        got = await asyncio.gather(*[(a if i % 2 else b).take("ip:1", lim) for i in range(8)])
        assert sum(ok for ok, _ in got) == 5
        assert all(wait > 0 for ok, wait in got if not ok)
        await a.redis.aclose()
        await b.redis.aclose()

    asyncio.run(go())


def test_429_with_retry_after_and_cors_per_ip(tmp_path):
    app = fresh_app(tmp_path, RATE_LIMIT_REDIS="1", RATE_LIMIT_IP_BURST="3", RATE_LIMIT_IP_PER_MINUTE="6")

    async def go():
        async with client(app) as c:
            codes = [(await c.get("/auth/config")).status_code for _ in range(3)]
            r = await c.get("/auth/config", headers={"Origin": "http://localhost:3000"})
            assert codes == [200, 200, 200] and r.status_code == 429
            assert int(r.headers["retry-after"]) >= 1
            assert r.headers["access-control-allow-origin"] == "http://localhost:3000"
            assert "Retry-After" in r.headers["access-control-expose-headers"]
            assert "Too many requests" in r.json()["detail"]
            assert (await c.get("/health")).status_code == 200          # never limited

    asyncio.run(go())


def test_per_user_bucket_is_separate_from_the_ip(tmp_path):
    app = fresh_app(tmp_path, RATE_LIMIT_REDIS="1", RATE_LIMIT_USER_BURST="2", RATE_LIMIT_USER_PER_MINUTE="6",
                    AUTH_RATE_PER_MINUTE="100")

    async def go():
        async with client(app) as c:
            tokens = []
            for email in ("a@example.com", "b@example.com"):
                r = await c.post("/auth/register", json={"email": email, "password": "password123", "consent": True})
                tokens.append({"Authorization": f"Bearer {r.json()['access_token']}"})
            a = [(await c.get("/me", headers=tokens[0])).status_code for _ in range(3)]
            assert a == [200, 200, 429]
            assert (await c.get("/me", headers=tokens[1])).status_code == 200   # another user, same IP

    asyncio.run(go())


def test_switched_off_by_default(tmp_path):
    app = fresh_app(tmp_path)

    async def go():
        async with client(app) as c:
            codes = {(await c.get("/auth/config")).status_code for _ in range(150)}
            assert codes == {200}
            assert (await c.get("/metrics")).status_code == 404

    asyncio.run(go())


# ── metrics ─────────────────────────────────────────────────────────────────
def test_metrics_by_route_template_and_gauges(tmp_path):
    app = fresh_app(tmp_path, METRICS_ENABLED="1")

    async def go():
        async with client(app) as c:
            r = await c.post("/auth/register", json={"email": "m@example.com", "password": "password123", "consent": True})
            h = {"Authorization": f"Bearer {r.json()['access_token']}"}
            await c.get(f"/sessions/{uuid.uuid4()}", headers=h)        # 404, as a template, not the id
            from app.services import tracing
            from core.llm import CallRecord

            await tracing.record_call(CallRecord(role="judge", model="groq/x", provider="groq", prompt_tokens=1,
                                                 completion_tokens=1, latency_ms=1500, ok=True))
            text = (await c.get("/metrics")).text
            assert 'http_requests_total{method="POST",route="/auth/register",status="201"} 1.0' in text
            assert 'route="/sessions/{session_id}",status="404"' in text
            assert "http_request_duration_seconds_bucket" in text
            assert re.search(r'llm_requests_total\{ok="true",provider="groq",role="judge"\} 1\.0', text)
            assert "interview_active_sessions 0.0" in text and "scoring_queue_depth 0.0" in text
            assert "/metrics" not in re.findall(r'route="([^"]+)"', text)

    asyncio.run(go())


def test_grafana_dashboard_only_uses_metrics_the_api_exports():
    from app.services import metrics

    exported = {m.name for m in metrics.REGISTRY.collect()}
    exported |= {n + s for n in exported for s in ("_total", "_bucket", "_sum", "_count")}
    dash = json.loads((ROOT / "observability" / "grafana" / "dashboards" / "interview.json").read_text(encoding="utf-8"))
    exprs = [t["expr"] for p in dash["panels"] for t in p.get("targets", [])]
    assert len(exprs) >= 6
    for e in exprs:
        names = set(re.findall(r"\b([a-z_]+(?:_total|_bucket|_seconds|_sessions|_depth|_length))\b", e))
        assert names and names <= exported, (e, names - exported)


def test_load_summary_table(tmp_path):
    sys.path.insert(0, str(ROOT / "load"))
    import summarise

    def summary(vus, rps, p50, p95, failed):
        trend = {"med": p50, "p(95)": p95, "count": 10}
        return {"metrics": {"http_req_duration": trend, "http_reqs": {"rate": rps, "count": 100},
                            "http_req_failed": {"value": failed}, "vus_max": {"max": vus},
                            "http_req_duration{step:answer}": trend, "interviews_completed": {"count": 3}}}

    paths = []
    for vus in (50, 10):
        p = tmp_path / f"s{vus}.json"
        p.write_text(json.dumps(summary(vus, vus * 2.0, 100.0 * vus, 300.0 * vus, 0.01)))
        paths.append(str(p))
    levels = sorted((summarise.level(p) for p in paths), key=lambda lv: lv["vus"])
    text = summarise.report(levels, summarise.server_routes(
        'http_request_duration_seconds_sum{method="POST",route="/auth/register"} 2.0\n'
        'http_request_duration_seconds_count{method="POST",route="/auth/register"} 4.0\n'))
    assert "| 10 | 20.0 | 1000 | 3000 | 1.00% | 100 | 3 |" in text
    assert text.index("| 10 |") < text.index("| 50 |")
    assert "`POST /auth/register` | 500 | 4 |" in text
