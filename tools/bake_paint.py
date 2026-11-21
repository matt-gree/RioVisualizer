#!/usr/bin/env python3
"""Paint a park's collision mesh with the colours of the real park.

The visualizer draws each park from its collision triangles. Those say what a
surface *does* (grass, wall, out of bounds...), not what it looks like. This
tool looks at the park as the game draws it and bakes one small picture per
park: the playing field seen from straight above, plus a patch for every wall
and structure, each texel holding the colour the game shows at that spot. The
markings on the field (base paths, emblems, lava pools, flower beds) come
through at their true shape and painted lines stay sharp; fine texture
(bricks, cobbles, turf grain) is flattened out so the result sits with the
rest of the visualizer's flat look.

The reference is each stadium exported with LittleCoaks' MSSB-Editor (you need
your own copy of the game; none of its files are committed here):

    cd MSSB-Editor
    for e in 8 11 14 15 17 19 20 21 22 23 24 25 26 27; do
        python -m zzzzdat model $e --format glb -o /tmp/ref/e$e; done
    python tools/bake_paint.py /tmp/ref --placements /tmp/ref/placements.json

(`placements.json` is the per-park prop table build_parks.py also reads; it is
only needed for the parks that paint placed props onto the ground.)

Output, per park:
    web/parks/<slug>.webp                               the picture
    rio_visualizer/data/extras/<Stadium>.paint.json     where each triangle sits in it
    rio_visualizer/data/extras/<Stadium>.colours.json   the colours-only version: one
                                                        flat colour per out-of-play surface
api.load_stadium() merges the two JSON files into the stadium payload as
json["Paint"] and json["Colours"]; the renderer uses one or the other.

Needs numpy, scipy and Pillow (dev-time only).
"""
import argparse
import io
import json
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import convolve, distance_transform_edt
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parent.parent
STADIUM_DIR = ROOT / "rio_visualizer" / "data" / "stadiums"
EXTRAS_DIR = ROOT / "rio_visualizer" / "data" / "extras"
IMAGE_DIR = ROOT / "web" / "parks"

# name -> (stadium entry, prop-pack entry, prop sections painted onto the mesh)
PARKS = {
    "Mario Stadium": (8, 21, ()),
    "Bowser Castle": (11, 22, ()),
    "Wario Palace": (14, 23, ()),
    "Yoshi Park": (15, 24, ()),
    "Peach Garden": (17, 25, ()),
    "DK Jungle": (19, 26, ("s15_", "s17_")),      # the river's water sheets
    "Toy Field": (20, 27, ("s62_", "s64_")),      # HOMERUN and the markers painted by the plate
}
PLACEMENT_NAMES = {"Peach Garden": "Peach's Garden"}

VOXEL = 0.2            # the reference is reduced to one colour per cube this size (m)
SAMPLES_PER_VOXEL = 5  # reference samples per voxel face, on average
NORMAL_WEIGHT = 0.45   # metres of distance a 90-degree facing mismatch counts as
NEIGHBOURS = 24        # reference voxels gathered per texel
FINE_VOXEL = 0.1       # the ground under the field map is sampled this finely, so lines stay lines
FINE_SAMPLES = 3
FINE_BAND = (-0.6, 1.5)  # reference ground this far below / above the collision ground paints the map: the
                         # game's mounds and base bags are raised models over collision that is flat
FINE_NEIGHBOURS = 13
LINE_CONTRAST = 0.13   # a spot this much brighter than its surroundings is paint, and is kept sharp
DARK_CONTRAST = 0.2    # likewise a spot this much darker (Wario Palace's foul lines are dark on sand)
MAP_DENSITY = 10.0     # field map, texels per metre (lowered to fit MAP_MAX)
MAP_MAX = 2040
PATCH_DENSITY = 3.0    # walls and structures, texels per metre
PATCH_MAX = 420        # longest patch side in texels
PAD = 3                # texels of surround so filtering never reads a neighbour
ATLAS_WIDTH = 2048
LUMA = np.array([0.299, 0.587, 0.114])
# Paint the game colours from a material register that no export carries. The
# texture of such a draw is only a mask (white where the paint goes) and its
# vertex colours are plain white, so the colour has to come from the game on
# screen. Per park: material-name prefix -> (colour, [((x, z), radius, colour)...]),
# the colour everywhere and the exceptions round a point.
MASK_TINTS = {
    # the rough-edged ring round each dirt circle: green at the bases and the
    # bullpens, orange round the mound
    "Yoshi Park": {"tex17": ("#549538", [((0.0, 18.5), 9.0, "#fa8c33")])},
}
SHADOW_LUMA = 0.16     # see-through layers darker than this are shadows, and are left out
FAR = (2.0, 4.0)       # texels this far (m) from any reference surface fade to a plain fill
FLAT = 0.85            # |normal.y| above this goes in the top-down field map
FIELD_TYPES = {0x01, 0x06, 0x08, 0x09, 0x0A, 0x0B}
SCENERY_TYPES = {0x02, 0x03, 0x04, 0x05, 0x07}   # wall, out of play, pole, back wall, pit wall
# Parks with collision the game never draws (a wall that only keeps the ball
# or a hazard in). A wall triangle counts as one when this share of it has no
# drawn surface facing the same way within UNDRAWN_GAP metres; such triangles
# are listed as "hidden" in the paint sheet and left undrawn. Opt-in per park,
# because props placed by code (Toy Field's wall boards) are not in the
# reference either.
INVISIBLE_WALLS = {"Bowser Castle": 0.6}   # the low wall in front of the Thwomps' alcoves, and behind home
UNDRAWN_GAP = 1.0
REGION_COLOURS = 24


