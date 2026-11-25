"""RioVisualizer's simulation surface, on pyrio.

The Three.js front end, the desktop app and PRSH all come through here. This
module does two jobs and only two:

- translate the front end's request schema (numeric ids, ``hit_type``,
  ``num_stars``, ``override_*``) into pyrio's typed inputs, and pyrio's
  results back into the JSON the renderer reads;
- keep what is the visualizer's own: the stadium payload with its rendering
  extras, and the fielder-reach estimate it draws.

Every game rule (the hit, the live ball, character data, fielder starts and
lockouts, stat-file decoding) is pyrio's. Standard library and pyrio only: no
pygame, no network. Paths are package-relative, so the working directory
doesn't matter.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pyrio
from pyrio import (
    Ability,
    AtBatResult,
    Character,
    ChargeType,
    Hand,
    InputDirection,
    MoonshotStatus,
    PitchType,
    Position,
    Side,
    Stadium,
    SwingType,
)
from pyrio.geometry import FIELDER_LOCKOUT_FRAMES, FIELDER_START_LOCATIONS
from pyrio.sim import (
    ContactRecord,
    HitInputs,
    HitOverrides,
    HitResult,
    LiveBallEvent,
    LiveBallEventKind,
    LiveBallOutcome,
    LiveBallResult,
    play_out,
    simulate_contacts,
    simulate_hit,
)

DATA_DIR = Path(__file__).resolve().parent / "data"
# The collision meshes as extracted from the game. pyrio bundles the same files
# (it checks them by sha256); this copy is what the baked paint below indexes,
# triangle by triangle and vertex by vertex, so the renderer reads it raw.
STADIUM_DIR = DATA_DIR / "stadiums"
# Per-stadium additions merged into the stadium payload by load_stadium():
#   <name>.paint.json    where each triangle sits in the park's baked
#                        picture, web/parks/<slug>.webp (tools/bake_paint.py) -> "Paint"
#   <name>.colours.json  the colours-only look: a flat colour per out-of-play
#                        surface (tools/bake_paint.py)                 -> "Colours"
#   <name>.plan.json     the colours look's field plan: the playing field as
#                        vector shapes, web/parks/<slug>.svg (tools/trace_fields.py) -> "Plan"
#   <name>.park.json     hazards, pads and set pieces (tools/build_parks.py;
#                        pyrio bundles the same sheets for its live ball) -> "Park"
EXTRAS_DIR = DATA_DIR / "extras"
_EXTRAS = (("Paint", "paint"), ("Colours", "colours"), ("Plan", "plan"), ("Park", "park"))

DEFAULT_STADIUM = Stadium.MARIO_STADIUM.label
DEFAULT_SEEDS = (1565, 20008, 1628)
"""The RNG values a what-if hit uses when the request names none."""


# ------------------------------------------------------------------ requests
# The front end's codes for what it sends. Its pitch_type folds the charge
# type in, and its hit_type plus is_star_hit say what pyrio's SwingType says.

_PITCHES: dict[int, tuple[PitchType, ChargeType | None]] = {
    0: (PitchType.CURVE, None),
    1: (PitchType.CHARGE, ChargeType.SLIDER),
    2: (PitchType.CHARGE, ChargeType.PERFECT),
    3: (PitchType.CHANGE_UP, None),
}
_STICK = {
    "stick_up": InputDirection.UP,
    "stick_down": InputDirection.DOWN,
    "stick_left": InputDirection.LEFT,
    "stick_right": InputDirection.RIGHT,
}


def build_hit_inputs(**kwargs: Any) -> HitInputs:
    """pyrio's HitInputs from the front end's request keys. Unknown keys are ignored.

    A star swing is sent as what the player did (``is_star_hit``, the team's
    ``num_stars``, ``is_batter_captain``, the charge held); pyrio decides
    which swing the game gives for it.
    """
    pitch, charge = _PITCHES[int(kwargs.get("pitch_type", 0))]
    if kwargs.get("is_star_hit"):
        swing = SwingType.STAR
    else:
        swing = SwingType.CHARGE if kwargs.get("hit_type", 0) == 1 else SwingType.SLAP
    stick = InputDirection(0)
    for key, direction in _STICK.items():
        if kwargs.get(key):
            stick |= direction
    r1, r2, r3 = (int(kwargs.get(f"rand_{i}", DEFAULT_SEEDS[i - 1])) for i in (1, 2, 3))
    starred = bool(kwargs.get("is_starred", False))
    return HitInputs(
        batter=Character(int(kwargs.get("batter_id", 0))),
        pitcher=Character(int(kwargs.get("pitcher_id", 0))),
        pitch=pitch,
        charge=charge,
        swing=swing,
        hand=Hand(int(kwargs.get("handedness", 0))),
        stick=stick,
        batter_x=float(kwargs.get("batter_x", 0.0)),
        ball_x=float(kwargs.get("ball_x", 0.0)),
        ball_z=float(kwargs.get("ball_z", 0.0)),
        charge_up=float(kwargs.get("charge_up", 0.0)),
        charge_down=float(kwargs.get("charge_down", 0.0)),
        contact_frame=int(kwargs.get("frame", 2)),
        chem_links_on_base=int(kwargs.get("chem", 0)),
        stars=int(kwargs.get("num_stars", 4)),
        is_captain=bool(kwargs.get("is_batter_captain", False)),
        batter_is_superstar=starred,
        pitcher_is_superstar=starred,
        is_easy_batting=bool(kwargs.get("easy_batting", False)),
        stadium=_stadium(kwargs.get("stadium")) or Stadium.MARIO_STADIUM,
        seeds=(r1, r2, r3),
        overrides=HitOverrides(
            vertical_zone=kwargs.get("override_vertical_range"),
            vertical_angle_raw=kwargs.get("override_vertical_angle"),
            horizontal_angle_raw=kwargs.get("override_horizontal_angle"),
            power=kwargs.get("override_power"),
        ),
    )


def simulate_kwargs(**kwargs: Any) -> HitResult:
    """One what-if hit from the front end's request keys. Raises ValueError on a miss."""
    return simulate_hit(build_hit_inputs(**kwargs))


