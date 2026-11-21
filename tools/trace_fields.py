#!/usr/bin/env python3
"""Draw each park's playing field as clean vector shapes.

The painted look (tools/bake_paint.py) shows the field as the game draws it,
texture grain and all, in a picture that goes soft when the camera comes close.
The colours look wants the same field in the visualizer's own style: the true
shapes of the dirt, the pads round the bases, the paths and the mown stripes,
each one flat colour with a clean edge at any zoom, and none of the fine
artwork (lettering, emblems, weathering).

This tool reads a park's baked field map, sorts it into a few areas of colour,
throws away everything small, and traces what is left into smooth outlines:

    python tools/trace_fields.py /tmp/ref           # every park
    python tools/trace_fields.py /tmp/ref --park "Yoshi Park"

(/tmp/ref is the folder of editor exports bake_paint.py reads; it is only
needed for the parks whose grass is mown in stripes.)

Output, per park:
    web/parks/<slug>.svg                              the field plan, in metres (the
                                                      viewBox is field x and z)
    rio_visualizer/data/extras/<Stadium>.plan.json    { svg, ground, gain }
api.load_stadium() hands the JSON on as json["Plan"]; web/fieldplan.js lays the
SVG's shapes on the ground as geometry. The SVG is an ordinary file: it opens
in a browser or a drawing program, and edits made there show up in the park.

Each park's RECIPES entry says how to read its map: how many colours to look
for, what to leave out, how hard to smooth, and any shapes that are drawn by
measurement rather than traced (mown stripes, thin rings and lines).

Needs numpy, scipy, Pillow and contourpy (dev-time only).
"""
import argparse
import io
import json
import sys
from pathlib import Path

import numpy as np
from contourpy import FillType, contour_generator
from PIL import Image
from scipy.ndimage import distance_transform_edt, gaussian_filter, label as components, median_filter, uniform_filter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bake_paint import (EXTRAS_DIR, IMAGE_DIR, PARKS, STADIUM_DIR, accessor, collision_triangles, kmeans,  # noqa: E402
                        load_glb, plan_field_map, slug)

# the collision types whose ground the plan covers: grass, dirt, rough
PLAN_TYPES = (0x01, 0x06, 0x09)

DEFAULTS = dict(
    colours=5,        # areas of colour to look for (the commonest is the ground itself)
    merge=0.07,       # two found colours closer than this are one area
    grain=15,         # texels of texture grain smoothed away before sorting
    min_area=4.0,     # m2: a patch smaller than this is weathering, not a shape
    soften=2.5,       # texels: how far outlines are rounded off
    gain=1.0,         # the park's paint gain (themes.js), so the SVG holds display colours
    leave_out=(),     # (x, z, radius): artwork to paint over with what surrounds it
    keep=None,        # optional (x, z, radius) list: trace only inside these
    paint={},         # found colour (nearest) -> None to fold it into the ground, a colour to draw
                      # it in instead, or (colour or None, [(x, z, radius), ...]) to keep it only
                      # inside those circles
    stripes=(),       # mown stripes: the names of the game's own stripe decals (materials of the
                      # stadium model that add light bands to the grass). Their bands are laid
                      # out exactly where the game lays them; where two cross, the grass is
                      # lighter again (a plaid). Needs the reference folder.
    stripe_contrast=2.0,  # the game's stripes are faint; this many times their difference is drawn
    marks=None,       # bright paint too fine to trace as areas: dict(light=, colour=). Round spots of
                      # it are drawn as true circles and rings of it as true rings; anything else
                      # that bright (lettering, badges) is left out.
    extra=(),         # SVG elements drawn by measurement, on top
)

