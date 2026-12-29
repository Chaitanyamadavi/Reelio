"""Original duels. The board is revisioned with the timeline, each take pins its own direction."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from .schema import Colour, SchemaV1, Timestamp

Detail = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Action = Literal["watch", "rush", "vault", "clash", "blast", "rupture", "truce"]
Camera = Literal["push", "pull", "pan", "still"]
Effect = Literal["none", "sparks", "energy", "debris"]
CONTACT = 0.55


class Fighter(SchemaV1):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)
    ]
    description: Detail
    costume: Detail
    silhouette: Literal["mantle", "scarf", "crest"]
    color: Colour
    reference_id: UUID | None = None


class Direction(SchemaV1):
    left: Fighter = Fighter(
        name="Sorae",
        description="An adult courier defending the last beacon",
        costume="Cobalt plate and a long turquoise scarf",
        silhouette="scarf",
        color="#42EDFF",
    )
    right: Fighter = Fighter(
        name="Vey",
        description="An exiled adult sentinel who guards the pass",
        costume="Red lacquer and a split mantle",
        silhouette="mantle",
        color="#FF654A",
    )
    world: Literal["citadel", "peaks", "ruins"] = "citadel"
    environment: Detail = "A signal tower above a drowned city"
    lighting: Literal["eclipse", "sunset", "storm"] = "eclipse"
    style: Literal["anime", "cinematic"] = "anime"
    aspect: Literal["16:9", "9:16", "21:9"] = "16:9"
    brief: Detail = "Two rivals fight over the beacon until a fracture forces a truce."
    seed: int = Field(default=72, ge=0, le=999999, strict=True)
    reference_id: UUID | None = None

    @model_validator(mode="after")
    def distinct(self):
        if self.left.name.casefold() == self.right.name.casefold():
            raise ValueError("Give the two fighters different names.")
        return self

    def direction(self):
        return f"Original {self.style} duel, {self.aspect}, {self.world}, {self.environment}, {self.lighting} light. {self.brief} Hold the screen axis. No lettering."


class Beat(SchemaV1):
    action: Action
    camera: Camera
    effect: Effect
    lead: Literal["left", "right"]
    prompt: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]
    seconds: int = Field(default=2, ge=1, le=8, strict=True)
    engine: Literal["motion", "comfyui", "comfy_api"] = "motion"
    profile: str | None = Field(
        default=None, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}$"
    )
    source_id: UUID | None = None
    variant: int = Field(default=0, ge=0, le=999999, strict=True)

    @model_validator(mode="after")
    def inputs(self):
        if (
            self.engine == "motion" and (self.source_id or self.profile is not None)
        ) or (self.engine != "motion" and not self.profile):
            raise ValueError("Select a model profile for AI shots only.")
        return self


class Take(SchemaV1):
    direction: Direction
    beat: Beat

    def prompt(self):
        b = self.beat
        cast = " ".join(
            f"{side} {f.name}, {f.description}, {f.costume}, {f.color} {f.silhouette}."
            for side, f in (
                ("Left", self.direction.left),
                ("Right", self.direction.right),
            )
        )
        return f"{cast} {b.lead} leads a {b.action}. Effect {b.effect}. {b.prompt}"


class Board(SchemaV1):
    direction: Direction
    story: str = Field(min_length=1, max_length=500)
    scenes: tuple[Beat, ...] = Field(min_length=1, max_length=12)
    template: Literal["anime-kinetic", "action-highlight", "cinematic-scene", "reveal"]
    music_id: UUID | None = None
    impact_id: UUID | None = None


class SaveBoard(SchemaV1):
    revision: Timestamp
    board: Board


class ProduceBattle(SchemaV1):
    revision: Timestamp
    request_id: UUID
    previous: UUID | None = None
    regenerate: tuple[Annotated[int, Field(strict=True, ge=0, lt=12)], ...] = Field(
        default=(), max_length=12
    )


class Evaluation(SchemaV1):
    index: int
    origin: Literal["procedural", "model"]
    issues: tuple[str, ...]
    motion: float
    reused: bool


def direct(d: Direction) -> Board:
    """Deterministic beat grammar, also usable offline without a language model."""
    brief = d.brief.casefold()
    airborne = (
        any(k in brief for k in ("sky", "leap", "fly", "vault", "air"))
        or d.world == "peaks"
    )
    fracture = (
        any(k in brief for k in ("break", "fracture", "destroy", "ruin", "collapse"))
        or d.world == "ruins"
    )
    reverse = brief.startswith(d.right.name.casefold())
    a, b = (d.right.name, d.left.name) if reverse else (d.left.name, d.right.name)
    beats = []

    def add(action, camera, effect, reply, line):
        beats.append(
            Beat(
                action=action,
                camera=camera,
                effect=effect,
                lead="right" if reply != reverse else "left",
                prompt=line,
            )
        )

    add(
        "watch",
        "push",
        "none",
        False,
        f"Establish {d.environment}. {a} spots {b} across the pass. Both lower their centers of gravity.",
    )
    if airborne:
        add(
            "vault",
            "pan",
            "sparks",
            False,
            f"{a} leaps into a descending strike. {b} catches it at the last instant.",
        )
    else:
        add(
            "rush",
            "pan",
            "sparks",
            False,
            f"{a} accelerates low across the ground. {b} catches the thrust.",
        )
    add(
        "clash",
        "push",
        "sparks",
        True,
        f"{b} turns the block into a counter. Hold on crossed blades, then recoil.",
    )
    add(
        "blast",
        "still",
        "energy",
        False,
        f"{a} channels a pulse down the blade. {b} braces against the expanding wave.",
    )
    if fracture:
        add(
            "rupture",
            "pull",
            "debris",
            True,
            f"{b} redirects the pulse into the ground. The causeway fractures between them.",
        )
    ending = f"{a} and {b} lower their blades as the light recedes."
    add("truce", "pull", "none", False, ending)
    return Board(
        direction=d,
        story=f"{d.brief} {a} attacks from {'above' if airborne else 'the ground'}. {b} counters, unleashing a shockwave. {ending}",
        scenes=tuple(beats),
        template="anime-kinetic" if d.style == "anime" else "cinematic-scene",
    )
