from __future__ import annotations

from typing import Any, Callable

import cairocffi as cairo

from ..model import PlannedTitle, Pose, PropSpec
from .meshpat import mesh_pattern_available
from .props3d import draw_prop
from .text3d import draw_title3d as _draw_title3d
from .toys import draw_toy, toy_head_anchor

__all__ = ["draw_prop3d", "draw_title3d", "draw_toy3d", "mesh_pattern_available", "toy_head_anchor"]

FaceFn = Callable[[Any, Any, Pose, float, float, float, float], None]


def draw_prop3d(ctx: cairo.Context, prop: PropSpec, t: float, x: float, y: float, size_px: float, cache: dict,
                quality: str = "normal") -> None:
    draw_prop(ctx, prop, t, x, y, size_px, cache, quality)


def draw_title3d(ctx: cairo.Context, title: PlannedTitle, t: float, w: int, h: int, cache: dict,
                 quality: str = "normal") -> None:
    _draw_title3d(ctx, title, t, w, h, cache, quality)


def draw_toy3d(ctx: cairo.Context, look: Any, pose: Pose, x: float, y: float, height_px: float, facing: int,
               cache: dict, face_fn: FaceFn) -> None:
    draw_toy(ctx, look, pose, x, y, height_px, facing, cache, face_fn)
