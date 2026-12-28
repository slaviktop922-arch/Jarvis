"""FastAPI application factory for the OpenJarvis API server."""

from __future__ import annotations

import logging
import os
import pathlib
import threading
import time

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from openjarvis.server.analytics_routes import (
    configure_analytics,
    stop_analytics,
)
from openjarvis.server.analytics_routes import (
    router as analytics_router,
)
from openjarvis.server.api_routes import include_all_routes
from openjarvis.server.cloud_model_storage_router import (
    create_cloud_model_storage_router,
)
from openjarvis.server.comparison import comparison_router
from openjarvis.server.connectors_router import create_connectors_router
from openjarvis.server.dashboard import dashboard_router
from openjarvis.server.digest_routes import create_digest_router
from openjarvis.server.github_repository_router import create_github_repository_router
from openjarvis.server.research_router import router as research_router
from openjarvis.server.routes import router
from openjarvis.server.update_center_router import router as update_center_router
from openjarvis.server.upload_router import router as upload_router

logger = logging.getLogger(__name__)
_MANAGED_SHUTDOWN_GRACE_SECONDS = 0.25
_MANAGED_SHUTDOWN_DRAIN_SECONDS = 10.0


def _attach_youtube_tools_to_agent(agent) -> list[str]:
    """Attach enabled YouTube tools to the live tool-calling agent.

    ``jarvis serve`` normally supplies these tools during construction. This
    application-level guard also covers alternate app factories and ensures
    both the agent's advertised tool list and its actual ToolExecutor contain
    the same instances. Existing executor security policy/limits are preserved.
    """
    try:
        from openjarvis.plugins.youtube_agent import is_enabled

        if not is_enabled():
            return []

        if agent is None:
            logger.warning(
                "YouTube Agent is enabled, but the server has no active agent"
            )
            return []

        agent_tools = getattr(agent, "_tools", None)
        executor = getattr(agent, "_executor", None)
        executor_tools = getattr(executor, "_tools", None)
        if not isinstance(agent_tools, list) or not isinstance(executor_tools, dict):
            logger.warning(
                "YouTube Agent is enabled, but agent %s does not expose a compatible "
                "tool executor (agent_tools=%s, executor_tools=%s)",
                getattr(agent, "agent_id", type(agent).__name__),
                type(agent_tools).__name__,
                type(executor_tools).__name__,
            )
            return []

        from openjarvis.tools.youtube import (
            YouTubeOpenVideoTool,
            YouTubeSearchTool,
            YouTubeVideoInfoTool,
        )

        expected = (
            ("youtube_search", YouTubeSearchTool),
            ("youtube_video_info", YouTubeVideoInfoTool),
            ("youtube_open_video", YouTubeOpenVideoTool),
        )
        by_name = {}
        for tool in agent_tools:
            spec = getattr(tool, "spec", None)
            name = getattr(spec, "name", None)
            if name:
                by_name[name] = tool
        by_name.update(executor_tools)

        for name, tool_cls in expected:
            tool = by_name.get(name)
            if tool is None:
                tool = tool_cls()
                by_name[name] = tool
            if not any(
                getattr(getattr(item, "spec", None), "name", None) == name
                for item in agent_tools
            ):
                agent_tools.append(tool)
            # ToolExecutor indexes its live dispatch table by ToolSpec.name.
            # Updating it in place retains all existing policy and rate-limit
            # objects instead of constructing an unguarded replacement.
            executor_tools[name] = tool

        missing = {name for name, _ in expected} - set(executor_tools)
        if missing:
            logger.error(
                "YouTube Agent is enabled but could not attach tools: %s",
                ", ".join(sorted(missing)),
            )
            return sorted(set(executor_tools))

        instruction = (
            "YouTube Agent instructions: When the user asks to find or search "
            "YouTube videos, call youtube_search and return the actual results "
            "with titles, channel names, and links. For a supplied YouTube URL, "
            "call youtube_video_info. When asked to open or share a video, call "
            "youtube_open_video."
        )
        # NativeReActAgent builds its system prompt on every run from
        # _skill_few_shot_examples. Put the routing guidance there so it is
        # actually present in the prompt sent to the model.
        skill_examples = getattr(agent, "_skill_few_shot_examples", None)
        if isinstance(skill_examples, list):
            if instruction not in skill_examples:
                skill_examples.append(instruction)
        else:
            current_prompt = getattr(agent, "_system_prompt", None)
            if isinstance(current_prompt, str) and instruction not in current_prompt:
                agent._system_prompt = (
                    current_prompt.rstrip() + "\n\n" + instruction
                ).strip()

        attached = sorted({name for name, _ in expected}.intersection(executor_tools))
        logger.info(
            "YouTube Agent runtime verification passed for %s: %s",
            getattr(agent, "agent_id", type(agent).__name__),
            ", ".join(attached),
        )
        return attached
    except Exception:
        logger.exception(
            "Could not attach YouTube Agent tools to the live server agent"
        )
        return []


