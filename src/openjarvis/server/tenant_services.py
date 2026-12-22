"""Account-scoped wrappers for server services with persistent user state."""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable
from typing import Any

from openjarvis.core.paths import get_config_dir, get_tenant_subject


class TenantContextRequiredError(RuntimeError):
    """Raised when tenant-scoped data is accessed without an authenticated tenant."""

    pass


class TenantScopedAgentManager:
    """Route each authenticated account to its own persistent agent manager."""

    def __init__(
        self,
        base_manager: Any,
        *,
        manager_factory: Callable[..., Any] | None = None,
        require_tenant: bool = False,
    ) -> None:
        self._base_manager = base_manager
        self._manager_factory = manager_factory
        self._require_tenant = require_tenant
        self._tenant_managers: dict[str, Any] = {}
        self._lock = threading.Lock()

    def _manager_for_request(self) -> Any:
        subject = get_tenant_subject()
        if not subject:
            return None if self._require_tenant else self._base_manager

        with self._lock:
            manager = self._tenant_managers.get(subject)
            if manager is None:
                factory = self._manager_factory
                if factory is None:
                    from openjarvis.agents.manager import AgentManager
                    from openjarvis.security.file_utils import secure_mkdir

                    secure_mkdir(get_config_dir())
                    factory = AgentManager
                manager = factory(
                    db_path=str(get_config_dir() / "agents.db"),
                    clear_stale_running=True,
                )
                self._tenant_managers[subject] = manager
            return manager

    def for_request(self) -> Any:
        """Resolve the account-specific manager for the active request context."""
        return self._manager_for_request()

    def __getattr__(self, name: str) -> Any:
        manager = self.for_request()
        if manager is None:
            raise TenantContextRequiredError(
                "Google sign-in is required for tenant-scoped agent operations"
            )
        return getattr(manager, name)

    def close_tenant_managers(self) -> None:
        """Close all lazily-created tenant databases during server shutdown."""
        with self._lock:
            managers = list(self._tenant_managers.values())
            self._tenant_managers.clear()
        for manager in managers:
            close = getattr(manager, "close", None)
            if callable(close):
                close()


class TenantScopedMemoryService:
    """Keep automatic memory facts and retrieval databases account-specific."""

    def __init__(
        self,
        base_service: Any,
        config: Any,
        engine: Any,
        model: str,
        *,
        service_factory: Callable[..., Any] | None = None,
        require_tenant: bool = False,
    ) -> None:
        self._base_service = base_service
        self._config = config
        self._engine = engine
        self._model = model
        self._service_factory = service_factory
        self._require_tenant = require_tenant
        self._tenant_services: dict[str, Any] = {}
        self._lock = threading.Lock()

    def _service_for_request(self) -> Any:
        subject = get_tenant_subject()
        if not subject:
            return None if self._require_tenant else self._base_service

        with self._lock:
            service = self._tenant_services.get(subject)
            if service is None:
                if self._config is None or self._engine is None:
                    return None
                tenant_config = copy.deepcopy(self._config)
                memory_config = getattr(tenant_config, "memory", None)
                if memory_config is None:
                    return None
                user_dir = get_config_dir()
                memory_config.db_path = str(user_dir / "memory.db")
                memory_config.facts_path = str(user_dir / "memory_facts.jsonl")
                factory = self._service_factory
                if factory is None:
                    from openjarvis.memory import build_memory_service

                    factory = build_memory_service
                service = factory(
                    tenant_config,
                    self._engine,
                    self._model,
                    event_bus=None,
                )
                if service is None:
                    return None
                service.start()
                self._tenant_services[subject] = service
            return service

    def __getattr__(self, name: str) -> Any:
        service = self._service_for_request()
        if service is None:
            raise AttributeError(name)
        return getattr(service, name)

    def close_tenant_services(self) -> None:
        """Stop background workers created for account-specific memory."""
        with self._lock:
            services = list(self._tenant_services.values())
            self._tenant_services.clear()
        for service in services:
            stop = getattr(service, "stop", None)
            if callable(stop):
                stop()

    def stop(self) -> None:
        """Stop tenant workers and the optional legacy service."""
        self.close_tenant_services()
        stop = getattr(self._base_service, "stop", None)
        if callable(stop):
            stop()


