"""Registry of all 11 spatio-temporal tasks across 3 task families."""

from __future__ import annotations

from .base import SpatioTemporalTask
from .cannons import make_cannon_tasks
from .live_timing import make_live_timing_tasks
from .redstone_timing import make_redstone_timing_tasks


def get_all_tasks() -> list[SpatioTemporalTask]:
    return [
        *make_cannon_tasks(),
        *make_redstone_timing_tasks(),
        *make_live_timing_tasks(),
    ]


def get_task_map() -> dict[str, SpatioTemporalTask]:
    return {t.task_id: t for t in get_all_tasks()}


__all__ = ["get_all_tasks", "get_task_map"]
