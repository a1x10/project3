from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

RGB = tuple[float, float, float]


class AnimError(Exception):
    pass


class SpecError(AnimError):

    def __init__(self, path: str, msg: str, allowed: Sequence[str] = ()):
        self.path = path
        self.allowed = tuple(allowed)
        text = f"{path}: {msg}" if path else msg
        if self.allowed:
            text += ". Можно: " + ", ".join(self.allowed[:40])
        super().__init__(text)


@dataclass(frozen=True)
class OutfitPart:
    style: str
    color: RGB
    print: str | None = None


@dataclass(frozen=True)
class CastSpec:
    id: str
    base: str
    name: str = ""
    skin: RGB | None = None
    hair: str | None = None
    hair_color: RGB | None = None
    eyes: RGB | None = None
    top: OutfitPart | None = None
    bottom: OutfitPart | None = None
    shoes: RGB | None = None
    color: RGB | None = None
    accent: RGB | None = None
    accessories: tuple[str, ...] = ()
    size: float = 1.0


@dataclass(frozen=True)
class PlaceSpec:
    x: float | None = None
    lane: str = "mid"
    facing: str | None = None


@dataclass(frozen=True)
class PropSpec:
    id: str
    kind: str
    x: float = 0.5
    y: float = 0.6
    size: float = 0.2
    color: RGB | None = None
    material: str | None = None
    anim: str = "none"
    text: str = ""
    svg_png: bytes | None = None
    lane: str = "mid"


@dataclass(frozen=True)
class EffectSpec:
    kind: str
    at: float | None = None
    seconds: float | None = None
    x: float | None = None
    y: float | None = None
    amount: str = "normal"


@dataclass(frozen=True)
class TitleSpec:
    text: str
    style: str = "gold3d"
    anim: str = "drop"
    position: str = "top"
    at: float = 0.0
    seconds: float | None = None


@dataclass(frozen=True)
class CameraSpec:
    move: str = "static"
    focus: str | None = None
    amount: float = 0.5


@dataclass(frozen=True)
class BackgroundSpec:
    preset: str = "park"
    time: str = "day"
    weather: str = "clear"
    text: str = ""
    accent: RGB | None = None


@dataclass(frozen=True)
class BeatSpec:

    who: tuple[str, ...] = ()
    do: str | None = None
    line: str | None = None
    line_kind: str = "say"
    emotion: str | None = None
    mark: str | None = None
    to: float | str | None = None
    side: str | None = None
    target: str | None = None
    look: str | None = None
    style: str | None = None
    seconds: float | None = None
    at: float | None = None
    with_prev: bool = False
    effect: EffectSpec | None = None
    camera: str | None = None
    camera_focus: str | None = None
    amount: float | None = None


@dataclass(frozen=True)
class ShotSpec:
    background: BackgroundSpec
    camera: CameraSpec
    place: dict[str, PlaceSpec]
    props: tuple[PropSpec, ...]
    effects: tuple[EffectSpec, ...]
    title: TitleSpec | None
    beats: tuple[BeatSpec, ...]
    seconds: float | None
    transition: str


@dataclass(frozen=True)
class Spec:
    format: str
    size: tuple[int, int]
    cast: dict[str, CastSpec]
    shots: tuple[ShotSpec, ...]
    caption: str
    seed: int
    warnings: tuple[str, ...]
    max_seconds: float = 20.0


@dataclass
class Clip:

    actor: str
    action: str
    t0: float
    t1: float
    layer: int = 0
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class EmotionSpan:
    actor: str
    emotion: str
    t0: float
    t1: float


@dataclass
class MarkEvent:
    actor: str
    kind: str
    t0: float
    t1: float


@dataclass
class Line:

    actor: str
    text: str
    kind: str
    t0: float
    t1: float


@dataclass
class LookSpan:
    actor: str
    target: str
    t0: float
    t1: float


@dataclass
class ActorShot:

    actor: str
    shot: int
    x: float
    lane: str
    facing: int
    visible: bool = True


@dataclass
class PlannedProp:
    shot: int
    prop: PropSpec
    is3d: bool


@dataclass
class PlannedEffect:
    shot: int
    kind: str
    t0: float
    t1: float
    x: float | None
    y: float | None
    amount: str
    seed: int


@dataclass
class PlannedTitle:
    shot: int
    text: str
    style: str
    anim: str
    position: str
    t0: float
    t1: float


@dataclass
class CameraEvent:

    shot: int
    kind: str
    t0: float
    t1: float
    focus: str | None = None
    amount: float = 0.5


@dataclass
class PlannedShot:
    index: int
    t0: float
    t1: float
    background: BackgroundSpec
    transition: str
    transition_s: float = 0.5


@dataclass
class Plan:
    w: int
    h: int
    fps: int
    seed: int
    duration: float
    format: str
    cast: dict[str, CastSpec]
    shots: list[PlannedShot]
    placements: list[ActorShot]
    clips: list[Clip]
    emotions: list[EmotionSpan]
    marks: list[MarkEvent]
    lines: list[Line]
    looks: list[LookSpan]
    props: list[PlannedProp]
    effects: list[PlannedEffect]
    titles: list[PlannedTitle]
    cameras: list[CameraEvent]
    caption: str = ""
    warnings: list[str] = field(default_factory=list)
    quality: str = "normal"

    @property
    def n_frames(self) -> int:
        return max(1, int(round(self.duration * self.fps)))

    def shot_at(self, t: float) -> PlannedShot:
        for shot in self.shots:
            if t < shot.t1:
                return shot
        return self.shots[-1]


@dataclass
class Pose:

    bob: float = 0.0
    lean: float = 0.0
    squash: float = 1.0
    head_tilt: float = 0.0
    yaw: float = 0.0
    arm_l: tuple[float, float] = (0.25, 0.3)
    arm_r: tuple[float, float] = (0.25, 0.3)
    leg_l: tuple[float, float] = (0.06, 0.0)
    leg_r: tuple[float, float] = (0.06, 0.0)
    hand_l: str = "open"
    hand_r: str = "open"
    look: tuple[float, float] = (0.0, 0.0)
    blink: float = 0.0
    emotion: str = "neutral"
    emotion_w: float = 1.0
    mouth_open: float = 0.0
    mouth_shape: str = "m"
    hair_swing: float = 0.0
    tail_swing: float = 0.0
    ear_swing: float = 0.0
    wing_flap: float = 0.0
    marks: tuple[tuple[str, float], ...] = ()
    scale: float = 1.0
    alpha: float = 1.0
    t: float = 0.0


@dataclass
class ActorFrame:

    actor: str
    visible: bool
    pose: Pose
    x: float
    lane: str
    facing: int
    lift: float = 0.0
    speaking: bool = False