def _stadium(name: object) -> Stadium | None:
    if not name:
        return None
    try:
        return Stadium(str(name))
    except pyrio.UnknownCodeError:
        return None


# ------------------------------------------------------------------ responses


def hit_details(result: HitResult) -> dict[str, Any]:
    """A HitResult as the details panel shows it."""
    return {
        "Contact": {
            "Zone": result.contact_type.label,
            "Quality": result.contact_quality,
            "Absolute": result.contact_absolute,
        },
        "Ball": {
            "HorizontalAngle": result.horizontal_angle_raw,
            "VerticalAngle": result.vertical_angle_raw,
            "HorizontalAngleDeg": result.horizontal_angle_deg,
            "VerticalAngleDeg": result.vertical_angle_deg,
            "Power": result.power,
            "Velocity": list(result.velocity_per_frame),
            "Acceleration": list(result.acceleration_per_frame),
            "BallEnergy": result.ball_energy,
            "StarSwing": None if result.star_swing is None else result.star_swing.label,
            "Moonshot": result.moonshot.label,
        },
        "Flight": {
            "Frames": result.hang_frames,
            "Landing": list(result.landing),
            "Distance": result.distance,
        },
    }


def trajectory_points(result: HitResult) -> list[list[float]]:
    return [list(p) for p in result.trajectory]


def _path(result: HitResult, **extra: Any) -> dict[str, Any]:
    points = trajectory_points(result)
    return {
        "points": points,
        "final": points[-1],
        "max_height_point": list(max(result.trajectory, key=lambda p: p[1])),
        **extra,
    }