def slug(name):
    return name.lower().replace(" ", "-")


# ----------------------------------------------------------------- reference
def hex_rgb(colour):
    """'#rrggbb' -> three floats, 0-1."""
    return np.array([int(colour[i:i + 2], 16) for i in (1, 3, 5)]) / 255.0


def load_glb(path):
    raw = Path(path).read_bytes()
    jlen, _ = struct.unpack_from("<II", raw, 12)
    gltf = json.loads(raw[20:20 + jlen])
    blen, _ = struct.unpack_from("<II", raw, 20 + jlen)
    return gltf, raw[28 + jlen:28 + jlen + blen]


_CTYPE = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def accessor(gltf, blob, idx):
    a = gltf["accessors"][idx]
    bv = gltf["bufferViews"][a["bufferView"]]
    dt = np.dtype(_CTYPE[a["componentType"]])
    n = _NCOMP[a["type"]]
    off = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = bv.get("byteStride") or dt.itemsize * n
    if stride == dt.itemsize * n:
        arr = np.frombuffer(blob, dt, a["count"] * n, off).reshape(a["count"], n)
    else:
        arr = np.stack([np.frombuffer(blob, dt, n, off + i * stride) for i in range(a["count"])])
    arr = arr.astype(np.float64)
    if a.get("normalized") and dt.kind in "ui":
        arr /= np.iinfo(dt).max
    return arr


def voxel_keys(p, voxel=VOXEL, columns=False):
    # offset so round-number planes (y = 0) do not sit on a voxel boundary
    q = np.floor((p + 0.0731) / voxel).astype(np.int64) + 8192
    if columns:
        q[:, 1] = 0                             # one cell per (x, z): everything above it stacks
    return (q[:, 0] << 28) | (q[:, 1] << 14) | q[:, 2]


def _aggregate(keys, *columns):
    """Mean of each column per distinct key."""
    uniq, inverse = np.unique(keys, return_inverse=True)
    count = np.bincount(inverse, minlength=len(uniq)).astype(np.float64)
    out = []
    for col in columns:
        col = col.reshape(len(keys), -1)
        out.append(np.stack([np.bincount(inverse, col[:, k], len(uniq)) / count for k in range(col.shape[1])], 1))
    return (uniq, *out)


