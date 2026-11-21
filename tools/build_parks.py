#!/usr/bin/env python3
"""Write each park's hazard sheet: rio_visualizer/data/extras/<Stadium>.park.json.

A park sheet lists what stands on the field besides the field itself: Thwomps,
Chain Chomps, Piranha Plants, blocks, star pads, cannons, panels. For each one
it records where the game puts it, the collision triangles the ball is tested
against, and the constants its behaviour uses. The Python ball physics
(rio_visualizer/physics.py) and the web renderer (web/hazards.js) both read it,
so they cannot disagree about where a hazard is.

Sources:
  placements.json        game.rel placement tables, read with MSSB-Editor's
                         zzzzdat.placement (positions come out as x, -y, -z)
  hazard_collision.json  the prop packs' own collision sections (entries 22-27):
                         object-local triangles, Y down, with the collision-type
                         tag per triangle that decides how the ball rebounds
  <ref-dir>              the editor's model exports (e<entry>/*.glb, see
                         tools/bake_paint.py), for outlines that are neither
                         placed props nor collision: Bowser Castle's lava pools
  everything else        constants from the mssb-dtk decompilation, cited inline

    python tools/build_parks.py <placements.json> <hazard_collision.json> <ref-dir>
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "rio_visualizer" / "data" / "extras"

# ballBounceConstants[stadium] (gameplay_tables.c:57): vertical kept on the first
# bounce / later ground frames, horizontal kept on the first bounce / later
# bounces, horizontal kept per ground frame while rolling.
BOUNCE = {
    "Mario Stadium": [0.44, 0.90, 0.66, 0.85, 0.999],
    "Bowser Castle": [0.46, 0.90, 0.70, 0.87, 0.999],
    "Wario Palace": [0.40, 0.90, 0.60, 0.85, 0.990],
    "Yoshi Park": [0.45, 0.90, 0.64, 0.85, 0.995],
    "Peach Garden": [0.45, 0.90, 0.67, 0.85, 0.996],
    "DK Jungle": [0.44, 0.90, 0.65, 0.85, 0.996],
    "Toy Field": [0.70, 0.90, 0.99, 0.90, 0.983],
}
STADIUM_ID = {"Mario Stadium": 0, "Bowser Castle": 1, "Wario Palace": 2, "Yoshi Park": 3,
              "Peach Garden": 4, "DK Jungle": 5, "Toy Field": 6}
EDITOR_NAME = {"Peach Garden": "Peach's Garden"}


def game_pos(p):
    """Editor viewer space (x, -y, -z) -> ball space (x, y up, z)."""
    return [round(p["pos"][0], 4), round(p["pos"][1], 4), round(-p["pos"][2], 4)]


def yaw(p):
    """The table's Y rotation in degrees (the editor negates it for its viewer)."""
    return round(-p["rot"] % 360, 3)


def mesh(coll, park, section):
    m = coll[park][str(section)]
    return {"tris": m["tris"], "tags": m["tags"]}


def model_triangles(ref_dir, entry, material_prefix):
    """Triangles of a stadium model's draws whose material name starts with
    `material_prefix`, one list of [x, y, z] * 3 per draw, in ball space."""
    import numpy as np
    from bake_paint import accessor, load_glb
    out = []
    for glb in sorted((Path(ref_dir) / f"e{entry}").glob("*.glb")):
        gltf, blob = load_glb(glb)
        for m in gltf["meshes"]:
            for prim in m["primitives"]:
                if not gltf["materials"][prim["material"]]["name"].startswith(material_prefix):
                    continue
                pos = accessor(gltf, blob, prim["attributes"]["POSITION"]) * np.array([1.0, 1.0, -1.0])
                idx = accessor(gltf, blob, prim["indices"]).reshape(-1).astype(int)
                out.append(pos[idx].reshape(-1, 3, 3))
    return out