# The renderer and hazards.js read the live ball's events in the dict shape
# RioVisualizer's physics.py wrote before pyrio took it over.
_EVENT_KEYS = {
    "surface": "surface",
    "hazard": "hazard",
    "result": "result",
    "block": "variant",
    "label": "label",
    "fall_speed": "fall",
    "heading_deg": "heading",
    "spin": "spin",
    "is_star_plant": "star",
}


def _event_json(event: LiveBallEvent) -> dict[str, Any]:
    out: dict[str, Any] = {
        "frame": event.frame,
        "type": event.outcome.value if event.outcome else event.kind.value,
        "pos": list(event.location),
    }
    for name, key in _EVENT_KEYS.items():
        if (value := getattr(event, name)) is not None:
            out[key] = value
    if event.hazard_kind is not None:
        out["what"] = event.hazard_kind.value
    if event.is_assumed:
        out["assumed"] = True
    if event.is_approximate:
        out["approx"] = True
    return out


def _apply_live_ball(path: dict[str, Any], played: LiveBallResult) -> None:
    """Extend a path with the ball's life after the flight.

    ``points`` then runs from contact to the end of the play; ``land_frame``
    is the first ground contact (None if the ball never came down); ``events``
    are the live ball's, and ``outcome`` how it settled. ``final`` keeps the
    flight's projected landing on a home run, so the distance shown is the
    carry, and ``mark`` is where the ball left the park; for anything else
    ``final`` is where the park says the ball came down.
    """
    path["points"] = [list(p) for p in played.trajectory]
    path["land_frame"] = played.land_frame
    path["events"] = [_event_json(e) for e in played.events]
    path["outcome"] = played.outcome.value
    land = next((e for e in played.events if e.kind is LiveBallEventKind.LAND), None)
    last = played.events[-1] if played.events else None
    if played.outcome is LiveBallOutcome.HOME_RUN and last is not None:
        path["mark"] = list(last.location)
    elif land is not None:
        path["final"] = list(land.location)
    elif last is not None:
        path["final"] = list(last.location)


def _live_options(body: dict[str, Any]) -> dict[str, Any]:
    return {
        "seed": body.get("hazard_seed"),
        "hazards": body.get("hazards", True) is not False,
        "mystery_blocks": body.get("mystery_blocks"),
        "star_plants": body.get("star_plants"),
    }


# ------------------------------------------------------------------ what-if hits


def compute_paths(body: dict[str, Any], out: dict[str, Any]) -> None:
    """The hit once per vertical zone, or once with a zone forced or left to the game.

    With a ``stadium`` named, each is played out there (``live_ball: false``
    stops at the first landing instead).
    """
    try:
        inputs = build_hit_inputs(**body)
    except (KeyError, ValueError, TypeError) as e:
        out["errors"].append(f"inputs: {e}")
        return
    if body.get("override_vertical_range") is not None or body.get("show_one_hit"):
        zones = [inputs.overrides.vertical_zone]
    else:
        zones = list(range(5))
    live = _stadium(body.get("stadium")) is not None and body.get("live_ball", True) is not False
    for zone in zones:
        overrides = replace(inputs.overrides, vertical_zone=zone)
        try:
            hit = simulate_hit(replace(inputs, overrides=overrides))
        except ValueError as e:
            out["errors"].append(f"vertical range {zone}: {e}")
            continue
        path = _path(hit, vertical_range=zone)
        if live:
            try:
                _apply_live_ball(path, play_out(hit, **_live_options(body)))
                path["hr"] = path["outcome"] == LiveBallOutcome.HOME_RUN.value
            except Exception as e:  # noqa: BLE001 - one bad path mustn't sink the response
                out["errors"].append(f"live ball (vertical range {zone}): {e!r}")
        out["paths"].append(path)
        if out["details"] is None:
            out["details"] = hit_details(hit)