def glb_layers(path, lo, hi, transform=None, vertex_colour=1.0, skip=(), voxel=VOXEL, per_voxel=SAMPLES_PER_VOXEL,
               ground=None, tints=None):
    """Voxelise one model. Yields (order, keys, pos, normal, rgb, alpha, name,
    added) per material layer; `order` sorts layers bottom-up the way the game
    composites them (surfaces, then see-through sheets, then decals by level),
    and `added` marks paint the game adds to what is under it instead of
    laying it over. `tints` is the park's MASK_TINTS entry.
    `ground(points) -> mask` keeps only near-level surface on the field map's
    ground, one cell per (x, z) column."""
    gltf, blob = load_glb(path)
    images = []
    for im in gltf.get("images", []):
        bv = gltf["bufferViews"][im["bufferView"]]
        data = blob[bv.get("byteOffset", 0):bv.get("byteOffset", 0) + bv["byteLength"]]
        images.append(np.asarray(Image.open(io.BytesIO(data)).convert("RGBA"), dtype=np.float64) / 255.0)
    tex_image = [t["source"] for t in gltf.get("textures", [])]
    density = per_voxel / (voxel * voxel)

    for mesh in gltf["meshes"]:
        for prim in mesh["primitives"]:
            if prim.get("mode", 4) != 4:
                continue
            at = prim["attributes"]
            mat = gltf["materials"][prim["material"]] if "material" in prim else {}
            name = mat.get("name", "")
            if any(s == name for s in skip):
                continue
            extras = mat.get("extras") or {}
            level = extras.get("decal", 0)
            additive = extras.get("blend") == "add"
            if additive and not level:
                continue                       # flares and light beams
            alpha_mode = mat.get("alphaMode", "OPAQUE")
            tint = next((v for k, v in (tints or {}).items() if name.startswith(k)), None)
            pos = accessor(gltf, blob, at["POSITION"]) * np.array([1.0, 1.0, -1.0])  # export -> game (x, up, z)
            if transform is not None:
                pos = transform(pos)
            idx = accessor(gltf, blob, prim["indices"]).reshape(-1).astype(np.int64) if "indices" in prim \
                else np.arange(len(pos))
            tri = idx[: len(idx) // 3 * 3].reshape(-1, 3)
            if not len(tri):
                continue
            a, b, c = pos[tri[:, 0]], pos[tri[:, 1]], pos[tri[:, 2]]
            centre = (a + b + c) / 3
            cross = np.cross(b - a, c - a)
            area = np.linalg.norm(cross, axis=1) / 2
            reach = np.maximum.reduce([np.abs(a - centre).max(1), np.abs(b - centre).max(1), np.abs(c - centre).max(1)])
            keep = (area > 1e-7) & np.all(centre + reach[:, None] > lo, 1) & np.all(centre - reach[:, None] < hi, 1)
            if ground is not None:
                keep &= np.abs(cross[:, 1]) >= 0.7 * 2 * np.maximum(area, 1e-12)
            if not keep.any():
                continue
            tri, a, b, c, cross, area = tri[keep], a[keep], b[keep], c[keep], cross[keep], area[keep]
            normal = cross / (2 * area[:, None])
            count = np.clip(np.ceil(area * density).astype(np.int64), 1, 4000000)
            owner = np.repeat(np.arange(len(tri)), count)
            j = np.arange(len(owner)) - np.repeat(np.cumsum(count) - count, count)
            u = (0.5 + j * 0.7548776662466927) % 1.0     # R2 low-discrepancy points:
            v = (0.5 + j * 0.5698402909980532) % 1.0     # even cover without a grid
            fold = u + v > 1
            u[fold], v[fold] = 1 - u[fold], 1 - v[fold]
            w = np.stack([1 - u - v, u, v], 1)
            p = a[owner] * w[:, :1] + b[owner] * w[:, 1:2] + c[owner] * w[:, 2:3]
            inside = np.all(p > lo, 1) & np.all(p < hi, 1)
            if ground is not None:
                inside &= ground(p)
            if not inside.any():
                continue
            owner, w, p = owner[inside], w[inside], p[inside]

            pbr = mat.get("pbrMetallicRoughness", {})
            base = np.array(pbr.get("baseColorFactor", [1, 1, 1, 1]), dtype=np.float64)
            rgb = np.tile(base[:3], (len(owner), 1))
            alpha = np.full(len(owner), base[3])
            ti = pbr.get("baseColorTexture", {}).get("index")
            if ti is not None and "TEXCOORD_0" in at:
                img = images[tex_image[ti]]
                uv = accessor(gltf, blob, at["TEXCOORD_0"])
                t = uv[tri[owner, 0]] * w[:, :1] + uv[tri[owner, 1]] * w[:, 1:2] + uv[tri[owner, 2]] * w[:, 2:3]
                h, wd = img.shape[:2]
                texel = img[np.floor((t[:, 1] % 1.0) * h).astype(int) % h, np.floor((t[:, 0] % 1.0) * wd).astype(int) % wd]
                rgb = rgb * texel[:, :3]
                if alpha_mode != "OPAQUE":
                    alpha = alpha * texel[:, 3]
            if "COLOR_0" in at:
                vc = accessor(gltf, blob, at["COLOR_0"])
                vcol = vc[tri[owner, 0]] * w[:, :1] + vc[tri[owner, 1]] * w[:, 1:2] + vc[tri[owner, 2]] * w[:, 2:3]
                rgb = rgb * (1 - vertex_colour + vertex_colour * np.clip(vcol[:, :3], 0, 1))
                if vc.shape[1] > 3 and alpha_mode == "BLEND":
                    alpha = alpha * np.clip(vcol[:, 3], 0, 1)
            if tint is not None:
                # the texture is a mask: its white is the paint, in the game's colour for that spot
                alpha = np.clip(rgb.max(1), 0, 1)
                everywhere, spots = tint
                rgb = np.tile(hex_rgb(everywhere), (len(owner), 1))
                for (sx, sz), radius, colour in spots:
                    rgb[np.hypot(p[:, 0] - sx, p[:, 2] - sz) < radius] = hex_rgb(colour)
                alpha_mode = "BLEND"
            if alpha_mode == "MASK":
                solid = alpha >= mat.get("alphaCutoff", 0.5)
                owner, p, rgb, alpha = owner[solid], p[solid], rgb[solid], np.ones(int(solid.sum()))
            elif alpha_mode == "OPAQUE":
                alpha = np.ones(len(owner))
            if not len(owner):
                continue
            luma = rgb @ LUMA
            if alpha_mode == "BLEND" and not additive and luma.mean() < SHADOW_LUMA:
                continue                       # a cast shadow or grime sheet: we light the park ourselves
            if not level and alpha_mode != "BLEND":
                # Pure black on a surface of its own is a blocker the game hides
                # under the field (a bowl below every park's grass), not paint.
                lit = luma >= 0.015
                owner, p, rgb, alpha = owner[lit], p[lit], rgb[lit], alpha[lit]
                if not len(owner):
                    continue
            if additive:
                # paint on a black ground, which the console adds to the picture
                # under it: black adds nothing, a dim petal lifts the grass a little
                rgb, alpha = rgb * alpha[:, None], np.ones(len(owner))
            keys, vp, vn, vrgb, va = _aggregate(voxel_keys(p, voxel, ground is not None), p, np.abs(normal[owner]),
                                                rgb * alpha[:, None], alpha)
            vrgb = vrgb / np.maximum(va, 1e-6)
            order = level * 2 + (1 if alpha_mode == "BLEND" else 0)
            yield order, keys, vp, vn, np.clip(vrgb, 0, 1), va[:, 0], name, additive


def composite(layers, top_only=False):
    """Stack the layers bottom-up into one colour per voxel. `top_only` (ground
    columns): where surfaces of the same layer overlap, the highest one shows
    (a base bag over the dirt it sits on)."""
    layers = sorted(layers, key=lambda l: (l[0], l[7]))
    keys = np.zeros(0, np.int64); pos = np.zeros((0, 3)); nrm = np.zeros((0, 3)); rgb = np.zeros((0, 3))
    i = 0
    while i < len(layers):
        order, added = layers[i][0], layers[i][7]
        group = []
        while i < len(layers) and (layers[i][0], layers[i][7]) == (order, added):
            group.append(layers[i]); i += 1
        k = np.concatenate([g[1] for g in group]); p = np.concatenate([g[2] for g in group])
        n = np.concatenate([g[3] for g in group]); c = np.concatenate([g[4] for g in group])
        a = np.concatenate([g[5] for g in group])
        if top_only and len(k):
            uniq, inverse = np.unique(k, return_inverse=True)
            top = np.full(len(uniq), -np.inf)
            np.maximum.at(top, inverse, p[:, 1])
            high = p[:, 1] >= top[inverse] - 0.02
            k, p, n, c, a = k[high], p[high], n[high], c[high], a[high]
        k, p, n, ca, a = _aggregate(k, p, n, c * a[:, None], a)
        a = a[:, 0]
        c = ca / np.maximum(a[:, None], 1e-6)
        at = np.searchsorted(keys, k)
        found = (at < len(keys)) & (keys[np.minimum(at, len(keys) - 1)] == k) if len(keys) else np.zeros(len(k), bool)
        if order == 0:
            a = np.ones(len(k))
        # a see-through layer with nothing under it only counts where it is mostly
        # solid; added paint with nothing under it is not a surface at all
        fresh = ~found & (a > 0.5) & (not added)
        hit = at[found]
        if top_only:
            # a decal only paints what lies in its own plane: grass laid over the
            # ground does not paint over the mound that stands up through it
            on_top = p[found, 1] >= pos[hit, 1] - 0.015
            hit, cover, alpha = hit[on_top], c[found][on_top], a[found][on_top]
            pos[hit, 1] = np.maximum(pos[hit, 1], p[found, 1][on_top])
        else:
            cover, alpha = c[found], a[found]
        if added:
            rgb[hit] = np.clip(rgb[hit] + cover * alpha[:, None], 0, 1)
        else:
            rgb[hit] = rgb[hit] * (1 - alpha[:, None]) + cover * alpha[:, None]
        keys = np.concatenate([keys, k[fresh]]); pos = np.concatenate([pos, p[fresh]])
        nrm = np.concatenate([nrm, n[fresh]]); rgb = np.concatenate([rgb, c[fresh]])
        sort = np.argsort(keys)
        keys, pos, nrm, rgb = keys[sort], pos[sort], nrm[sort], rgb[sort]
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-9)
    return pos, nrm, rgb