_GITHUB_REPOSITORY_TOOL_NAMES = (
    "github_repository_list_files",
    "github_repository_read_file",
    "github_repository_create_branch",
    "github_repository_update_file",
    "github_repository_create_pull_request",
    "github_actions_dispatch",
    "github_repository_list_issues",
    "github_repository_list_pull_requests",
    "github_actions_list_runs",
    "github_actions_get_run_jobs",
    "github_actions_get_job_logs",
    "github_repository_get_issue",
    "github_repository_get_pull_request",
)


def _attach_github_repository_tools_to_agent(agent) -> list[str]:
    """Attach the GitHub Repository Agent tools to the live chat runtime.

    Tool registration alone only makes tools discoverable in the settings
    catalogue. Chat tool-calling also needs the same instances in both the
    model-facing declaration list and ToolExecutor's dispatch table. The
    tools retain their existing tenant, repository allowlist, permission
    prompt, and per-action authorization checks.
    """
    if agent is None:
        return []

    try:
        import openjarvis.tools.github_repository as github_repository_tools
        from openjarvis.core.registry import ToolRegistry

        tool_classes = {
            "github_repository_list_files": (
                github_repository_tools.GitHubRepositoryListFilesTool
            ),
            "github_repository_read_file": (
                github_repository_tools.GitHubRepositoryReadFileTool
            ),
            "github_repository_create_branch": (
                github_repository_tools.GitHubRepositoryCreateBranchTool
            ),
            "github_repository_update_file": (
                github_repository_tools.GitHubRepositoryUpdateFileTool
            ),
            "github_repository_create_pull_request": (
                github_repository_tools.GitHubRepositoryCreatePullRequestTool
            ),
            "github_actions_dispatch": (
                github_repository_tools.GitHubActionsDispatchTool
            ),
            "github_repository_list_issues": (
                github_repository_tools.GitHubRepositoryListIssuesTool
            ),
            "github_repository_list_pull_requests": (
                github_repository_tools.GitHubRepositoryListPullRequestsTool
            ),
            "github_actions_list_runs": (
                github_repository_tools.GitHubActionsListRunsTool
            ),
            "github_actions_get_run_jobs": (
                github_repository_tools.GitHubActionsGetRunJobsTool
            ),
            "github_actions_get_job_logs": (
                github_repository_tools.GitHubActionsGetJobLogsTool
            ),
            "github_repository_get_issue": (
                github_repository_tools.GitHubRepositoryGetIssueTool
            ),
            "github_repository_get_pull_request": (
                github_repository_tools.GitHubRepositoryGetPullRequestTool
            ),
        }

        agent_tools = getattr(agent, "_tools", None)
        executor = getattr(agent, "_executor", None)
        executor_tools = getattr(executor, "_tools", None)
        if not isinstance(agent_tools, list) or not isinstance(executor_tools, dict):
            logger.warning(
                "GitHub Repository Agent could not attach to %s: "
                "agent_tools=%s, executor_tools=%s",
                getattr(agent, "agent_id", type(agent).__name__),
                type(agent_tools).__name__,
                type(executor_tools).__name__,
            )
            return []

        agent_tool_indices = {}
        for index, tool in enumerate(agent_tools):
            name = getattr(getattr(tool, "spec", None), "name", None)
            if name:
                agent_tool_indices[name] = index

        attached = []
        missing = []
        for name in _GITHUB_REPOSITORY_TOOL_NAMES:
            index = agent_tool_indices.get(name)
            existing_agent_tool = agent_tools[index] if index is not None else None
            # Prefer the executor's already-authorized instance if present,
            # then mirror that exact instance into the model declaration list.
            tool = executor_tools.get(name) or existing_agent_tool
            if tool is None:
                if ToolRegistry.contains(name):
                    tool = ToolRegistry.create(name)
                else:
                    tool = tool_classes[name]()
            if index is None:
                agent_tool_indices[name] = len(agent_tools)
                agent_tools.append(tool)
            else:
                agent_tools[index] = tool
            # Update the existing executor dispatch table in place. This keeps
            # its configured confirmation, capability, rate-limit, and audit
            # policy objects intact.
            executor_tools[name] = tool
            attached.append(name)

        if missing:
            logger.error(
                "GitHub Repository Agent tools missing from ToolRegistry: %s",
                ", ".join(missing),
            )

        instruction = (
            "GitHub Repository Agent instructions: When the user asks to inspect "
            "the connected GitHub repository, list files, read source files, "
            "review issues or pull requests, or inspect GitHub Actions, use the "
            "matching github_repository_* or github_actions_* tool. Do not answer "
            "from web search or memory as though the repository was read. Report "
            "tool errors and permission requests honestly. Never claim that a "
            "repository change was made unless the corresponding tool confirms it."
        )
        # NativeReActAgent rebuilds its system prompt for every run from
        # _skill_few_shot_examples. Add the instruction there when available,
        # so the model actually receives the repository-tool routing guidance.
        skill_examples = getattr(agent, "_skill_few_shot_examples", None)
        if isinstance(skill_examples, list):
            if instruction not in skill_examples:
                skill_examples.append(instruction)
        else:
            current_prompt = getattr(agent, "_system_prompt", None)
            if isinstance(current_prompt, str) and instruction not in current_prompt:
                agent._system_prompt = (
                    current_prompt.rstrip() + "\n\n" + instruction
                ).strip()

        logger.info(
            "GitHub Repository Agent runtime attached %d/%d tools to %s",
            len(attached),
            len(_GITHUB_REPOSITORY_TOOL_NAMES),
            getattr(agent, "agent_id", type(agent).__name__),
        )
        return attached
    except Exception:
        logger.exception(
            "Could not attach GitHub Repository Agent tools to the live chat runtime"
        )
        return []