RECIPES = {
    "Mario Stadium": dict(
        gain=1.1, colours=4,
        leave_out=[(0, 54, 13), (-9, 51, 8), (9, 51, 8)],            # MARIO STADIUM, mown into the grass
        paint={"#56971d": None},                                   # the darker mown green is ground too
        # crossed diagonals in the outfield (tex26), straight rows in the infield (tex25)
        stripes=["tex26", "tex25"],
    ),
    "Bowser Castle": dict(
        gain=3.3, colours=6, grain=7, merge=0.05, min_area=4.0, soften=3.0,
        leave_out=[(0, 56, 17)],                                     # Bowser's face in the stone
        # one stone floor: the dark weathering goes, the lava pools are hazards, and the
        # pale stone is kept where it is the base paths, the mound and the plate
        paint={"#574d47": None, "#845738": None, "#8f8e84": (None, [(0, 19, 27)])},
    ),
    "Wario Palace": dict(
        gain=1.15, colours=7, grain=9,
        # one sand: the walls' shadows go. The pale fan of the infield stays, and the dark
        # stays only as the sun round the mound.
        paint={"#b59049": None, "#9e7c44": None, "#876d41": ("#6f6168", [(0, 18.5, 9)]),
               "#705832": ("#6f6168", [(0, 18.5, 9)])},
        # the green pads under the bases and the plate, measured from the map
        extra=['<circle cx="19.1" cy="19.1" r="2.3" fill="#6a8d3f"/>', '<circle cx="-19.1" cy="19.1" r="2.3" fill="#6a8d3f"/>',
               '<circle cx="0" cy="38.2" r="2.3" fill="#6a8d3f"/>', '<circle cx="0" cy="0" r="4.0" fill="#547b2c"/>'],
    ),
    "Yoshi Park": dict(
        gain=1.05, colours=6, grain=7, merge=0.04, min_area=1.5, soften=1.5,
        leave_out=[(2, 76, 27)],                                     # Yoshi, mown into the outfield
        # the orange ring round the mound's dirt (4.2 to 5.4 m out), too thin to sort by colour
        extra=['<circle cx="0" cy="18.5" r="4.8" fill="none" stroke="#fa8c33" stroke-width="1.2"/>'],
    ),
    "Peach Garden": dict(gain=1.75, colours=6, grain=9, soften=1.5,
                         paint={"#c4b891": "#dad8b0"}),               # the stone by the dugouts: one stone
    "DK Jungle": dict(
        gain=2.6, colours=5, min_area=15.0, soften=4.0,
        # grass and bare earth: the two greens are one, and the two darker browns are one
        paint={"#518741": None, "#5f553e": "#7c6e52"},
    ),
    "Toy Field": dict(gain=1.7, colours=3, paint={"#012294": None, "#091e66": None},   # shade under the wall
                      marks=dict(light=0.55, colour="#f4f4ee")),      # the rivets and the mound ring
}


def hex_of(rgb):
    return "#%02x%02x%02x" % tuple(int(round(min(max(v, 0.0), 1.0) * 255)) for v in rgb)


def lifted(rgb, gain):
    """A baked colour as the renderer shows it: the gain is applied to light, not to the sRGB number."""
    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4) * gain
    linear = np.clip(linear, 0, 1)
    return np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)


def rgb_of(colour):
    return np.array([int(colour[i:i + 2], 16) for i in (1, 3, 5)]) / 255.0