# ----------------------------------------------------------------- collision
def collision_triangles(stadium):
    """Every triangle in the order web/stadium.js forEachTriangle walks them."""
    out = []
    for box in stadium["Triangle Collections"]:
        for ci, coll in enumerate(box["Triangles"]):
            pts = coll["Points"]
            step = 3 if coll["CollectionType"] == 0 else 1
            for i in range(0, len(pts) - 2, step):
                tri = np.array([(p["Point"]["X"], -p["Point"]["Y"], p["Point"]["Z"]) for p in pts[i:i + 3]])
                out.append((tri, pts[i + 2]["CollisionType"], id(coll)))
    return out


def plan_field_map(tris):
    """Choose which near-level triangles share the top-down map, and its frame.
    Returns (origin_x, origin_z, scale, width, height, height_map, type_map, members)."""
    flat = []
    for i, (tri, ctype, _) in enumerate(tris):
        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        ln = np.linalg.norm(n)
        if ln > 1e-9 and abs(n[1]) / ln >= FLAT:
            flat.append(i)
    pts = np.concatenate([tris[i][0] for i in flat])
    x0, z0 = pts[:, 0].min() - 1, pts[:, 2].min() - 1
    x1, z1 = pts[:, 0].max() + 1, pts[:, 2].max() + 1
    scale = min(MAP_DENSITY, MAP_MAX / (x1 - x0), MAP_MAX / (z1 - z0))
    width, height = int(np.ceil((x1 - x0) * scale)), int(np.ceil((z1 - z0) * scale))
    ymap = np.full((height, width), np.nan)
    tmap = np.zeros((height, width), np.int64)
    owned = np.zeros((height, width), bool)
    members = []
    # the playing surface first, then the rest from the ground up
    flat.sort(key=lambda i: ((tris[i][1] & 0x0F) not in FIELD_TYPES, tris[i][0][:, 1].mean()))
    for i in flat:
        tri = tris[i][0]
        px = (tri[:, 0] - x0) * scale
        pz = (tri[:, 2] - z0) * scale
        ix0, ix1 = max(int(np.floor(px.min())) - PAD, 0), min(int(np.ceil(px.max())) + PAD, width - 1)
        iz0, iz1 = max(int(np.floor(pz.min())) - PAD, 0), min(int(np.ceil(pz.max())) + PAD, height - 1)
        gx, gz = np.meshgrid(np.arange(ix0, ix1 + 1) + 0.5, np.arange(iz0, iz1 + 1) + 0.5)
        d = (pz[1] - pz[2]) * (px[0] - px[2]) + (px[2] - px[1]) * (pz[0] - pz[2])
        if abs(d) < 1e-9:
            continue
        w0 = ((pz[1] - pz[2]) * (gx - px[2]) + (px[2] - px[1]) * (gz - pz[2])) / d
        w1 = ((pz[2] - pz[0]) * (gx - px[2]) + (px[0] - px[2]) * (gz - pz[2])) / d
        w2 = 1 - w0 - w1
        y = w0 * tri[0, 1] + w1 * tri[1, 1] + w2 * tri[2, 1]
        inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        # distance outside the triangle, in texels, for the padding ring
        edge = np.minimum.reduce([w0, w1, w2]) * abs(d) / max(np.hypot(px.max() - px.min(), pz.max() - pz.min()), 1e-6)
        near = edge > -(PAD + 0.5)
        sub_owned = owned[iz0:iz1 + 1, ix0:ix1 + 1]
        sub_y = ymap[iz0:iz1 + 1, ix0:ix1 + 1]
        clash = inside & sub_owned & (np.abs(sub_y - y) > 0.6)
        if clash.sum() > 2:
            continue                            # another level already has this spot
        y = np.clip(y, tri[:, 1].min() - 0.5, tri[:, 1].max() + 0.5)
        fill = inside | (near & ~sub_owned & np.isnan(sub_y))
        sub_y[fill] = y[fill]
        tmap[iz0:iz1 + 1, ix0:ix1 + 1][fill] = tris[i][1] & 0x0F
        sub_owned |= inside
        members.append(i)
    return x0, z0, scale, width, height, ymap, tmap, members