def compute_random_hits(body: dict[str, Any], out: dict[str, Any]) -> None:
    """Where the hit lands over ``generate_random_hits`` random RNG draws (deduplicated)."""
    n = body.get("generate_random_hits", 0)
    if not isinstance(n, int) or n <= 0:
        return
    try:
        inputs = build_hit_inputs(**body)
    except (KeyError, ValueError, TypeError):
        return
    draw = random.Random()
    seen: set[tuple[float, float, float]] = set()
    for _ in range(n):
        r1, r2, r3 = (int(body.get(f"rand_{i}", draw.randrange(1 << 15))) for i in (1, 2, 3))
        try:
            hit = simulate_hit(replace(inputs, seeds=(r1, r2, r3)))
        except ValueError:
            continue
        if hit.landing not in seen:
            seen.add(hit.landing)
            out["random_points"].append(list(hit.landing))


def batter_boxes(character: Character, batter_x: float, hand: Hand) -> dict[str, Any]:
    """The batter's hit-by-pitch box and the bat's reach, as boxes to draw.

    From pyrio's character attributes: the hit-by-pitch box placed at the
    batter's offset from the bat, and the bat's reach either side of
    ``batter_x``. Mirrored for a left-handed batter.
    """
    a = character.attributes
    near, far = a.hit_by_pitch_plate_side, -a.hit_by_pitch_far_side
    offset_x, offset_z = a.bat_offset
    reach = a.bat_reach
    if hand is Hand.LEFT:
        batter_x, offset_x, near, far = -batter_x, -offset_x, -near, -far
        reach = (-reach[0], -reach[1])
    height, lift = 2.0, 0.001
    depth = a.hit_by_pitch_depth
    return {
        "name": character.label,
        "boxes": [
            {
                "center": [batter_x + offset_x + p / 2, lift + height / 2, offset_z + depth / 2],
                "size": [abs(p), height, abs(depth)],
            }
            for p in (near, far)
        ],
        "bat_boxes": [
            {"center": [batter_x + p / 2, 1, 0], "size": [abs(p), 0.1, 0.1]} for p in reach
        ],
        "label_pos": [batter_x + offset_x, lift, offset_z],
    }


def compute_batter(body: dict[str, Any], out: dict[str, Any]) -> None:
    out["batter"] = batter_boxes(
        Character(int(body.get("batter_id", 0))),
        float(body.get("batter_x", 0.0)),
        Hand(int(body.get("handedness", 0))),
    )


# The fielder-reach estimate is the visualizer's model, not the game's: the
# jogging speed, dive range, start and lockout are the game's (from pyrio),
# the sprint and sliding-catch factors and the dive window are estimates.
_SPRINT = 1.4
_SLIDING_CATCH_BONUS = 1.2
_DIVE_FRAMES = 45
_SLIDING_DIVE_FRAMES = 60
_LINE_DRIVE_HEIGHT = 2.5
_LINE_DRIVE_HEIGHT_DK = 2.78
_OUTFIELD = (Position.LEFT_FIELD, Position.CENTER_FIELD, Position.RIGHT_FIELD)


def fielder_reach(
    character: Character, position: Position, hangtime: int, dive_type: str = "popfly"
) -> dict[str, Any]:
    """How far a fielder can get to in ``hangtime`` frames, running and diving.

    The radii are half the distances, as the visualizer has always drawn them.
    """
    a = character.attributes
    sliding = Ability.SLIDING_CATCH in a.abilities
    dive_frames = _SLIDING_DIVE_FRAMES if sliding else _DIVE_FRAMES
    per_frame = a.jogging_speed * _SPRINT
    control = max(hangtime - FIELDER_LOCKOUT_FRAMES[position], 0)
    running = control * per_frame
    diving = (
        max(control - dive_frames, 0) * per_frame
        + a.dive_range
        + min(control, dive_frames) * per_frame * (_SLIDING_CATCH_BONUS if sliding else 1.0)
    )
    if dive_type == "linedrive" and position not in _OUTFIELD:
        height = _LINE_DRIVE_HEIGHT_DK if character is Character.DK else _LINE_DRIVE_HEIGHT
    else:
        height = 0.01
    x, _, z = FIELDER_START_LOCATIONS[position]
    return {
        "position": position.id,
        "position_name": position.label,
        "name": character.label,
        "coords": [x, 0.5, z],
        "running_radius": running / 2,
        "dive_radius": diving / 2,
        "line_height": height,
    }