class TenantScopedMemoryBackend:
    """Resolve persistent retrieval memory against the active account path."""

    def __init__(
        self,
        base_backend: Any,
        config: Any,
        *,
        backend_factory: Callable[..., Any] | None = None,
        require_tenant: bool = False,
    ) -> None:
        self._base_backend = base_backend
        self._config = config
        self._backend_factory = backend_factory
        self._require_tenant = require_tenant
        self._tenant_backends: dict[str, Any] = {}
        self._lock = threading.Lock()

    def _create_backend(self, config: Any) -> Any:
        memory_config = getattr(config, "memory", None)
        if memory_config is None:
            return None
        factory = self._backend_factory
        if factory is None:
            import openjarvis.tools.storage  # noqa: F401
            from openjarvis.core.registry import MemoryRegistry

            factory = MemoryRegistry.create
        return factory(
            memory_config.default_backend,
            db_path=memory_config.db_path,
        )

    def for_request(self) -> Any:
        subject = get_tenant_subject()
        if not subject:
            if self._require_tenant:
                return None
            with self._lock:
                if self._base_backend is None and self._config is not None:
                    self._base_backend = self._create_backend(self._config)
                return self._base_backend

        with self._lock:
            backend = self._tenant_backends.get(subject)
            if backend is None:
                if self._config is None:
                    return None
                tenant_config = copy.deepcopy(self._config)
                memory_config = getattr(tenant_config, "memory", None)
                if memory_config is None:
                    return None
                memory_config.db_path = str(get_config_dir() / "memory.db")
                backend = self._create_backend(tenant_config)
                if backend is None:
                    return None
                self._tenant_backends[subject] = backend
            return backend

    def __getattr__(self, name: str) -> Any:
        backend = self.for_request()
        if backend is None:
            raise AttributeError(name)
        return getattr(backend, name)

    def close_tenant_backends(self) -> None:
        """Close all lazily-created account-specific memory backends."""
        with self._lock:
            backends = list(self._tenant_backends.values())
            self._tenant_backends.clear()
        for backend in backends:
            close = getattr(backend, "close", None)
            if callable(close):
                close()

    def close(self) -> None:
        """Close the account stores and any owned legacy backend."""
        self.close_tenant_backends()
        close = getattr(self._base_backend, "close", None)
        if callable(close):
            close()


class TenantScopedTraceStore:
    """Resolve trace persistence against the active account directory."""

    def __init__(
        self,
        base_store: Any,
        config: Any,
        *,
        store_factory: Callable[..., Any] | None = None,
        require_tenant: bool = False,
    ) -> None:
        self._base_store = base_store
        self._config = config
        self._store_factory = store_factory
        self._require_tenant = require_tenant
        self._tenant_stores: dict[str, Any] = {}
        self._lock = threading.Lock()

    def for_request(self) -> Any:
        subject = get_tenant_subject()
        if not subject:
            return None if self._require_tenant else self._base_store

        with self._lock:
            store = self._tenant_stores.get(subject)
            if store is None:
                traces_config = getattr(self._config, "traces", None)
                if traces_config is None or not getattr(traces_config, "enabled", True):
                    return None
                factory = self._store_factory
                if factory is None:
                    from openjarvis.traces.store import TraceStore

                    factory = TraceStore
                store = factory(db_path=get_config_dir() / "traces.db")
                self._tenant_stores[subject] = store
            return store

    def __getattr__(self, name: str) -> Any:
        store = self.for_request()
        if store is None:
            raise AttributeError(name)
        return getattr(store, name)

    def close_tenant_stores(self) -> None:
        """Close all account-specific trace databases."""
        with self._lock:
            stores = list(self._tenant_stores.values())
            self._tenant_stores.clear()
        for store in stores:
            close = getattr(store, "close", None)
            if callable(close):
                close()

    def close(self) -> None:
        """Close the account stores and any owned legacy store."""
        self.close_tenant_stores()
        close = getattr(self._base_store, "close", None)
        if callable(close):
            close()