def plan_patches(tris, skip):
    """Group the remaining triangles into flat charts and size a patch for each.
    Returns a list of dicts: tris, origin, U, V, umin, vmin, density, w, h."""
    charts = []
    current = None
    for i, (tri, ctype, coll) in enumerate(tris):
        if i in skip:
            current = None
            continue
        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        ln = np.linalg.norm(n)
        if ln < 1e-9:
            current = None
            charts.append({"tris": [i], "degenerate": True})
            continue
        n /= ln
        if current and current["coll"] == coll and abs(n @ current["n"]) > 0.9995 \
                and np.abs((tri - current["o"]) @ current["n"]).max() < 0.05:
            current["tris"].append(i)
            continue
        U = np.cross([0.0, 1.0, 0.0], n)
        U = U / np.linalg.norm(U) if np.linalg.norm(U) > 1e-3 else np.array([1.0, 0.0, 0.0])
        V = np.cross(n, U)
        current = {"tris": [i], "coll": coll, "n": n, "o": tri[0].copy(), "U": U, "V": V}
        charts.append(current)
    for ch in charts:
        if ch.get("degenerate"):
            ch.update(w=1 + 2 * PAD, h=1 + 2 * PAD, density=1.0, umin=0.0, vmin=0.0,
                      o=tris[ch["tris"][0]][0][0], U=np.array([1.0, 0, 0]), V=np.array([0, 0, 1.0]), n=np.array([0, 1.0, 0]))
            continue
        pts = np.concatenate([tris[i][0] for i in ch["tris"]]) - ch["o"]
        u, v = pts @ ch["U"], pts @ ch["V"]
        du, dv = u.max() - u.min(), v.max() - v.min()
        field = (tris[ch["tris"][0]][1] & 0x0F) in FIELD_TYPES
        density = min(MAP_DENSITY if field else PATCH_DENSITY, PATCH_MAX / max(du, dv, 1e-6))
        ch.update(umin=u.min(), vmin=v.min(), density=density,
                  w=int(np.ceil(du * density)) + 1 + 2 * PAD, h=int(np.ceil(dv * density)) + 1 + 2 * PAD)
    return charts


def pack(charts, width, map_w, map_h):
    """Shelf-pack the patches beside the field map, then under it. Returns the atlas height."""
    order = sorted(charts, key=lambda c: -c["h"])
    left = []
    # the strip to the right of the map, as far down as the map goes
    x0 = map_w + PAD
    x, y, shelf = x0, 0, 0
    for ch in order:
        if ch["w"] > width - x0 or ch["h"] > map_h:
            left.append(ch)
            continue
        if x + ch["w"] > width:
            x, y, shelf = x0, y + shelf, 0
        if y + ch["h"] > map_h:
            left.append(ch)
            continue
        ch["x"], ch["y"] = x, y
        x += ch["w"]
        shelf = max(shelf, ch["h"])
    x, y, shelf = 0, map_h + PAD, 0
    for ch in left:
        if x + ch["w"] > width:
            x, y, shelf = 0, y + shelf, 0
        ch["x"], ch["y"] = x, y
        x += ch["w"]
        shelf = max(shelf, ch["h"])
    return y + shelf


# --------------------------------------------------------------------- bake
def colour_at(tree, ref_rgb, pts, nrm):
    """The flattened colour at each point: the median, by brightness, of the
    reference voxels nearest it (which drops grout lines, cracks and grain but
    keeps the edge of a marking where it is)."""
    out = np.zeros((len(pts), 3))
    far = np.zeros(len(pts))
    for s in range(0, len(pts), 200000):
        q = np.concatenate([pts[s:s + 200000], np.abs(nrm[s:s + 200000]) * NORMAL_WEIGHT], 1)
        dist, idx = tree.query(q, k=NEIGHBOURS, workers=-1)
        # ignore neighbours much farther than the nearest: they are another surface
        ok = dist <= np.maximum(dist[:, :1] * 2.5, 0.6)
        out[s:s + 200000] = _median(ref_rgb[idx], ok)
        far[s:s + 200000] = dist[:, 0]
    return out, far


