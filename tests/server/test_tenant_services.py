from __future__ import annotations

from types import SimpleNamespace

from openjarvis.core.paths import tenant_context
from openjarvis.server.tenant_services import (
    TenantContextRequiredError,
    TenantScopedAgentManager,
    TenantScopedMemoryBackend,
    TenantScopedMemoryService,
    TenantScopedTraceStore,
)


class _FakeManager:
    def __init__(self, **kwargs):
        self.db_path = kwargs.get("db_path", "base.db")


class _FakeMemoryService:
    def __init__(self, path: str):
        self.path = path
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


def test_agent_manager_is_cached_per_tenant_and_keeps_base_manager(
    tmp_path, monkeypatch
):
    base_manager = _FakeManager()
    created: list[_FakeManager] = []

    def factory(**kwargs):
        manager = _FakeManager(**kwargs)
        created.append(manager)
        return manager

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "jarvis"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    proxy = TenantScopedAgentManager(base_manager, manager_factory=factory)

    assert proxy.db_path == "base.db"
    with tenant_context("account-one"):
        first_path = proxy.db_path
        assert proxy.db_path == first_path
    with tenant_context("account-two"):
        second_path = proxy.db_path

    assert first_path != second_path
    assert len(created) == 2
    assert proxy.db_path == "base.db"
    proxy.close_tenant_managers()


def test_agent_manager_requires_tenant_instead_of_falling_back(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "jarvis"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    proxy = TenantScopedAgentManager(_FakeManager(), require_tenant=True)

    assert proxy.for_request() is None
    try:
        proxy.list_agents()
    except TenantContextRequiredError as exc:
        assert "sign-in" in str(exc)
    else:
        raise AssertionError("tenant manager must not fall back to the base manager")


def test_memory_backend_uses_separate_databases_per_tenant(tmp_path, monkeypatch):
    base_backend = _FakeManager(db_path="base-memory.db")
    created: list[_FakeManager] = []

    def factory(name: str, *, db_path: str):
        backend = _FakeManager(db_path=db_path)
        created.append(backend)
        return backend

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "jarvis"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    config = SimpleNamespace(
        memory=SimpleNamespace(default_backend="sqlite", db_path="shared.db")
    )
    proxy = TenantScopedMemoryBackend(
        base_backend,
        config,
        backend_factory=factory,
    )

    assert proxy.db_path == "base-memory.db"
    with tenant_context("account-one"):
        first_path = proxy.db_path
        assert proxy.db_path == first_path
    with tenant_context("account-two"):
        second_path = proxy.db_path

    assert first_path != second_path
    assert first_path.endswith("/memory.db")
    assert len(created) == 2
    proxy.close_tenant_backends()


def test_trace_store_uses_separate_databases_per_tenant(tmp_path, monkeypatch):
    base_store = _FakeManager(db_path="base-traces.db")
    created: list[_FakeManager] = []

    def factory(*, db_path: str):
        store = _FakeManager(db_path=str(db_path))
        created.append(store)
        return store

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "jarvis"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    config = SimpleNamespace(traces=SimpleNamespace(enabled=True))
    proxy = TenantScopedTraceStore(
        base_store,
        config,
        store_factory=factory,
    )

    assert proxy.db_path == "base-traces.db"
    with tenant_context("account-one"):
        first_path = proxy.db_path
    with tenant_context("account-two"):
        second_path = proxy.db_path

    assert first_path != second_path
    assert first_path.endswith("/traces.db")
    assert len(created) == 2
    proxy.close_tenant_stores()


def test_memory_service_uses_separate_fact_stores_per_tenant(tmp_path, monkeypatch):
    base_service = _FakeMemoryService("base-facts.jsonl")
    created: list[_FakeMemoryService] = []

    def factory(config, engine, model, *, event_bus):
        assert event_bus is None
        service = _FakeMemoryService(config.memory.facts_path)
        created.append(service)
        return service

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "jarvis"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    config = SimpleNamespace(
        memory=SimpleNamespace(
            enabled=True,
            backend="local",
            facts_path="shared-facts.jsonl",
            db_path="shared-memory.db",
            max_facts=10,
            extraction_model="model",
        )
    )
    proxy = TenantScopedMemoryService(
        base_service,
        config,
        engine=object(),
        model="model",
        service_factory=factory,
    )

    assert proxy.path == "base-facts.jsonl"
    with tenant_context("account-one"):
        first_path = proxy.path
        assert proxy.path == first_path
    with tenant_context("account-two"):
        second_path = proxy.path

    assert first_path != second_path
    assert first_path.endswith("/memory_facts.jsonl")
    assert len(created) == 2
    assert all(service.started for service in created)
    proxy.close_tenant_services()
    assert all(service.stopped for service in created)


def test_app_enables_tenant_services_only_with_google_auth(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    import pytest

    from openjarvis.core.config import JarvisConfig
    from openjarvis.server.app import create_app

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "jarvis"))
    monkeypatch.setenv("JARVIS_MULTIUSER_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv(
        "GOOGLE_REDIRECT_URI",
        "https://jarvis.example/api/auth/google/callback",
    )
    config = JarvisConfig()
    config.agent_manager.enabled = True
    config.analytics.enabled = False
    config.traces.enabled = False
    app = create_app(MagicMock(), "test-model", config=config, api_key="api-key")

    assert app.state.memory_backend.for_request() is None
    assert app.state.agent_manager._manager_for_request() is None
    with tenant_context("account-one"):
        assert app.state.agent_manager.list_agents() == []
    with tenant_context("account-two"):
        assert app.state.agent_manager.list_agents() == []

    with pytest.raises(ValueError, match="shared agent scheduler"):
        create_app(
            MagicMock(),
            "test-model",
            config=config,
            api_key="api-key",
            agent_scheduler=object(),
        )