def compute_fielders(body: dict[str, Any], out: dict[str, Any]) -> None:
    positions = body.get("choose_fielder")
    if positions is None:
        return
    if isinstance(positions, int):
        positions = [positions]
    character = Character(int(body.get("fielder_id", 0)))
    for position in positions:
        try:
            out["fielders"].append(
                fielder_reach(
                    character,
                    Position(int(position)),
                    int(body.get("hangtime", 100)),
                    body.get("dive_type", "popfly"),
                )
            )
        except (KeyError, ValueError, TypeError) as e:
            out["errors"].append(f"fielder {position}: {e}")


def _empty_response(**extra: Any) -> dict[str, Any]:
    return {
        "paths": [],
        "random_points": [],
        "fielders": [],
        "batter": None,
        "details": None,
        "errors": [],
        **extra,
    }


def simulate(body: dict[str, Any]) -> dict[str, Any]:
    """One request body to the front end's contract.

    Returns ``{paths, random_points, fielders, batter, details, errors}``.
    Never raises for one component's failure; those are collected in ``errors``.
    """
    out = _empty_response()
    compute_paths(body, out)
    compute_random_hits(body, out)
    try:
        compute_batter(body, out)
    except (KeyError, ValueError, TypeError) as e:
        out["errors"].append(f"batter: {e}")
    compute_fielders(body, out)
    return out


# ------------------------------------------------------------------ stat files
# A stat file is read once with pyrio.read_game, and each contact simulated
# once from its recorded RNG. Replays are those contacts played out to how the
# stat file says the play ended: a catch, a fielder picking it up, the stands.


@dataclass(frozen=True)
class LoadedGame:
    """A stat file, read, with every contact the engine can replay."""

    game: pyrio.Game
    contacts: dict[int, ContactRecord]
    """Keyed by event number."""


def parse_stat(stat_json: dict[str, Any]) -> LoadedGame:
    """Read a stat file (encoded or decoded, any client version)."""
    game = pyrio.read_game(stat_json)
    return LoadedGame(game=game, contacts={c.event_number: c for c in simulate_contacts(game)})


_HITS = {
    "single": AtBatResult.SINGLE,
    "double": AtBatResult.DOUBLE,
    "triple": AtBatResult.TRIPLE,
    "homerun": AtBatResult.HOME_RUN,
}
_CAUGHT = (AtBatResult.CAUGHT, AtBatResult.CAUGHT_LINE_DRIVE)
_RESULT_FILTERS = ("hit", *_HITS, "out", "caught", "five_star_dinger", "star_pitch")


def _matches_result(record: ContactRecord, result: str) -> bool:
    if result == "hit":
        return record.is_hit
    if result in _HITS:
        return record.result is _HITS[result]
    if result == "out":
        return record.result.is_out
    if result == "caught":
        return record.result in _CAUGHT
    if result == "five_star_dinger":
        return record.contact.moonshot is MoonshotStatus.MOONSHOT
    if result == "star_pitch":
        return record.event.pitch is not None and record.event.pitch.is_star
    return True


def stat_summary(loaded: LoadedGame) -> dict[str, Any]:
    """The game, and the option lists a filter UI needs."""
    game = loaded.game
    return {
        "stadium": game.stadium.label,
        "stadium_raw": game.stadium.label,
        "away": game.away.player,
        "home": game.home.player,
        "score": [game.away.score, game.home.score],
        "innings": game.innings_played,
        "batters": sorted({c.batter.label for c in loaded.contacts.values()}),
        "result_filters": list(_RESULT_FILTERS),
    }