def _median(c, ok):
    """Per row, the mean of the middle of the allowed colours ranked by brightness."""
    lum = np.where(ok, c @ LUMA, np.nan)
    rank = np.argsort(np.argsort(lum, 1), 1)           # NaNs rank last
    n_ok = ok.sum(1, keepdims=True)
    mid = ok & (rank >= n_ok * 0.3 - 0.5) & (rank <= n_ok * 0.7 - 0.5)
    mid |= (rank == (n_ok - 1) // 2)
    return (c * mid[:, :, None]).sum(1) / mid.sum(1, keepdims=True)


def ground_colour_at(tree, ref_rgb, pts):
    """Each field-map texel from the finely sampled ground, two ways: `flat`,
    flattened like colour_at, and `core`, the spot itself. `paint` marks where
    the spot stands clearly apart from its surroundings - a chalk line, a
    letter, a base: +1 brighter, -1 darker, 0 neither.
    Returns (flat, core, paint, distance to the ground found)."""
    flat_out = np.zeros((len(pts), 3))
    core_out = np.zeros((len(pts), 3))
    paint_out = np.zeros(len(pts), np.int8)
    far = np.zeros(len(pts))
    for s in range(0, len(pts), 200000):
        dist, idx = tree.query(pts[s:s + 200000], k=FINE_NEIGHBOURS, workers=-1)
        c = ref_rgb[idx]
        flat = _median(c, dist <= np.maximum(dist[:, :1] * 2.5, 0.3))
        near = dist[:, :3] <= np.maximum(dist[:, :1] + 0.02, FINE_VOXEL * 0.8)
        core = (c[:, :3] * near[:, :, None]).sum(1) / near.sum(1, keepdims=True)
        flat_out[s:s + 200000], core_out[s:s + 200000] = flat, core
        step = (core @ LUMA) - (flat @ LUMA)
        paint_out[s:s + 200000] = np.where(step > LINE_CONTRAST, 1, np.where(step < -DARK_CONTRAST, -1, 0))
        far[s:s + 200000] = dist[:, 0]
    return flat_out, core_out, paint_out, far


def sharpen_paint(shape, zz, xx, flat, core, paint):
    """Lay the painted marks over the flattened ground with clean edges: stray
    specks of "paint" are dropped, pinholes in a line are closed, and every
    marked texel takes the colour of the strongest one beside it (the
    brightest of a light mark, the darkest of a dark one), so a chalk line is
    one even colour to its edge instead of fading into the dirt."""
    valid = np.zeros(shape, bool)
    valid[zz, xx] = True
    colour = np.zeros(shape + (3,))
    colour[zz, xx] = core
    out = flat.copy()
    for sign in (-1, 1):                               # light marks go on last, over dark ones
        mask = np.zeros(shape, bool)
        mask[zz, xx] = paint == sign
        around = convolve(mask.astype(np.int32), np.ones((3, 3), np.int32), mode="constant") - mask
        mask = (mask & (around >= 2)) | (~mask & valid & (around >= 5))
        strength = np.full(shape, -np.inf)
        strength[zz, xx] = sign * (core @ LUMA)
        strength[~mask] = -np.inf
        best_strength, best = strength.copy(), colour.copy()
        for dz in (-1, 0, 1):
            for dx in (-1, 0, 1):
                shifted = np.roll(strength, (dz, dx), (0, 1))
                better = shifted > best_strength
                best_strength[better] = shifted[better]
                best[better] = np.roll(colour, (dz, dx), (0, 1))[better]
        keep = mask[zz, xx]
        out[keep] = best[zz, xx][keep]
    return out


def kmeans(colours, k, iters=30, seed=3):
    rng = np.random.default_rng(seed)
    k = min(k, len(colours))
    centres = colours[rng.choice(len(colours), k, replace=False)].copy()
    for _ in range(iters):
        label = ((colours[:, None, :] - centres[None, :, :]) ** 2).sum(2).argmin(1)
        for i in range(k):
            if (label == i).any():
                centres[i] = colours[label == i].mean(0)
    return centres, ((colours[:, None, :] - centres[None, :, :]) ** 2).sum(2).argmin(1)


def undrawn_walls(name, tris, r_pos, r_nrm):
    """Indices of the upright out-of-play triangles the game draws nothing on."""
    tree = cKDTree(r_pos)
    rng = np.random.default_rng(5)
    weights = rng.dirichlet([1, 1, 1], 60)
    share = INVISIBLE_WALLS.get(name)
    found = []
    for i, (tri, ctype, _) in enumerate(tris):
        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        area = np.linalg.norm(n) / 2
        if (ctype & 0x0F) not in SCENERY_TYPES or area < 1.0 or abs(n[1]) / (2 * area) > 0.5:
            continue
        facing = np.abs(n) / (2 * area)                 # the reference keeps normals unsigned too
        bare = 0
        for near in tree.query_ball_point(weights @ tri, UNDRAWN_GAP):
            bare += not (len(near) and (r_nrm[near] @ facing).max() > 0.75)
        if bare / len(weights) > (share or 0.6):
            found.append(i)
    if found:
        c = np.concatenate([tris[i][0] for i in found])
        print(f"  {len(found)} wall triangles with nothing drawn on them "
              f"(x {c[:, 0].min():.0f}..{c[:, 0].max():.0f}, y {c[:, 1].min():.0f}..{c[:, 1].max():.0f}, "
              f"z {c[:, 2].min():.0f}..{c[:, 2].max():.0f}): " + ("hidden" if share else "left as they are"))
    return found if share else []


def region_colours(tris, uv, atlas):
    """The colours-only version of the out-of-play paint: one flat colour per
    surface. Triangles that meet smoothly and are painted alike are joined into
    a region, so colour changes only where the park's surfaces do - never
    across the middle of a wall. Returns (palette, index per triangle or -1)."""
    n = len(tris)
    scenery = np.array([(t[1] & 0x0F) in SCENERY_TYPES for t in tris])
    weights = np.array([[.6, .2, .2], [.2, .6, .2], [.2, .2, .6], [1 / 3] * 3, [.45, .45, .1], [.1, .45, .45], [.45, .1, .45]])
    spots = np.einsum("kj,njc->nkc", weights, uv.reshape(n, 3, 2) / 16.0)
    px = np.clip(np.floor(spots[:, :, 0]).astype(int), 0, atlas.shape[1] - 1)
    py = np.clip(np.floor(spots[:, :, 1]).astype(int), 0, atlas.shape[0] - 1)
    colour = atlas[py, px].mean(1)
    pts = np.array([t[0] for t in tris])
    cross = np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0])
    area = np.linalg.norm(cross, axis=1) / 2
    normal = cross / np.maximum(2 * area[:, None], 1e-12)

    edges = {}
    for i in np.nonzero(scenery & (area > 1e-9))[0]:
        keys = [tuple(np.round(v, 2)) for v in pts[i]]
        for a, b in ((0, 1), (1, 2), (2, 0)):
            edges.setdefault(frozenset((keys[a], keys[b])), []).append(i)
    pairs = [(g[a], g[b]) for g in edges.values() for a in range(len(g)) for b in range(a + 1, len(g))
             if abs(normal[g[a]] @ normal[g[b]]) > 0.94]

    parent = np.arange(n)
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    region = colour.copy()
    for limit in (0.09, 0.07, 0.07):
        for i, j in pairs:
            ri, rj = find(i), find(j)
            if ri != rj and np.abs(region[ri] - region[rj]).max() < limit:
                parent[rj] = ri
        roots = np.array([find(i) for i in range(n)])
        total = np.bincount(roots, area, n)
        for ch in range(3):
            mean = np.bincount(roots, colour[:, ch] * area, n) / np.maximum(total, 1e-12)
            region[:, ch] = mean
        region = region[roots]              # every triangle carries its region's colour
    roots = np.array([find(i) for i in range(n)])
    used = np.unique(roots[scenery])
    centres, label = kmeans(region[used], REGION_COLOURS)
    of_root = dict(zip(used.tolist(), label.tolist()))
    index = [of_root[r] if s else -1 for r, s in zip(roots.tolist(), scenery.tolist())]
    palette = ["#" + "".join(f"{int(round(v * 255)):02x}" for v in np.clip(c, 0, 1)) for c in centres]
    return palette, index, len(used)