def sort_areas(rgb, on_field, recipe, to_px):
    """Label every field texel with the area of colour it belongs to.
    Returns (label, colours); label 0 is the ground (the commonest colour),
    -1 is off the field."""
    h, w, _ = rgb.shape
    base = np.stack([median_filter(rgb[..., c], size=recipe["grain"]) for c in range(3)], -1)
    yy, xx = np.mgrid[0:h, 0:w]
    for x, z, radius in recipe["leave_out"]:
        # artwork goes: the spot takes the colour found just outside it
        px, pz, pr = *to_px(x, z), radius * to_px.scale
        inside = (xx - px) ** 2 + (yy - pz) ** 2 < pr ** 2
        ring = ((xx - px) ** 2 + (yy - pz) ** 2 < (pr + 12) ** 2) & ~inside & on_field
        if inside.any() and ring.any():
            base[inside] = np.median(base[ring], 0)
    px = base[on_field]
    centres, _ = kmeans(px[::max(1, len(px) // 40000)], recipe["colours"])
    kept = []
    for c in centres:
        if all(np.abs(c - k).max() > recipe["merge"] for k in kept):
            kept.append(c)
    centres = np.array(kept)
    flat = base.reshape(-1, 3)
    label = np.empty(len(flat), np.int64)
    for i in range(0, len(flat), 200000):
        label[i:i + 200000] = ((flat[i:i + 200000, None, :] - centres[None]) ** 2).sum(2).argmin(1)
    label = label.reshape(h, w)
    # commonest first, so the ground is 0
    order = np.argsort(-np.bincount(label[on_field], minlength=len(centres)))
    rank = np.empty(len(centres), np.int64)
    rank[order] = np.arange(len(centres))
    label, centres = rank[label], centres[order]
    # the recipe's repaints: fold a found colour into the ground, or draw it in another colour
    colours = [hex_of(lifted(c, recipe["gain"])) for c in centres]
    share = np.bincount(label[on_field], minlength=len(centres)) / on_field.sum()
    print("  found: " + ", ".join(f"{c} {s * 100:.0f}%" for c, s in zip(colours, share)))
    for found, drawn in recipe["paint"].items():
        i = int(np.abs(np.array([rgb_of(c) for c in colours]) - rgb_of(found)).sum(1).argmin())
        if drawn is None:
            label[label == i] = 0
            continue
        if isinstance(drawn, tuple):
            drawn, zones = drawn
            inside = np.zeros((h, w), bool)
            for x, z, radius in zones:
                px, pz = to_px(x, z)
                inside |= (xx - px) ** 2 + (yy - pz) ** 2 < (radius * to_px.scale) ** 2
            label[(label == i) & ~inside] = 0
        if drawn:
            colours[i] = drawn
    for x, z, radius in recipe["leave_out"]:
        px, pz = to_px(x, z)
        label[(xx - px) ** 2 + (yy - pz) ** 2 < (radius * to_px.scale) ** 2] = 0
    if recipe["keep"]:
        inside = np.zeros((h, w), bool)
        for x, z, radius in recipe["keep"]:
            px, pz = to_px(x, z)
            inside |= (xx - px) ** 2 + (yy - pz) ** 2 < (radius * to_px.scale) ** 2
        label[~inside] = 0
    label[~on_field] = -1
    return label, colours


def decal_light(glbs, prefix, x0, z0, scale, shape):
    """How much light a decal of the stadium model adds at each map texel
    (0-1): its triangles drawn from above, its texture read through its own
    texture coordinates, faded by its vertex alpha."""
    out = np.zeros(shape)
    for path in glbs:
        gltf, blob = load_glb(path)
        for mesh in gltf["meshes"]:
            for prim in mesh["primitives"]:
                mat = gltf["materials"][prim["material"]]
                if not mat["name"].startswith(prefix):
                    continue
                at = prim["attributes"]
                pos = accessor(gltf, blob, at["POSITION"]) * np.array([1.0, 1.0, -1.0])
                uv = accessor(gltf, blob, at["TEXCOORD_0"])
                alpha = accessor(gltf, blob, at["COLOR_0"])[:, 3] if "COLOR_0" in at else np.ones(len(pos))
                source = gltf["textures"][mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]]["source"]
                view = gltf["bufferViews"][gltf["images"][source]["bufferView"]]
                start = view.get("byteOffset", 0)
                tex = np.asarray(Image.open(io.BytesIO(blob[start:start + view["byteLength"]])).convert("RGB"),
                                 dtype=np.float64).max(2) / 255.0
                th, tw = tex.shape
                px, pz = (pos[:, 0] - x0) * scale - 0.5, (pos[:, 2] - z0) * scale - 0.5
                for tri in accessor(gltf, blob, prim["indices"]).reshape(-1, 3).astype(int):
                    ax, az = px[tri], pz[tri]
                    c0, c1 = max(int(np.floor(ax.min())), 0), min(int(np.ceil(ax.max())), shape[1] - 1)
                    r0, r1 = max(int(np.floor(az.min())), 0), min(int(np.ceil(az.max())), shape[0] - 1)
                    d = (az[1] - az[2]) * (ax[0] - ax[2]) + (ax[2] - ax[1]) * (az[0] - az[2])
                    if c1 < c0 or r1 < r0 or abs(d) < 1e-9:
                        continue
                    gx, gz = np.meshgrid(np.arange(c0, c1 + 1), np.arange(r0, r1 + 1))
                    w0 = ((az[1] - az[2]) * (gx - ax[2]) + (ax[2] - ax[1]) * (gz - az[2])) / d
                    w1 = ((az[2] - az[0]) * (gx - ax[2]) + (ax[0] - ax[2]) * (gz - az[2])) / d
                    w2 = 1 - w0 - w1
                    inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
                    u = w0 * uv[tri[0], 0] + w1 * uv[tri[1], 0] + w2 * uv[tri[2], 0]
                    v = w0 * uv[tri[0], 1] + w1 * uv[tri[1], 1] + w2 * uv[tri[2], 1]
                    light = tex[np.floor((v % 1.0) * th).astype(int) % th, np.floor((u % 1.0) * tw).astype(int) % tw]
                    light = light * (w0 * alpha[tri[0]] + w1 * alpha[tri[1]] + w2 * alpha[tri[2]])
                    block = out[r0:r1 + 1, c0:c1 + 1]
                    block[inside] = np.maximum(block[inside], light[inside])
    return out


def mow(label, colours, rgb, recipe, glbs, x0, z0, scale):
    """Lay the game's mown stripes on the ground area. Every different amount
    of added light is its own shade of grass; the shades become areas 1..
    (over the ground, under everything else) in colours read from the map."""
    grass = label == 0
    light = sum(decal_light(glbs, prefix, x0, z0, scale, label.shape) for prefix in recipe["stripes"])
    level = np.round(light * 255 / 4).astype(np.int64)             # the decals add a few steps of 8-bit light
    levels = [v for v in np.unique(level[grass]) if v > 0 and (level[grass] == v).mean() > 0.01]
    if not levels:
        return label, colours
    tone = np.zeros(label.shape, np.int64)
    nearest = np.array(levels)
    lit = grass & (level > 0)
    tone[lit] = np.abs(level[lit][:, None] - nearest[None]).argmin(1) + 1
    out = np.where(label > 0, label + len(levels), label)
    out[lit] = tone[lit]
    base = np.stack([median_filter(rgb[..., c], size=5) for c in range(3)], -1)
    plain = np.median(base[grass & (tone == 0)], 0)
    shades = [plain + (np.median(base[tone == t], 0) - plain) * recipe["stripe_contrast"] for t in range(1, len(levels) + 1)]
    return out, [hex_of(lifted(c, recipe["gain"])) for c in [plain] + shades] + colours[1:]


def find_marks(rgb, on_field, spec, to_m, scale):
    """Spots and rings of bright paint on the map, as SVG elements."""
    bright = (rgb.min(2) > spec["light"]) & on_field
    parts, count = components(bright, structure=np.ones((3, 3)))
    zz, xx = np.nonzero(bright)
    which = parts[zz, xx]
    at = to_m(np.stack([xx, zz], 1).astype(np.float64))
    out, colour = [], spec["colour"]
    for k in range(1, count + 1):
        pts = at[which == k]
        area = len(pts) / scale / scale
        if area < 0.25:
            continue
        cx, cz = pts.mean(0)
        r = np.hypot(pts[:, 0] - cx, pts[:, 1] - cz)
        if area < 1.0 and r.max() < 0.8:
            out.append(f'<circle cx="{cx:.2f}" cy="{cz:.2f}" r="{np.sqrt(area / np.pi):.2f}" fill="{colour}"/>')
        elif r.min() > 0.6 * r.max() and r.max() < 12:
            # a ring: every bit of it about as far from the middle
            mid = (np.percentile(r, 5) + np.percentile(r, 95)) / 2
            width = max(np.percentile(r, 95) - np.percentile(r, 5), 0.15)
            out.append(f'<circle cx="{cx:.2f}" cy="{cz:.2f}" r="{mid:.2f}" fill="none" stroke="{colour}" stroke-width="{width:.2f}"/>')
    return out


def tidy(label, on_field, min_px, clean=9):
    """Each texel takes the colour that holds its neighbourhood, and patches
    too small to be a shape take the colour around them."""
    n = int(label.max()) + 1
    votes = np.stack([uniform_filter((label == i).astype(np.float32), size=clean) for i in range(n)])
    out = votes.argmax(0)
    small = np.zeros(out.shape, bool)
    for i in range(n):
        parts, count = components((out == i) & on_field)
        if count:
            sizes = np.bincount(parts.ravel())
            small |= (sizes[parts] < min_px) & (parts > 0)
    if small.any():
        nearest = distance_transform_edt(small | ~on_field, return_distances=False, return_indices=True)
        out = out[nearest[0], nearest[1]]
    out[~on_field] = -1
    return out


def fit_circle(ring):
    """Least-squares circle through a closed outline: (cx, cy, r, worst miss)."""
    x, y = ring[:, 0], ring[:, 1]
    a = np.stack([2 * x, 2 * y, np.ones(len(x))], 1)
    (cx, cy, c), *_ = np.linalg.lstsq(a, x * x + y * y, rcond=None)
    r = np.sqrt(max(c + cx * cx + cy * cy, 0.0))
    return cx, cy, r, float(np.abs(np.hypot(x - cx, y - cy) - r).max())


def thin(ring, tol):
    """Ramer-Douglas-Peucker on a closed outline."""
    pts = ring[:-1] if np.allclose(ring[0], ring[-1]) else ring
    if len(pts) < 4:
        return pts
    far = int(np.argmax(np.hypot(*(pts - pts[0]).T)))
    keep = np.zeros(len(pts), bool)
    keep[[0, far]] = True
    stack = [(0, far), (far, len(pts))]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        p0, p1 = pts[a], pts[b % len(pts)]
        seg = p1 - p0
        length = np.hypot(*seg)
        mid = pts[a + 1:b]
        d = np.abs(seg[0] * (mid[:, 1] - p0[1]) - seg[1] * (mid[:, 0] - p0[0])) / max(length, 1e-9)
        k = int(d.argmax())
        if d[k] > tol:
            keep[a + 1 + k] = True
            stack += [(a, a + 1 + k), (a + 1 + k, b)]
    return pts[keep]


def outlines(mask, soften):
    """Smooth outlines of a mask: a list of shapes, each a list of rings in
    texel coordinates (the first the outside, the rest holes)."""
    padded = np.pad(mask.astype(np.float64), 4)
    field = gaussian_filter(padded, soften)
    points, offsets = contour_generator(z=field, fill_type=FillType.OuterOffset).filled(0.5, 2.0)
    return [[pts[offs[i]:offs[i + 1]] - 4 for i in range(len(offs) - 1)] for pts, offs in zip(points, offsets)]


def ring_path(ring, to_m, tol):
    """One ring as SVG path data: an exact circle where it is one, else a polygon."""
    m = to_m(ring)
    cx, cy, r, miss = fit_circle(m)
    if r < 40 and miss < max(0.12, 0.03 * r):
        return (f"M{cx - r:.2f} {cy:.2f}a{r:.2f} {r:.2f} 0 1 0 {2 * r:.2f} 0a{r:.2f} {r:.2f} 0 1 0 {-2 * r:.2f} 0Z",
                (cx, cy, r))
    pts = thin(m, tol)
    return "M" + "L".join(f"{x:.2f} {y:.2f}" for x, y in pts) + "Z", None


def trace(name, ref_dir=None, preview=None):
    recipe = DEFAULTS | RECIPES.get(name, {})
    stadium = json.loads((STADIUM_DIR / f"{name}.json").read_text())
    x0, z0, scale, mw, mh, _, tmap, _ = plan_field_map(collision_triangles(stadium))
    sheet = json.loads((EXTRAS_DIR / f"{name}.paint.json").read_text())
    rgb = np.asarray(Image.open(IMAGE_DIR / sheet["image"]).convert("RGB"), dtype=np.float64)[:mh, :mw] / 255.0
    on_field = np.isin(tmap, PLAN_TYPES)

    def to_px(x, z):
        return (x - x0) * scale - 0.5, (z - z0) * scale - 0.5
    to_px.scale = scale

    def to_m(ring):
        return np.stack([x0 + (ring[:, 0] + 0.5) / scale, z0 + (ring[:, 1] + 0.5) / scale], 1)

    label, colours = sort_areas(rgb, on_field, recipe, to_px)
    label = tidy(label, on_field, recipe["min_area"] * scale * scale)
    if recipe["stripes"]:
        if ref_dir is None:
            print("  no reference folder given: the mown stripes are left out")
        else:
            glbs = sorted((Path(ref_dir) / f"e{PARKS[name][0]}").glob("*.glb"))
            label, colours = mow(label, colours, rgb, recipe, glbs, x0, z0, scale)

    # Areas are stacked commonest first, and each is traced together with
    # everything stacked above it, so neighbours share one outline and no
    # sliver of ground shows between them.
    body, shapes, circles = [], 0, 0
    for i in range(1, len(colours)):
        if not (label == i).any():
            continue
        data = []
        for rings in outlines(label >= i, recipe["soften"]):
            for ring in rings:
                d, circle = ring_path(ring, to_m, 0.04)
                data.append(d)
                circles += circle is not None
            shapes += 1
        if data:
            body.append(f'  <path fill="{colours[i]}" fill-rule="evenodd" d="{" ".join(data)}"/>')
    if recipe["marks"]:
        body += [f"  {e}" for e in find_marks(rgb, on_field, recipe["marks"], to_m, scale)]
    body += [f"  {e}" for e in recipe["extra"]]

    width, height = mw / scale, mh / scale
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0:.3f} {z0:.3f} {width:.3f} {height:.3f}">\n'
           f'  <!-- {name}: the playing field in metres (x across, z from home plate out). '
           f'Written by tools/trace_fields.py. -->\n'
           f'  <rect id="ground" x="{x0:.3f}" y="{z0:.3f}" width="{width:.3f}" height="{height:.3f}" fill="{colours[0]}"/>\n'
           + "\n".join(body) + "\n</svg>\n")
    out = IMAGE_DIR / f"{slug(name)}.svg"
    out.write_text(svg)
    (EXTRAS_DIR / f"{name}.plan.json").write_text(json.dumps(
        {"svg": out.name, "ground": colours[0], "gain": recipe["gain"]}, separators=(",", ":")) + "\n")
    print(f"{name}: {len(colours)} colours {' '.join(colours)}; {shapes} shapes ({circles} circles) "
          f"-> {out.relative_to(IMAGE_DIR.parent.parent)} ({out.stat().st_size // 1024} KB)")
    if preview:
        palette = np.array([rgb_of(c) for c in colours] + [[0.1, 0.1, 0.12]])
        Image.fromarray((palette[label] * 255).astype(np.uint8)).save(Path(preview) / f"{slug(name)}-areas.png")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ref_dir", type=Path, nargs="?",
                    help="the editor's exports (as for bake_paint.py); only the mown stripes need it")
    ap.add_argument("--park", action="append", help="trace only this park (repeatable)")
    ap.add_argument("--preview", help="also write a PNG of the sorted areas into this folder")
    a = ap.parse_args()
    for name in a.park or PARKS:
        trace(name, a.ref_dir, a.preview)
    return 0


if __name__ == "__main__":
    sys.exit(main())
