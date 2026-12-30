import os

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apps.api.main import app
from packages.agents.adapter import MockLLMAdapter
from packages.core.models import Base
from packages.shared.database import get_db_session

# Test Database Engine using SQLite in-memory async
TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

test_engine = create_async_engine(TEST_DATABASE_URL, echo=False)
TestingSessionLocal = async_sessionmaker(
    bind=test_engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    class_=AsyncSession,
)


@pytest_asyncio.fixture(scope="function", autouse=True)
async def setup_test_db(monkeypatch):
    from apps.api.routes import operations

    operations.razorpay_client.mock_mode = True

    # Hermetic tests exercise the real development fallback, not a network
    # timeout. Redis integration and outage timing are separate benchmarks.
    from packages.shared import rate_limiter
    def offline_redis():
        raise OSError("Redis unavailable in hermetic tests")
    rate_limiter._fallback_buckets.clear()
    monkeypatch.setattr(rate_limiter, "get_redis_client", offline_redis)

    # Use mock adapter in tests to ensure hermetic and rate-limit proof test suite
    from apps.api.routes import agent_chat

    agent_chat.default_llm_adapter = MockLLMAdapter()

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


async def override_get_db_session():
    async with TestingSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


app.dependency_overrides[get_db_session] = override_get_db_session


@pytest_asyncio.fixture
async def async_client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest_asyncio.fixture
async def postgres_session_factory():
    """Dedicated disposable PostgreSQL database for real concurrent CAS checks."""
    url = os.environ.get("MANDATE_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Real concurrent database test needs MANDATE_TEST_POSTGRES_URL")
    if not url.startswith("postgresql+asyncpg://") or not url.split("?")[0].endswith("/mandate_ci_test"):
        pytest.fail("Use a disposable PostgreSQL database named mandate_ci_test")
    engine = create_async_engine(url, echo=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()
