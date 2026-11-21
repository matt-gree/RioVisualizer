"""Live-ball physics after contact -- now maintained in pyrio.

This module used to hold the implementation. It was ported into pyrio as
``pyrio.live_ball`` (pyrio commit 6f8bfcd), verified against this file at an
exact bar -- same outcome, same land frame, same trajectory point for point,
same events, across every stadium and every event type the hazards raise.
Keeping two copies would mean two things to fix every time the decomp teaches
us something, so this makes pyrio the one place the physics lives.

Nothing about how this is used changes: ``physics.continue_ball(stadium, ...)``
still takes a payload from ``api.load_stadium()``, and api.py needs no edit.
The visualizer keeps its own loader, because its payload carries the rendering
extras (Paint, Colours, Plan) that pyrio has no use for; only the physics moved.

pyrio's ``tools/check_live_ball_parity.py`` re-runs the comparison against this
file's implementation whenever either side changes.
"""
try:
    from pyrio.live_ball import (  # noqa: F401
        BACK_WALL, CHOMP_AREA, DIRT, DRAG, FIRST_BASE_Z, GRASS, GRAVITY,
        GROUND_KINDS, HALF_KEEP, HAZARD_CLASSES, HR_MARKER, IN_AIR, KNOCK_KEEP,
        LANDED, MIN_HAZARD_SPEED, OVER_WALL_FRAMES, PIT, PIT_WALL,
        ROLL_MIN_CONTACTS, ROLL_VY, ROUGH, STRUCTURE, SURFACE_NAMES,
        SURFACE_OFFSET, WALL, WATER,
        Ball, Block, Chomp, Hazard, LiveBall, Panel, Piranha, StarPad, Thwomp,
        Tornado, TriangleSet,
        continue_ball, placed_triangles, stadium_triangles,
    )
except ImportError as exc:  # pragma: no cover - setup problems only
    import importlib.util

    _missing = getattr(exc, "name", None)
    if _missing and _missing.split(".")[0] != "pyrio":
        # A pyrio dependency, not pyrio itself. live_ball is standard library
        # only, but importing it runs pyrio/__init__.py, which pulls in the web
        # client -- so pyrio's own requirements have to be installed.
        raise ImportError(
            f"rio_visualizer.physics re-exports pyrio.live_ball, and importing "
            f"pyrio needs {_missing!r}, which is not installed. Install pyrio's "
            f"requirements (requirements.txt already includes them):\n"
            f"    pip install -r requirements.txt"
        ) from exc
    if importlib.util.find_spec("pyrio") is None:
        raise ImportError(
            "rio_visualizer.physics re-exports pyrio.live_ball, and pyrio is "
            "not importable at all. Fetch the submodule:\n"
            "    git submodule update --init"
        ) from exc
    raise ImportError(
        "rio_visualizer.physics re-exports pyrio.live_ball, which this "
        "checkout's pyrio does not have. Point the submodule at a commit that "
        "includes it (v1.0.0-prep or later):\n"
        "    git -C pyrio fetch && git -C pyrio checkout origin/v1.0.0-prep\n"
        "The physics itself did not change -- see this file's history for the "
        "implementation that moved."
    ) from exc