def _restore_sendblue_bindings(app: FastAPI) -> None:
    """Restore SendBlue channel bindings from the database on startup.

    If a SendBlue binding was created via the Messaging tab and the server
    restarts, this ensures the ChannelBridge + DeepResearchAgent are wired
    up so incoming webhooks continue to work.
    """
    try:
        mgr = getattr(app.state, "agent_manager", None)
        if mgr is None:
            return

        # Check all agents for sendblue bindings
        for agent in mgr.list_agents():
            agent_id = agent.get("id", agent.get("agent_id", ""))
            bindings = mgr.list_channel_bindings(agent_id)
            for b in bindings:
                if b.get("channel_type") != "sendblue":
                    continue
                config = b.get("config", {})
                api_key_id = config.get("api_key_id", "")
                api_secret_key = config.get("api_secret_key", "")
                from_number = config.get("from_number", "")
                if not api_key_id or not api_secret_key:
                    continue

                from openjarvis.channels.sendblue import SendBlueChannel

                sb = SendBlueChannel(
                    api_key_id=api_key_id,
                    api_secret_key=api_secret_key,
                    from_number=from_number,
                )
                sb.connect()
                app.state.sendblue_channel = sb

                # Create ChannelBridge if none exists
                bridge = getattr(app.state, "channel_bridge", None)
                if bridge and hasattr(bridge, "_channels"):
                    bridge._channels["sendblue"] = sb
                else:
                    from openjarvis.server.channel_bridge import ChannelBridge
                    from openjarvis.server.session_store import SessionStore

                    session_store = SessionStore()
                    engine = getattr(app.state, "engine", None)
                    dr_agent = None
                    if engine:
                        from openjarvis.server.agent_manager_routes import (
                            _build_deep_research_tools,
                        )

                        tools = _build_deep_research_tools(engine=engine, model="")
                        if tools:
                            from openjarvis.agents.deep_research import (
                                DeepResearchAgent,
                            )

                            model_name = getattr(app.state, "model", "") or getattr(
                                engine, "_model", ""
                            )
                            dr_agent = DeepResearchAgent(
                                engine=engine,
                                model=model_name,
                                tools=tools,
                                bus=getattr(app.state, "bus", None),
                                capability_policy=getattr(
                                    app.state, "capability_policy", None
                                ),
                                rate_limiter=getattr(app.state, "rate_limiter", None),
                                agent_id=agent_id,
                            )

                    bus = getattr(app.state, "bus", None)
                    if bus is None:
                        from openjarvis.core.events import EventBus

                        bus = EventBus()

                    app.state.channel_bridge = ChannelBridge(
                        channels={"sendblue": sb},
                        session_store=session_store,
                        bus=bus,
                        agent_manager=mgr,
                        deep_research_agent=dr_agent,
                    )

                logger.info(
                    "Restored SendBlue channel binding: %s",
                    from_number,
                )
                return  # Only need one SendBlue binding
    except Exception as exc:
        logger.debug("SendBlue binding restore skipped: %s", exc)


