"""Background tool workers must retain request-scoped context variables."""

from __future__ import annotations

from contextvars import ContextVar

from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import _BoundedToolRunner


def test_tool_runner_propagates_contextvars_to_worker():
    tenant = ContextVar("test_tenant_context", default="missing")
    runner = _BoundedToolRunner(max_workers=1, max_pending=1)

    def read_tenant() -> ToolResult:
        return ToolResult(
            tool_name="context_probe",
            content=tenant.get(),
            success=True,
        )

    try:
        tenant.set("tenant-a")
        future = runner.submit(read_tenant)
        tenant.set("tenant-b")
        assert future is not None
        assert future.result(timeout=3).content == "tenant-a"
    finally:
        runner.shutdown()