def bake(name, ref_dir, placements, vertex_colour=1.0, skip=(), preview=None):
    entry, pack_entry, prop_sections = PARKS[name]
    stadium = json.loads((STADIUM_DIR / f"{name}.json").read_text())
    tris = collision_triangles(stadium)
    allp = np.concatenate([t[0] for t in tris])
    lo, hi = allp.min(0) - 6, allp.max(0) + 6

    x0, z0, scale, mw, mh, ymap, tmap, members = plan_field_map(tris)
    member_set = set(members)
    charts = plan_patches(tris, member_set)
    width = max(ATLAS_WIDTH, mw)
    height = pack(charts, width, mw, mh)

    def on_ground(p):
        ix = np.floor((p[:, 0] - x0) * scale).astype(int)
        iz = np.floor((p[:, 2] - z0) * scale).astype(int)
        ok = (ix >= 0) & (ix < mw) & (iz >= 0) & (iz < mh)
        y = np.full(len(p), np.nan)
        y[ok] = ymap[iz[ok], ix[ok]]
        return ok & (p[:, 1] - y >= FINE_BAND[0]) & (p[:, 1] - y <= FINE_BAND[1])

    placed = (placements or {}).get(PLACEMENT_NAMES.get(name, name), {})

    def reference(**how):
        layers = []
        for glb in sorted((ref_dir / f"e{entry}").glob("*.glb")):
            if "sky" in glb.name or "cloud" in glb.name or "sta_tmp" in glb.name:
                continue
            layers.extend(glb_layers(glb, lo, hi, None, vertex_colour, skip, tints=MASK_TINTS.get(name), **how))
        for glb in sorted((ref_dir / f"e{pack_entry}").glob("*.glb")):
            if not any(glb.name.startswith(s) for s in prop_sections):
                continue
            section = glb.name.split("_")[0][1:]
            for spot in placed.get(section) or [None]:
                def transform(p, spot=spot):
                    if spot is None:
                        return p
                    # placements are in viewer space (x, -y, -z); p is already game space
                    a = np.radians(spot["rot"])
                    q = p * np.array(spot["scale"])
                    x = q[:, 0] * np.cos(a) - q[:, 2] * np.sin(a)
                    z = q[:, 0] * np.sin(a) + q[:, 2] * np.cos(a)
                    return np.stack([x + spot["pos"][0], q[:, 1] + spot["pos"][1], z - spot["pos"][2]], 1)
                # props sit on the surface they decorate
                layers.extend((o + 1000, *rest) for o, *rest in glb_layers(glb, lo, hi, transform, vertex_colour, skip, **how))
        return layers

    r_pos, r_nrm, r_rgb = composite(reference())
    tree = cKDTree(np.concatenate([r_pos, r_nrm * NORMAL_WEIGHT], 1))
    f_pos, _, f_rgb = composite(reference(voxel=FINE_VOXEL, per_voxel=FINE_SAMPLES, ground=on_ground), top_only=True)
    fine = cKDTree(f_pos)
    print(f"{name}: {len(r_pos)} reference voxels, {len(f_pos)} fine ground cells; map {mw}x{mh} at {scale:.2f} px/m "
          f"holds {len(members)} of {len(tris)} triangles; {len(charts)} patches; atlas {width}x{height}")

    # the field map, from the fine ground; texels it does not reach fall back to the coarse voxels
    zz, xx = np.nonzero(~np.isnan(ymap))
    m_pos = np.stack([x0 + (xx + 0.5) / scale, ymap[zz, xx], z0 + (zz + 0.5) / scale], 1)
    m_flat, m_core, m_paint, m_far = ground_colour_at(fine, f_rgb, m_pos)
    m_rgb = sharpen_paint(ymap.shape, zz, xx, m_flat, m_core, m_paint)
    gap = m_far > 0.45
    if gap.any():
        m_rgb[gap], m_far[gap] = colour_at(tree, r_rgb, m_pos[gap], np.tile([0.0, 1.0, 0.0], (int(gap.sum()), 1)))
    else:
        m_far[:] = 0.0
    m_far[~gap] = 0.0

    # the patches
    q_pos, q_nrm, q_px, q_type = [], [], [], []
    for ch in charts:
        gi, gj = np.meshgrid(np.arange(ch["w"]), np.arange(ch["h"]))
        u = ch["umin"] + (gi.ravel() - PAD + 0.5) / ch["density"]
        v = ch["vmin"] + (gj.ravel() - PAD + 0.5) / ch["density"]
        q_pos.append(ch["o"] + u[:, None] * ch["U"] + v[:, None] * ch["V"])
        q_nrm.append(np.tile(ch["n"], (len(u), 1)))
        q_px.append(np.stack([ch["x"] + gi.ravel(), ch["y"] + gj.ravel()], 1))
        q_type.append(np.full(len(u), tris[ch["tris"][0]][1] & 0x0F))
    q_pos, q_nrm = np.concatenate(q_pos), np.concatenate(q_nrm)
    p_rgb, p_far = colour_at(tree, r_rgb, q_pos, q_nrm)
    hidden = undrawn_walls(name, tris, r_pos, r_nrm)
    rgb = np.concatenate([m_rgb, p_rgb])
    far = np.concatenate([m_far, p_far])
    q_px = np.concatenate([np.stack([xx, zz], 1)] + q_px)
    q_type = np.concatenate([tmap[zz, xx]] + q_type)
    # Collision the game never draws (catch-all slabs beyond the stands) has no
    # colour of its own: give it the usual colour of its kind of surface
    # rather than a smear of whatever happens to be nearest.
    near = far < FAR[0]
    overall = np.median(rgb[near], 0) if near.any() else rgb.mean(0)
    for t in np.unique(q_type):
        of_type = q_type == t
        known = of_type & near
        fill = np.median(rgb[known], 0) if known.sum() > 200 else overall
        blend = np.clip((far[of_type] - FAR[0]) / (FAR[1] - FAR[0]), 0, 1)[:, None]
        rgb[of_type] = rgb[of_type] * (1 - blend) + fill * blend
    print(f"  {len(rgb)} texels; fine ground reached {100 - gap.mean() * 100:.0f}% of the map; "
          f"nearest reference beyond 4 m for {np.mean(far > 4.0) * 100:.1f}%")

    atlas = np.zeros((height, width, 3))
    filled = np.zeros((height, width), bool)
    atlas[q_px[:, 1], q_px[:, 0]] = rgb
    filled[q_px[:, 1], q_px[:, 0]] = True
    # unused texels take the nearest painted colour, so mip levels stay clean
    nearest = distance_transform_edt(~filled, return_distances=False, return_indices=True)
    atlas = atlas[nearest[0], nearest[1]]
    image = Image.fromarray((np.clip(atlas, 0, 1) * 255 + 0.5).astype(np.uint8), "RGB")
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    out_image = IMAGE_DIR / f"{slug(name)}.webp"
    image.save(out_image, "WEBP", quality=90, method=6)
    if preview:
        image.save(Path(preview) / f"{slug(name)}.png")

    # texture coordinates, three (x, y) pairs per triangle, in 1/16 texel
    uv = np.zeros((len(tris), 6), np.int64)
    for i in members:
        tri = tris[i][0]
        uv[i] = np.round(np.stack([(tri[:, 0] - x0) * scale, (tri[:, 2] - z0) * scale], 1).ravel() * 16)
    for ch in charts:
        for i in ch["tris"]:
            rel = tris[i][0] - ch["o"]
            px = ch["x"] + PAD + (rel @ ch["U"] - ch["umin"]) * ch["density"]
            py = ch["y"] + PAD + (rel @ ch["V"] - ch["vmin"]) * ch["density"]
            uv[i] = np.round(np.stack([px, py], 1).ravel() * 16)
    EXTRAS_DIR.mkdir(parents=True, exist_ok=True)
    out_json = EXTRAS_DIR / f"{name}.paint.json"
    out_json.write_text(json.dumps({
        "image": out_image.name, "size": [width, height], "unit": 16,
        "map": {"x": round(float(x0), 4), "z": round(float(z0), 4), "scale": round(float(scale), 5), "size": [mw, mh]},
        "hidden": hidden,
        "uv": uv.ravel().tolist(),
    }, separators=(",", ":")) + "\n")

    palette, index, regions = region_colours(tris, uv, atlas)
    out_colours = EXTRAS_DIR / f"{name}.colours.json"
    out_colours.write_text(json.dumps({"palette": palette, "index": index}, separators=(",", ":")) + "\n")
    print(f"  -> {out_image.relative_to(ROOT)} ({out_image.stat().st_size // 1024} KB), "
          f"{out_json.name} ({out_json.stat().st_size // 1024} KB), "
          f"{out_colours.name} ({regions} surfaces, {len(palette)} colours)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ref_dir", type=Path, help="folder holding the editor's exports as e<entry>/*.glb")
    ap.add_argument("--park", action="append", help="bake only this park (repeatable)")
    ap.add_argument("--placements", type=Path, help="placements.json (prop positions per park)")
    ap.add_argument("--vertex-colour", type=float, default=1.0,
                    help="how much of the model's baked vertex lighting to keep (0-1)")
    ap.add_argument("--skip", action="append", default=[], help="reference material to leave out (repeatable)")
    ap.add_argument("--preview", help="also write PNG copies of the pictures into this folder")
    a = ap.parse_args()
    placements = json.loads(a.placements.read_text()) if a.placements else None
    for name in a.park or PARKS:
        bake(name, a.ref_dir, placements, a.vertex_colour, tuple(a.skip), a.preview)
    return 0


if __name__ == "__main__":
    sys.exit(main())