# No-cache headers applied to static file responses
_NO_CACHE_HEADERS = {
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
}


class _NoCacheStaticFiles(StaticFiles):
    """StaticFiles subclass that adds no-cache headers to every response."""

    async def __call__(self, scope, receive, send):
        async def _send_with_headers(message):
            if message["type"] == "http.response.start":
                extra = [(k.encode(), v.encode()) for k, v in _NO_CACHE_HEADERS.items()]
                # Remove etag and last-modified
                existing = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() not in (b"etag", b"last-modified")
                ]
                message = {**message, "headers": existing + extra}
            await send(message)

        await super().__call__(scope, receive, _send_with_headers)


def create_app(
    engine,
    model: str,
    *,
    agent=None,
    bus=None,
    engine_name: str = "",
    agent_name: str = "",
    channel_bridge=None,
    config=None,
    memory_backend=None,
    own_memory_backend: bool = False,
    memory_service=None,
    speech_backend=None,
    agent_manager=None,
    agent_scheduler=None,
    mcp_tools=None,
    mcp_clients=None,
    capability_policy=None,
    rate_limiter=None,
    audit_logger=None,
    api_key: str = "",
    webhook_config: dict | None = None,
    cors_origins: list[str] | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application.

    Parameters
    ----------
    engine:
        The inference engine to use for completions.
    model:
        Default model name.
    agent:
        Optional agent instance for agent-mode completions.
    bus:
        Optional event bus for telemetry.
    channel_bridge:
        Optional channel bridge for multi-platform messaging.
    config:
        Optional JarvisConfig for other settings.
    """
    original_engine = engine
    security_enabled = config is not None and getattr(
        getattr(config, "security", None), "enabled", False
    )
    if security_enabled:
        if bus is None:
            from openjarvis.core.events import EventBus

            bus = EventBus(record_history=False)
        if any(
            primitive is None
            for primitive in (capability_policy, rate_limiter, audit_logger)
        ):
            # Programmatic factory callers must receive the same config-driven
            # enforcement as ``jarvis serve``. Explicitly injected primitives
            # remain authoritative; only missing pieces are derived.
            from openjarvis.security import setup_security

            derived_security = setup_security(config, engine, bus)
            engine = derived_security.engine
            if capability_policy is None:
                capability_policy = derived_security.capability_policy
            if rate_limiter is None:
                rate_limiter = derived_security.rate_limiter
            if audit_logger is None:
                audit_logger = derived_security.audit_logger

    # A pre-built tool-using agent is part of the factory's remote execution
    # surface too. Fill only missing executor fields so explicit per-agent
    # wiring remains authoritative.
    if agent is not None and getattr(agent, "_engine", None) is original_engine:
        agent._engine = engine
    from openjarvis.security.runtime import wire_agent_security

    wire_agent_security(
        agent,
        bus=bus,
        capability_policy=capability_policy,
        rate_limiter=rate_limiter,
        agent_id=(
            agent_name
            or getattr(agent, "_runtime_agent_id", "")
            or getattr(agent, "agent_id", "")
        ),
        overwrite=False,
        synchronize_runtime_cache=True,
    )

    # Final application-boundary attachment: update both agent._tools (model
    # tool declarations) and agent._executor._tools (actual dispatch table).
    youtube_runtime_tools = _attach_youtube_tools_to_agent(agent)
    github_repository_runtime_tools = _attach_github_repository_tools_to_agent(agent)

    app = FastAPI(
        title="OpenJarvis API",
        description="OpenAI-compatible API server for OpenJarvis",
        version="0.1.0",
    )

    from fastapi.responses import JSONResponse

    from openjarvis.server.tenant_services import TenantContextRequiredError

    @app.exception_handler(TenantContextRequiredError)
    async def tenant_context_required_handler(request, exc):
        return JSONResponse(
            {"detail": "Google sign-in required"},
            status_code=401,
        )

    from fastapi.middleware.cors import CORSMiddleware

    # Allow deployments to pin the exact browser origins via
    # OPENJARVIS_CORS_ORIGINS (comma-separated). On an exposed server this
    # should be set to your real frontend origin(s) only — never "*", which
    # combined with allow_credentials=True would let any website call the API
    # in the user's authenticated context.
    _env_origins = os.environ.get("OPENJARVIS_CORS_ORIGINS", "").strip()
    if cors_origins is not None:
        _origins = cors_origins
    elif _env_origins:
        _origins = [o.strip() for o in _env_origins.split(",") if o.strip()]
    else:
        _origins = [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:5174",
            "http://127.0.0.1:5174",
            # Tauri 2 production webview origins:
            #   macOS / Linux / iOS  -> tauri://localhost
            #   Windows / Android    -> http://tauri.localhost (default),
            #                           https://tauri.localhost when
            #                           windows.useHttpsScheme is enabled
            "tauri://localhost",
            "http://tauri.localhost",
            "https://tauri.localhost",
            # Android WebViewAssetLoader origin used by the JARVIZ mobile client.
            "https://appassets.androidplatform.net",
        ]
    # Defense in depth: a literal "*" with credentials is unsafe. Refuse it.
    _origins = [o for o in _origins if o != "*"]
    # Store dependencies in app state
    app.state.engine = engine
    app.state.model = model
    app.state.agent = agent
    app.state.youtube_agent_runtime_tools = list(youtube_runtime_tools)
    app.state.github_repository_runtime_tools = list(github_repository_runtime_tools)
    app.state.bus = bus
    app.state.engine_name = engine_name
    app.state.agent_name = agent_name or (
        getattr(agent, "agent_id", None) if agent else None
    )
    app.state.channel_bridge = channel_bridge
    app.state.config = config
    try:
        from openjarvis.plugins.youtube_agent import is_enabled

        app.state.youtube_agent_enabled_at_startup = is_enabled()
    except Exception:
        app.state.youtube_agent_enabled_at_startup = False
    app.state._memory_backend_lock = threading.Lock()
    from openjarvis.server.auth_sessions import google_auth_enabled
    from openjarvis.server.tenant_services import (
        TenantScopedMemoryBackend,
        TenantScopedMemoryService,
    )

    multiuser_enabled = google_auth_enabled(api_key)
    if multiuser_enabled and agent_scheduler is not None:
        raise ValueError(
            "The shared agent scheduler cannot run with multi-user authentication"
        )
    if multiuser_enabled:
        app.state.memory_backend = (
            memory_backend
            if isinstance(memory_backend, TenantScopedMemoryBackend)
            else TenantScopedMemoryBackend(
                memory_backend,
                config,
                require_tenant=True,
            )
        )
    else:
        app.state.memory_backend = memory_backend
    app.state._owns_memory_backend = bool(own_memory_backend)
    app.state.memory_service = (
        TenantScopedMemoryService(
            memory_service,
            config,
            engine,
            model,
            require_tenant=True,
        )
        if multiuser_enabled
        else memory_service
    )
    app.state.speech_backend = speech_backend
    if multiuser_enabled:
        if config is not None and config.agent_manager.enabled:
            from openjarvis.server.tenant_services import TenantScopedAgentManager

            app.state.agent_manager = TenantScopedAgentManager(
                agent_manager,
                require_tenant=True,
            )
        else:
            app.state.agent_manager = None
    else:
        app.state.agent_manager = agent_manager
    app.state.agent_scheduler = agent_scheduler
    # Security primitives for the managed-agent HTTP/SSE routes
    # (agent_manager_routes.py). Previously never passed here at all, so
    # every managed agent reached over the network ran with no RBAC gate,
    # no rate limiting, and no audit trail regardless of config.
    app.state.capability_policy = capability_policy
    app.state.rate_limiter = rate_limiter
    app.state.audit_logger = audit_logger
    app.state.mcp_tools = list(mcp_tools or [])
    app.state._mcp_discovery_lock = threading.Lock()
    app.state._mcp_clients_lock = threading.Lock()
    app.state._mcp_clients = list(mcp_clients or [])
    app.state._managed_worker_lock = threading.Lock()
    app.state._managed_workers: set[threading.Thread] = set()
    app.state._managed_runtime_stopping = False
    app.state.session_start = time.time()
    # Exposed so WebSocket handlers can authenticate the handshake (the HTTP
    # AuthMiddleware never sees WS upgrade requests). Empty = auth disabled.
    app.state.api_key = api_key

    @app.on_event("shutdown")
    async def _shutdown_managed_runtime() -> None:
        # Quiesce every producer before touching the shared MCP pool. Route
        # workers are registered under this lock, so none can slip in after
        # the snapshot. The scheduler has a two-phase stop because closing an
        # MCP transport may be what releases an in-flight tick.
        with app.state._managed_worker_lock:
            app.state._managed_runtime_stopping = True
            managed_workers = list(app.state._managed_workers)

        # Stop external listener threads before draining ticks or closing the
        # shared MCP pool. Channel callbacks are wired to that same pool by
        # ``serve`` and otherwise could race teardown or survive app restart.
        channel_bridge = getattr(app.state, "channel_bridge", None)
        disconnect_channels = getattr(channel_bridge, "disconnect", None)
        if callable(disconnect_channels):
            try:
                disconnect_channels()
            except Exception:
                logger.debug("Channel bridge shutdown failed", exc_info=True)

        def _join_workers(timeout: float) -> None:
            deadline = time.monotonic() + timeout
            for thread in managed_workers:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                thread.join(timeout=remaining)

        scheduler = getattr(app.state, "agent_scheduler", None)
        scheduler_wait = None
        scheduler_drained = True
        if scheduler is not None:
            try:
                request_stop = getattr(scheduler, "request_stop", None)
                wait_stopped = getattr(scheduler, "wait_stopped", None)
                if callable(request_stop) and callable(wait_stopped):
                    request_stop()
                    scheduler_wait = wait_stopped
                    scheduler_drained = bool(
                        wait_stopped(timeout=_MANAGED_SHUTDOWN_GRACE_SECONDS)
                    )
                else:
                    scheduler.stop()
                    scheduler_drained = not bool(
                        getattr(scheduler, "is_running", False)
                    )
            except Exception:
                scheduler_drained = False
                logger.debug("Agent scheduler shutdown failed", exc_info=True)

        # Give normal work a brief chance to finish before cancellation.
        _join_workers(timeout=_MANAGED_SHUTDOWN_GRACE_SECONDS)
        with app.state._mcp_clients_lock:
            mcp_clients_to_close = list(app.state._mcp_clients)
        for client in mcp_clients_to_close:
            try:
                client.close()
            except Exception:
                logger.debug("MCP client shutdown failed", exc_info=True)

        # Transport closure interrupts blocked MCP reads. Drain the workers a
        # second time so shutdown does not return while they still own runtime
        # state. Any stragglers can no longer issue transport requests because
        # MCPClient marks itself closed before closing its transport.
        if scheduler_wait is not None:
            try:
                scheduler_drained = bool(
                    scheduler_wait(timeout=_MANAGED_SHUTDOWN_DRAIN_SECONDS)
                )
            except Exception:
                scheduler_drained = False
                logger.debug("Agent scheduler drain failed", exc_info=True)
        _join_workers(timeout=_MANAGED_SHUTDOWN_DRAIN_SECONDS)
        alive = [thread.name for thread in managed_workers if thread.is_alive()]
        if alive:
            logger.warning("Managed workers did not stop during shutdown: %s", alive)

        # A backend created by ``serve`` or lazily by a managed route belongs
        # to this app process. Close it only after every tracked consumer has
        # been drained; injected/borrowed backends remain the caller's concern.
        owned_memory_backend = None
        runtime_drained = scheduler_drained and not alive
        if runtime_drained:
            with app.state._memory_backend_lock:
                if app.state._owns_memory_backend:
                    owned_memory_backend = app.state.memory_backend
                    app.state.memory_backend = None
                    app.state._owns_memory_backend = False
        else:
            # A live worker may itself hold _memory_backend_lock while opening
            # the backend. Respect the bounded shutdown deadline: do not wait
            # on that lock or mutate ownership until every consumer is gone.
            logger.warning(
                "Skipping memory backend cleanup because managed runtime "
                "consumers did not stop"
            )
        close_memory = getattr(owned_memory_backend, "close", None)
        if callable(close_memory):
            try:
                close_memory()
            except Exception:
                logger.debug("Memory backend shutdown failed", exc_info=True)

    # Wire up trace store if traces are enabled.
    #
    # We deliberately do NOT subscribe the trace store to the bus. The chat
    # endpoints persist through a TraceCollector that calls store.save()
    # directly (mirroring system/orchestrator.py), and the collector ALSO
    # publishes TRACE_COMPLETE. A store subscribed to that same bus would
    # therefore save every agent trace twice — the second INSERT hitting the
    # UNIQUE constraint on trace_id (a 500 on every completion). Keeping the
    # collector the single writer is what makes the dual code path safe; only
    # the telemetry store is bus-subscribed (see system/builder.py).
    app.state.trace_store = None
    app.state.tenant_trace_stores = {}
    app.state.tenant_trace_store_lock = threading.Lock()
    try:
        from openjarvis.core.config import load_config

        cfg = config if config is not None else load_config()
        if cfg.traces.enabled:
            if multiuser_enabled:
                from openjarvis.server.tenant_services import TenantScopedTraceStore

                app.state.trace_store = TenantScopedTraceStore(
                    None,
                    cfg,
                    require_tenant=True,
                )
            else:
                from openjarvis.traces.store import TraceStore

                app.state.trace_store = TraceStore(db_path=cfg.traces.db_path)
    except Exception:
        pass  # traces are optional; don't block server startup

    # Wire up external analytics if enabled (PostHog) — never block startup.
    # Note: we do NOT fire app_opened here. The frontend owns that event
    # because "server started" (this code path) is not the same as "user
    # opened the app" — the server can run headless via cron, daemons,
    # or test suites.
    app.state.analytics_client = None
    app.state.analytics_bridge = None
    try:
        from openjarvis.core.config import load_config

        _cfg = config if config is not None else load_config()
        configure_analytics(app, _cfg)
    except Exception as _exc:
        logger.debug("Analytics init skipped: %s", _exc)

    @app.on_event("shutdown")
    async def _shutdown_analytics() -> None:
        stop_analytics(app)
        for store in app.state.tenant_trace_stores.values():
            try:
                store.close()
            except Exception:
                logger.warning("Tenant trace store shutdown failed", exc_info=True)
        trace_store = getattr(app.state, "trace_store", None)
        close_tenant_stores = getattr(trace_store, "close_tenant_stores", None)
        if callable(close_tenant_stores):
            try:
                close_tenant_stores()
            except Exception:
                logger.warning("Tenant trace store shutdown failed", exc_info=True)
        elif callable(getattr(trace_store, "close", None)):
            try:
                trace_store.close()
            except Exception:
                logger.warning("Trace store shutdown failed", exc_info=True)
        manager = getattr(app.state, "agent_manager", None)
        close_tenant_managers = getattr(manager, "close_tenant_managers", None)
        if callable(close_tenant_managers):
            try:
                close_tenant_managers()
            except Exception:
                logger.warning("Tenant agent manager shutdown failed", exc_info=True)
        memory_service = getattr(app.state, "memory_service", None)
        close_tenant_services = getattr(memory_service, "close_tenant_services", None)
        if callable(close_tenant_services):
            try:
                close_tenant_services()
            except Exception:
                logger.warning("Tenant memory service shutdown failed", exc_info=True)
        memory_backend = getattr(app.state, "memory_backend", None)
        close_tenant_backends = getattr(memory_backend, "close_tenant_backends", None)
        if callable(close_tenant_backends):
            try:
                close_tenant_backends()
            except Exception:
                logger.warning("Tenant memory backend shutdown failed", exc_info=True)

    # Stop the background memory service cleanly when the server shuts down.
    if memory_service is not None:

        @app.on_event("shutdown")
        async def _shutdown_memory_service() -> None:
            svc = getattr(app.state, "memory_service", None)
            if svc is not None:
                try:
                    svc.stop()
                except Exception:
                    pass

    from openjarvis.server.google_auth_router import create_google_auth_router
    from openjarvis.server.sync_router import create_sync_router

    app.include_router(create_google_auth_router(api_key))
    app.include_router(create_sync_router())
    app.include_router(create_cloud_model_storage_router())
    app.include_router(update_center_router)
    app.include_router(router)
    app.include_router(dashboard_router)
    app.include_router(comparison_router)
    app.include_router(create_connectors_router())
    app.include_router(create_github_repository_router())
    app.include_router(create_digest_router())
    app.include_router(upload_router)
    app.include_router(research_router)
    app.include_router(analytics_router)
    include_all_routes(app, tenant_scoped=multiuser_enabled)

    # Restore SendBlue channel bindings from database on startup
    _restore_sendblue_bindings(app)

    # Add security headers middleware
    try:
        from openjarvis.server.middleware import create_security_middleware

        middleware_cls = create_security_middleware()
        if middleware_cls is not None:
            app.add_middleware(middleware_cls)
    except Exception as exc:
        logger.debug("Security middleware init skipped: %s", exc)

    # Per-request user time zone for prompts (X-OpenJarvis-Timezone)
    from openjarvis.server.timezone_middleware import TimezoneMiddleware

    app.add_middleware(TimezoneMiddleware)

    # API key authentication middleware
    if api_key:
        try:
            from openjarvis.server.auth_middleware import AuthMiddleware

            app.add_middleware(AuthMiddleware, api_key=api_key)
            from openjarvis.server.tenant_middleware import TenantContextMiddleware

            app.add_middleware(TenantContextMiddleware, api_key=api_key)
        except Exception as exc:
            logger.debug("Auth middleware init skipped: %s", exc)

    # Register CORS last so it is the outermost middleware. In addition to
    # handling preflights, this ensures browser clients can read 401 responses
    # produced directly by AuthMiddleware instead of seeing an opaque CORS
    # network error.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Mount webhook routes (always — SendBlue may be configured dynamically)
    if webhook_config:
        try:
            from openjarvis.server.webhook_routes import (
                create_webhook_router,
            )

            webhook_router = create_webhook_router(
                bridge=channel_bridge,
                twilio_auth_token=webhook_config.get("twilio_auth_token", ""),
                bluebubbles_password=webhook_config.get("bluebubbles_password", ""),
                whatsapp_verify_token=webhook_config.get("whatsapp_verify_token", ""),
                whatsapp_app_secret=webhook_config.get("whatsapp_app_secret", ""),
            )
            app.include_router(webhook_router)
        except Exception as exc:
            logger.debug("Webhook routes init skipped: %s", exc)

    # Serve static frontend assets if the static/ directory exists
    static_dir = pathlib.Path(__file__).parent / "static"
    if static_dir.is_dir():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount(
                "/assets",
                _NoCacheStaticFiles(directory=assets_dir),
                name="static-assets",
            )

        @app.get("/{full_path:path}")
        async def spa_catch_all(full_path: str):
            """Serve static files directly, fall back to index.html for SPA routes."""
            if full_path:
                candidate = (static_dir / full_path).resolve()
                # Path traversal prevention
                resolved_root = static_dir.resolve()
                if candidate.is_relative_to(resolved_root) and candidate.is_file():
                    return FileResponse(candidate, headers=_NO_CACHE_HEADERS)
            return FileResponse(
                static_dir / "index.html",
                headers=_NO_CACHE_HEADERS,
            )

    return app


__all__ = ["create_app"]
