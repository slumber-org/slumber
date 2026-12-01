"""Subprocess entry point for running one ezmsg pipeline graph."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any

import ezmsg.core as ez
from loguru import logger

from slumber.pipeline.build import build_pipeline_graph
from slumber.schemas.condition import Pipeline

if TYPE_CHECKING:
    from multiprocessing.synchronize import Event as EventType


def _arm_ready_after_initialize(
    components: Mapping[str, ez.Unit],
    ready: EventType,
) -> None:
    """Set *ready* once every unit's ``initialize`` has finished.

    ezmsg calls ``unit.setup()`` → ``unit.initialize()`` in the pipeline
    process (for units not marked ``@ez.process``). Wrapping the bound
    ``initialize`` methods lets the parent wait until writers have opened
    their files before ``stop_pipeline``.
    """
    if not components:
        ready.set()
        return

    state = {"remaining": len(components)}

    for unit in components.values():
        original = unit.initialize

        async def _initialize(
            *args: Any,
            _original: Callable[..., Any] = original,
            **kwargs: Any,
        ) -> None:
            result = _original(*args, **kwargs)
            if isinstance(result, Awaitable):
                await result
            state["remaining"] -= 1
            if state["remaining"] == 0:
                ready.set()

        unit.initialize = _initialize  # type: ignore[method-assign]


def run_pipeline_graph(
    pipeline: Pipeline,
    *,
    ready: EventType | None = None,
) -> None:
    """Build and run an ezmsg graph for *pipeline* (blocks until terminated).

    Intended as a :class:`multiprocessing.Process` target. Unit settings must
    already be path-resolved. The parent stops the graph by terminating the
    process; there is no pipeline→engine channel.

    Args:
        pipeline: Pipeline whose unit settings are already path-resolved.
        ready: Optional event set after every unit ``initialize`` completes.
    """
    components, connections = build_pipeline_graph(pipeline)
    logger.info(
        "Running pipeline {!r} with {} unit(s) and {} connection(s)",
        pipeline.id,
        len(components),
        len(connections),
    )
    if ready is not None:
        _arm_ready_after_initialize(components, ready)
    ez.run(components=components, connections=connections)


def run_pipeline_payload(
    pipeline_id: str,
    units: list[dict[str, Any]],
    connections: list[tuple[str, str]],
    ready: EventType | None = None,
) -> None:
    """Rebuild a :class:`Pipeline` from a picklable payload and run it.

    Args:
        pipeline_id: Pipeline id (for logging / Process naming).
        units: List of ``{"id", "type", "settings"}`` dicts.
        connections: List of ``(output, input)`` endpoint strings.
        ready: Optional event forwarded to :func:`run_pipeline_graph`.
    """
    pipeline = Pipeline.model_validate(
        {
            "id": pipeline_id,
            "units": units,
            "connections": [{"output": out, "input": inp} for out, inp in connections],
        }
    )
    run_pipeline_graph(pipeline, ready=ready)