def build(name, place, coll, ref_dir):
    inst = place[EDITOR_NAME.get(name, name)]
    sheet = {
        "id": STADIUM_ID[name],
        "physics": {
            "bounce": BOUNCE[name],
            # lbl_3_data_4428: speed kept off a wall
            "wall": 0.75 if name == "Toy Field" else 0.3,
            # lbl_3_data_45F4: the ball's resting height above a surface
            "groundY": 0.35 if name == "Toy Field" else 0.15,
            # liveBallHitPhysics: the undamped floor under the mesh on stadiums 0, 2, 3, 4, 5
            "floorClamp": name not in ("Bowser Castle", "Toy Field"),
        },
        "meshes": {},
        "hazards": [],
    }
    H = sheet["hazards"].append
    M = sheet["meshes"]

    if name == "Mario Stadium":
        for i, p in enumerate(inst.get("7", [])):
            H({"id": f"palm-{i}", "kind": "palm", "pos": game_pos(p), "yaw": yaw(p), "scale": p["scale"][0]})

    elif name == "Bowser Castle":
        M["thwomp"] = mesh(coll, name, 13)        # sides 0x23 (out of play), base 0x20 (wall)
        M["starWall"] = mesh(coll, name, 14)      # 0x22: bounces like ground
        M["starGround"] = mesh(coll, name, 15)
        for i, p in enumerate(inst["6"]):
            # thwomp_slamControl (sta_c1.c:1984): perched 18 up, drops to 5 up
            H({"id": f"thwomp-{i}", "kind": "thwomp", "pos": game_pos(p), "yaw": yaw(p), "mesh": "thwomp",
               "slam": {"rise": 2.5, "riseFrames": 10, "fallSpeeds": [1, 3, 5], "floorY": 5, "holdFrames": 42,
                        "returnSpeed": 0.2, "triggerDist": 23, "triggerHeight": 21, "triggerHalfWidth": 25}})
        for i, p in enumerate(inst["10"]):
            H({"id": f"star-wall-{i}", "kind": "starPad", "pos": game_pos(p), "yaw": yaw(p), "mesh": "starWall", "upright": True})
        for i, p in enumerate(inst["12"]):
            pos = game_pos(p)
            pos[1] = 0.002  # the game forces ground pads to y = 0.002 for collision
            H({"id": f"star-ground-{i}", "kind": "starPad", "pos": pos, "yaw": yaw(p), "mesh": "starGround"})
        # The three grated lava pools the fireballs rise from. They are solid
        # floor to the ball (plain field collision); their outlines are the
        # park model's own grate polygons (texture 72), as flat [x, z] triangles.
        pools = sorted(model_triangles(ref_dir, 11, "tex72_decal"), key=lambda t: t[:, :, 0].mean())
        for i, tris in enumerate(pools):
            H({"id": f"lava-pool-{i}", "kind": "lavaPool", "y": round(float(tris[:, :, 1].mean()), 3),
               "tris": [round(float(v), 3) for t in tris for p in t for v in (p[0], p[2])]})
        # BowserStadFireSpawners (sta_c1.c:427): x, z, launch heading base and spread (deg)
        for i, (x, z, base, spread) in enumerate([(-48, 25, 295, 1), (-43, 56, 315, 90), (-10, 77, 180, 90),
                                                  (10, 77, 270, 90), (45, 23, 245, 1), (43, 56, 135, 90)]):
            # flameControl (sta_c1.c:1687): idle rng(240)+1 frames, launch at vy 0.37, gravity 0.0044
            H({"id": f"fire-{i}", "kind": "fireGrate", "pos": [x, -5.5, z], "angleBase": base, "angleSpread": spread,
               "speeds": [0.06, 0.07, 0.08], "launchVy": 0.37, "gravity": 0.0044, "maxIdle": 240, "radius": 2.6})

    elif name == "Wario Palace":
        M["chomp"] = mesh(coll, name, 27)         # 0x30: half speed kept
        M["sandStar"] = mesh(coll, name, 28)      # 0x32: bounces like ground
        for i, sec in enumerate(("2", "4")):
            p = inst[sec][0]
            pos = game_pos(p)
            # chompPlacementConfig (sta_c2.c): staked 5 m outside its spawn
            H({"id": f"chomp-{i}", "kind": "chomp", "pos": pos, "yaw": yaw(p), "mesh": "chomp",
               "stake": [60.0 if pos[0] > 0 else -60.0, 0, pos[2]],
               "bite": {"radius": 4.5, "centerY": 4.5, "push": 0.3},
               "lunge": {"speed": 0.26, "near": 12.5, "far": 21.25, "maxChain": 14.25, "hopVy": 0.3, "gravity": 0.04}})
        # TornadoPlacementConfig (sta_c2.c:175): fixed, bobbing +-0.5; exit heading ranges per spin direction
        for i, (x, a, b) in enumerate([(28.5, [-60, 45], [60, 10]), (-28.5, [-60, -10], [60, -45])]):
            H({"id": f"tornado-{i}", "kind": "tornado", "pos": [x, 7.0, 37.5], "radius": 5.0,
               "minY": 5.5, "maxY": 10.0, "spin": 4.0, "exitCW": a, "exitCCW": b, "bob": 0.5})
        for i, sec in enumerate(("20", "22", "24")):
            H({"id": f"sand-star-{i}", "kind": "starPad", "pos": game_pos(inst[sec][0]), "yaw": 0, "mesh": "sandStar", "sand": True})
        for i, p in enumerate(inst["17"]):
            H({"id": f"palm-{i}", "kind": "palm", "pos": game_pos(p), "yaw": yaw(p), "scale": p["scale"][1]})

    elif name == "Yoshi Park":
        M["starPlant"] = mesh(coll, name, 7)      # the 30% "star" plant only
        # parkPlantData (sta_c3.c:131): spit heading = base + rng(range) degrees
        spit = {(-18, 52): (0, 360), (-35, 35): (315, 180), (35, 35): (225, 180), (18, 52): (0, 360),
                (34, 78): (0, 360), (-34, 78): (0, 360)}
        for i, p in enumerate(inst["2"]):
            pos = game_pos(p)
            base, rng = spit[(round(pos[0]), round(pos[2]))]
            H({"id": f"plant-{i}", "kind": "piranha", "pos": pos, "spitBase": base, "spitRange": rng,
               "popDist": 12.5, "popMaxY": 11.0, "popFrames": 20, "scale": 1.2857, "catchRadius": 2.2,
               "spitSpeed": 0.1, "spitFrame": 20, "turnFrames": 60, "starChance": 0.3})
        # The windmill behind the outfield. Its tower is in the collision data;
        # the sails are a separate model (pack section 5) that no table places:
        # four tapered canvas sails on a hub at the front of the tower, on an
        # axle that tips a little upward. Scenery only - the ball never reaches it.
        # (A second, identical windmill stands 74 m further round at x -124.7,
        # outside the collision data, so it is not drawn.)
        H({"id": "windmill", "kind": "windmill", "pos": [-50.64, 22.68, 111.54], "axis": [0.0, -0.09, 1.0],
           "radius": 14.6, "inner": 2.9, "width": [3.9, 5.9], "pitch": 9.0, "turn": 0.5})

    elif name == "Peach Garden":
        M["brick"] = mesh(coll, name, 18)         # 0x10 sides (0.1), 0x13 (0.2)
        M["used"] = mesh(coll, name, 19)          # 0x11 sides (0.4), 0x14 (0.5)
        M["note"] = mesh(coll, name, 20)          # 0x12 sides (0.7), 0x15 (1.0)
        # blocks (sta_c4.c:273). A "?" block and a brick both roll rand() % 3 at
        # stadium load to decide what they really are (brick / used / note).
        for sec, kind in (("9", "mystery"), ("7", "note"), ("4", "used"), ("2", "brick")):
            for i, p in enumerate(inst[sec]):
                H({"id": f"{kind}-{i}", "kind": "block", "type": kind, "pos": game_pos(p), "yaw": yaw(p),
                   "mesh": kind if kind in ("note", "used") else None, "hidden": kind in ("mystery", "brick")})
        H({"id": "fountain", "kind": "fountain", "pos": [0, 0, 60], "radius": 7.7})
        # The clipped hedges on the lawns (stadium model; no collision, the ball
        # passes over them): centre x and z, heading of the long side in degrees
        # from +x toward +z, and length. Each is 3.2 m thick and 1.6 m tall,
        # and the other side of the garden mirrors it.
        for i, (x, z, heading, length) in enumerate(((-47.78, 38.56, 134.7, 27.4), (-22.64, 45.41, 44.2, 22.3),
                                                     (-38.5, 72.05, 90.0, 27.3), (-20.9, 65.5, 0.0, 14.8))):
            for side, sx, turn in (("l", x, heading), ("r", -x, 180.0 - heading)):
                H({"id": f"hedge-{i}{side}", "kind": "hedge", "pos": [sx, 0.0, z], "heading": turn,
                   "size": [length, 3.2, 1.6]})

    elif name == "DK Jungle":
        # The foul poles are beanstalks: a thin stem 37 m tall with a whorl of
        # big leaves every few metres (stadium model). The collision has a
        # plain post there, which the theme leaves undrawn.
        for side, x in (("l", -52.1), ("r", 52.3)):
            H({"id": f"vine-{side}", "kind": "vine", "pos": [x, 0.0, 53.5], "height": 37.0,
               "leaves": [7.5, 17.5, 27.5, 32.5]})
        M["barrel"] = mesh(coll, name, 20)        # 0x60: half speed kept
        M["klaptrap"] = mesh(coll, name, 22)      # 0x61: half speed kept
        for i, p in enumerate(inst["8"]):
            # handleBarrelFiring (sta_c5.c:1001): target clamped to 52-68 m from home
            H({"id": f"cannon-{i}", "kind": "cannon", "pos": game_pos(p), "yaw": yaw(p),
               "barrel": {"startY": 16.5, "vy": 0.7, "gravity": 0.044, "bounce": 0.5, "tStep": 0.0042,
                          "minDist": 52, "maxDist": 68, "sideX": 80}})
        for i, p in enumerate(inst["10"]):
            H({"id": f"klaptrap-{i}", "kind": "klaptrap", "pos": game_pos(p), "mesh": "klaptrap",
               "roam": 0.08, "chase": 0.12})

    elif name == "Toy Field":
        M["panel"] = mesh(coll, name, 74)         # 0x71-0x78 (+0x80): reads as the terrain under the ball
        # Toy Field's panels (sta_c6.c). A panel is two models: the word, and a
        # shared plate whose centre the game tints every frame from
        # ToyFieldData.colors[type] (:173) - dim while another panel is lit,
        # the base colour at rest, bright when hit. The colours live in
        # game.rel, not in the models, so no export carries them.
        #   type  0 COIN, 1 10 COIN, 2 ?, 3 OUT, 4 HIT, 5 2B HIT, 6 3B HIT, 7 HR
        words = ["COIN", "10\nCOIN", "?", "OUT", "HIT", "2B\nHIT", "3B\nHIT", "HR"]
        tints = [("#054800", "#0db400", "#12fa00"), ("#054800", "#0db400", "#12fa00"),
                 ("#585858", "#c8c8c8", "#ffffff"), ("#08206c", "#0c38c8", "#0f47ff"),
                 ("#5e0000", "#dc0000", "#ff1919"), ("#5e1b00", "#dc3e00", "#ff4c05"),
                 ("#5a3b00", "#dc9100", "#ffb119"), ("#464500", "#d2d000", "#fffc19")]
        colors = lambda t: dict(zip(("miss", "base", "hit"), tints[t]))
        # The eight round buttons on the infield and outfield grass: layouts[0], the
        # two-team layout (the default layout is the same; the three-team one
        # swaps HIT for ? and ? for 2B HIT). Placed from the game.rel table.
        for sec, t in (("10", 4), ("6", 2), ("2", 0), ("12", 5)):
            for i, p in enumerate(inst[sec]):
                H({"id": f"panel-{t}-{i}", "kind": "panel", "label": words[t], "pos": game_pos(p), "yaw": yaw(p),
                   "radius": 9.0, "inner": 8.2, "keep": 0.3, "colors": colors(t)})
        # The seven long plates at the foot of the outfield wall
        # (lbl_3_data_19644 / _19698, types homeTypes[0] - 8): 3B, 2B, ?, HR, ?, 2B, 3B.
        # Each is a wedge (pack section 57): its tinted centre is 10.125 m to
        # either side at the wall edge, 7.98 m at the near edge and 6.09 m deep
        # either way, inside a 0.8 m metal rim. Turned 20 degrees apart, the
        # rims meet edge to edge without overlapping.
        foot = [(48.443, 66.104, 60), (35.956, 80.987, 40), (19.132, 90.701, 20), (0.0, 94.074, 0),
                (-19.132, 90.701, -20), (-35.956, 80.987, -40), (-48.443, 66.104, -60)]
        for i, ((x, z, rot), t) in enumerate(zip(foot, (6, 5, 2, 7, 2, 5, 6))):
            H({"id": f"foot-{i}", "kind": "panel", "label": words[t], "pos": [x, -0.1, z], "yaw": rot % 360,
               "wedge": [10.125, 7.98, 6.09], "rim": 0.8, "keep": 0.3, "colors": colors(t)})
        # The seven boards of the outfield wall, one letter of HOMERUN each
        # (lbl_3_data_196BC / _19710): a 9.4 x 9.5 m board with the letter on its face.
        wall = [(-54.758, 69.75, -60), (-40.643, 86.573, -40), (-21.625, 97.552, -20), (0.0, 101.366, 0),
                (21.625, 97.552, 20), (40.643, 86.573, 40), (54.758, 69.75, 60)]
        for (x, z, rot), letter in zip(wall, "HOMERUN"):
            H({"id": f"wall-{letter}-{int(x)}", "kind": "wallPanel", "letter": letter, "pos": [x, 0.0, z],
               "yaw": rot % 360, "size": [9.4, 9.5]})

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{name}.park.json"
    out.write_text(json.dumps(sheet, separators=(",", ":")) + "\n")
    print(f"{name}: {len(sheet['hazards'])} objects, {len(sheet['meshes'])} meshes -> {out.relative_to(ROOT)}")


def main():
    if len(sys.argv) != 4:
        print(__doc__)
        return 2
    place = json.loads(Path(sys.argv[1]).read_text())
    coll = json.loads(Path(sys.argv[2]).read_text())
    for name in STADIUM_ID:
        build(name, place, coll, sys.argv[3])
    return 0


if __name__ == "__main__":
    sys.exit(main())