def _event_summary(record: ContactRecord) -> dict[str, Any]:
    event = record.event
    return {
        "event_num": event.number,
        "inning": event.state.inning,
        "half": "Top" if event.state.batting_side is Side.AWAY else "Bot",
        "batter": event.batter.label,
        "pitcher": event.pitcher.label,
        "result": event.result.label,
        "rbi": event.rbi,
        "swing": record.swing.label,
    }


def _matching(loaded: LoadedGame, filters: dict[str, Any] | None) -> list[ContactRecord]:
    """The replayable contacts matching ``filters``: result, inning, half (0/1), batter."""
    filters = filters or {}
    result = filters.get("result")
    inning = filters.get("inning")
    half = filters.get("half")
    batter = filters.get("batter")
    side = None if half is None else (Side.AWAY if int(half) == 0 else Side.HOME)
    return [
        c
        for c in loaded.contacts.values()
        if (not result or _matches_result(c, result))
        and (not inning or c.inning == int(inning))
        and (side is None or c.batting_side is side)
        and (not batter or c.batter.label == batter)
    ]


def list_stat_events(
    loaded: LoadedGame, filters: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """The replayable contacts matching ``filters``, summarised for a list. Simulates nothing."""
    return [_event_summary(c) for c in _matching(loaded, filters)]


def _replay_path(record: ContactRecord, out: dict[str, Any], **extra: Any) -> dict[str, Any]:
    path = _path(record.hit, vertical_range=None, **extra)
    try:
        _apply_live_ball(path, record.play_out())
        if path["outcome"] != LiveBallOutcome.CAUGHT.value:
            path["hr"] = record.result is AtBatResult.HOME_RUN
    except Exception as e:  # noqa: BLE001 - one bad path mustn't sink the response
        out["errors"].append(f"live ball (event {record.event_number}): {e!r}")
    return path


def _replay_batter(record: ContactRecord) -> dict[str, Any]:
    inputs = record.hit.inputs
    return batter_boxes(inputs.batter, inputs.batter_x, inputs.hand)


def simulate_stat_event(loaded: LoadedGame, event_num: int) -> dict[str, Any]:
    """Replay one stat-file contact, in the same shape as ``simulate()``."""
    out = _empty_response(stadium=loaded.game.stadium.label, meta=None)
    record = loaded.contacts.get(int(event_num))
    if record is None:
        out["errors"].append(f"event {event_num}: no contact the engine can replay")
        return out
    out["paths"].append(_replay_path(record, out))
    out["details"] = hit_details(record.hit)
    out["batter"] = _replay_batter(record)
    out["meta"] = _event_summary(record)
    return out


def simulate_stat_events(
    loaded: LoadedGame, filters: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Replay every contact matching ``filters`` together, one labelled path each."""
    out = _empty_response(stadium=loaded.game.stadium.label, meta=None)
    matched = _matching(loaded, filters)
    for record in matched:
        out["paths"].append(_replay_path(record, out, label=f"{record.batter} · {record.result}"))
    # Pinned to one batter: draw a representative batter box.
    if (filters or {}).get("batter") and matched:
        out["batter"] = _replay_batter(matched[0])
    out["meta"] = {"matched": len(out["paths"]), "filters": filters or {}}
    return out


# ------------------------------------------------------------------ reference data


def list_stadiums() -> list[str]:
    return sorted(s.label for s in Stadium if (STADIUM_DIR / f"{s.label}.json").is_file())


def load_stadium(name: str) -> dict[str, Any] | None:
    """A stadium's collision mesh plus its rendering extras, or None if the name is unknown."""
    stadium = _stadium(name)
    if stadium is None or stadium.label not in list_stadiums():
        return None
    payload: dict[str, Any] = json.loads((STADIUM_DIR / f"{stadium.label}.json").read_text())
    for key, suffix in _EXTRAS:
        extra = EXTRAS_DIR / f"{stadium.label}.{suffix}.json"
        if extra.is_file():
            payload[key] = json.loads(extra.read_text())
    return payload


def list_characters() -> list[dict[str, Any]]:
    return [{"id": c.id, "name": c.label} for c in sorted(Character)]
