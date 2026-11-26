// The stadium scene, shared by the live HitRenderer (renderer.js) and the
// fixed-camera stills (render.js / render_stadiums.py). Builds lit geometry
// from the collision triangles, painted with the park's baked picture of the
// real field and walls (tools/bake_paint.py) or, without one, colored by the
// stream-view theme, plus the pieces that make each park read as itself: a
// sky, a horizon, glowing surfaces, stadium lamps.
//
// Anything added here shows up in both places: the visualizer immediately, and
// the stills the next time render_stadiums.py runs.

import * as THREE from 'three';
import { buildFieldPlan } from './fieldplan.js';
import { mergeGeometries, toCreasedNormals } from 'three/addons/utils/BufferGeometryUtils.js';
import { COLLISION_TYPE_KEYS } from './themes.js';

// Pitching coordinate (game z, metres); the mound and its panel ring sit here.
export const MOUND_Z = 18.5;

/** Walk every triangle (strips are unrolled). Stadium data is y-down. */
export function forEachTriangle(json, visit) {
  for (const box of json['Triangle Collections']) {
    for (const coll of box['Triangles']) {
      const pts = coll['Points'];
      if (coll['CollectionType'] === 0) { // singles
        for (let i = 0; i + 2 < pts.length; i += 3) visit(pts[i], pts[i + 1], pts[i + 2], pts[i + 2].CollisionType);
      } else { // strip
        for (let i = 0; i + 2 < pts.length; i++) visit(pts[i], pts[i + 1], pts[i + 2], pts[i + 2].CollisionType);
      }
    }
  }
}

// ---- textures ----

export function makeGlowTexture() {
  const c = document.createElement('canvas');
  c.width = c.height = 128;
  const ctx = c.getContext('2d');
  const g = ctx.createRadialGradient(64, 64, 0, 64, 64, 64);
  g.addColorStop(0, 'rgba(255,255,255,1)');
  g.addColorStop(0.2, 'rgba(255,255,255,0.7)');
  g.addColorStop(0.5, 'rgba(255,255,255,0.18)');
  g.addColorStop(1, 'rgba(255,255,255,0)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 128, 128);
  return new THREE.CanvasTexture(c);
}

export function makeRainbowTexture() {
  const c = document.createElement('canvas');
  c.width = c.height = 128;
  const ctx = c.getContext('2d');
  const g = ctx.createRadialGradient(64, 64, 0, 64, 64, 64);
  const stops = ['#7a2fd4', '#2f55d4', '#2fb8d4', '#2fd45a', '#e8e02f', '#e8862f', '#d42b2b'];
  stops.forEach((color, i) => g.addColorStop(i / (stops.length - 1), color));
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 128, 128);
  return new THREE.CanvasTexture(c);
}

/** A vertical sky gradient (with stars for night themes), usable as scene.background. */
export function makeSkyTexture(theme) {
  const c = document.createElement('canvas');
  c.width = 512; c.height = 512;
  const ctx = c.getContext('2d');
  const g = ctx.createLinearGradient(0, 0, 0, 512);
  g.addColorStop(0, theme.skyTop);
  g.addColorStop(1, theme.skyBottom);
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 512, 512);
  if (theme.stars) {
    let state = 12345;
    const random = () => (state = (state * 1664525 + 1013904223) >>> 0) / 4294967296;
    for (let i = 0; i < 420; i++) {
      const x = random() * 512, y = random() * 300 * random(), r = 0.4 + random() * 1.1;
      ctx.globalAlpha = 0.25 + random() * 0.7;
      ctx.fillStyle = random() > 0.85 ? '#cfe0ff' : '#ffffff';
      ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill();
    }
    ctx.globalAlpha = 1;
  }
  const texture = new THREE.CanvasTexture(c);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

// ---- the park's paint ----

/**
 * json.Paint (tools/bake_paint.py) is { image, size: [w, h], unit, uv: [...] }:
 * a picture of the real park's colours, and for every collision triangle (in
 * forEachTriangle order) three (x, y) texel positions in it, in 1/unit texels.
 * Returns { texture, ready, uv(i) -> [u0, v0, u1, v1, u2, v2] }.
 */
function loadPaint(paint) {
  const { texture, ready } = loadParkPicture(paint.image);
  const sx = 1 / (paint.unit * paint.size[0]), sy = 1 / (paint.unit * paint.size[1]);
  const raw = paint.uv;
  const uv = (i) => [raw[i * 6] * sx, raw[i * 6 + 1] * sy, raw[i * 6 + 2] * sx, raw[i * 6 + 3] * sy, raw[i * 6 + 4] * sx, raw[i * 6 + 5] * sy];
  return { texture, ready, uv };
}

function loadParkPicture(file) {
  let done;
  const ready = new Promise((resolve) => { done = resolve; });
  const url = new URL(`./parks/${file}`, import.meta.url).href;
  const texture = new THREE.TextureLoader().load(url, done, undefined, done);
  texture.flipY = false;
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 4;
  return { texture, ready };
}

// ---- scene pieces ----

/** Adds world-space mowing stripes to the grass (vertex attribute `mow` = 1) of a standard material. */
function withMowStripes(material, strength, cell) {
  material.onBeforeCompile = (shader) => {
    shader.uniforms.uMow = { value: strength };
    shader.uniforms.uCell = { value: cell };
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', '#include <common>\nattribute float mow;\nvarying float vMow;\nvarying vec3 vWorldPos;')
      .replace('#include <worldpos_vertex>', '#include <worldpos_vertex>\nvMow = mow;\nvWorldPos = (modelMatrix * vec4(transformed, 1.0)).xyz;');
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <common>', '#include <common>\nuniform float uMow;\nuniform float uCell;\nvarying float vMow;\nvarying vec3 vWorldPos;')
      .replace('#include <color_fragment>', `#include <color_fragment>
        {
          float bandX = step(0.5, fract(vWorldPos.x / uCell));
          float bandZ = step(0.5, fract(vWorldPos.z / uCell));
          float check = abs(bandX - bandZ);
          diffuseColor.rgb *= 1.0 + uMow * vMow * (check - 0.5) * 2.0;
        }`);
  };
  material.customProgramCacheKey = () => `mow-${strength}-${cell}`;
}

// ---- what lies beyond the park ----

// A small repeatable generator, so a park's backdrop is the same every build.
function seeded(seed) {
  let state = seed >>> 0;
  return () => (state = (state * 1664525 + 1013904223) >>> 0) / 4294967296;
}

/**
 * A range of hills or peaks ringing the park: theme.backdrop.ridges =
 *   [{ radius, height, base, peak, count, seed, jag, y, spread, emissiveStreaks }]
 * `base` and `peak` colour the foot and the crest; `count` is roughly how many
 * peaks go round and `jag` (0-1) how deep the dips between them are.
 * emissiveStreaks: { color, every } hangs a glowing ribbon down the range
 * every n-th peak (Bowser Castle's lava falls).
 */
function buildRidge(ridge, glow, pulsing) {
  const random = seeded(ridge.seed ?? 1);
  const lobes = ridge.count ?? 40;          // roughly how many peaks round the ring
  const n = 144;
  const base = new THREE.Color(ridge.base), peak = new THREE.Color(ridge.peak);
  const positions = [], colors = [], indices = [];
  // The skyline is a few waves laid over each other, so it rolls instead of
  // jumping from one random height to the next.
  const waves = [0.17, 0.41, 1].map((k, i) => ({ f: Math.max(2, Math.round(lobes * k)), p: random() * Math.PI * 2, w: [0.5, 0.32, 0.18][i] }));
  const ring = [];
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2;
    let wave = 0;
    for (const w of waves) wave += w.w * (0.5 + 0.5 * Math.sin(a * w.f + w.p));
    ring.push({ a, r: ridge.radius * (0.97 + 0.06 * Math.sin(a * waves[0].f + 1.3)), h: ridge.height * (1 - (ridge.jag ?? 0.6) * wave) });
  }
  const y0 = ridge.y ?? -20;
  const spread = ridge.spread ?? 0.35;      // how far the foot sits outside the crest
  const at = (p, r, y) => [Math.sin(p.a) * r, y, Math.cos(p.a) * r + 50];
  const streakPos = [];
  // One foot and one crest vertex per peak, shared by the faces either side,
  // so the range shades as rounded hills rather than a ring of shards.
  for (let i = 0; i < n; i++) {
    const p = ring[i], q = ring[(i + 1) % n];
    const top = at(p, p.r, y0 + p.h), nextTop = at(q, q.r, y0 + q.h);
    const foot = at(p, p.r * (1 - spread), y0), nextFoot = at(q, q.r * (1 - spread), y0);
    const cTop = peak, cFoot = base;
    positions.push(...foot, ...top);
    colors.push(cFoot.r, cFoot.g, cFoot.b, cTop.r, cTop.g, cTop.b);
    const f0 = i * 2, t0 = i * 2 + 1, f1 = ((i + 1) % n) * 2, t1 = ((i + 1) % n) * 2 + 1;
    indices.push(f0, f1, t0, f1, t1, t0);
    if (ridge.emissiveStreaks && i % Math.round(ridge.emissiveStreaks.every * n / lobes) === 0) {
      const w = 0.012 * ridge.radius;
      const mid = (u, v, k) => u.map((x, j) => x + (v[j] - x) * k);
      const a0 = mid(top, nextTop, 0.2), a1 = mid(top, nextTop, 0.8);
      const b0 = mid(foot, nextFoot, 0.1), b1 = mid(foot, nextFoot, 0.9);
      for (const v of [a0, b0, a1, b0, b1, a1]) streakPos.push(v[0], v[1] + w * 0.02, v[2] - Math.cos(p.a) * 0.6);
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3));
  geo.setIndex(indices);
  geo.computeVertexNormals();
  const group = new THREE.Group();
  group.add(new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 1, side: THREE.DoubleSide })));
  if (streakPos.length) {
    const sg = new THREE.BufferGeometry();
    sg.setAttribute('position', new THREE.Float32BufferAttribute(streakPos, 3));
    const mat = new THREE.MeshBasicMaterial({ color: ridge.emissiveStreaks.color, side: THREE.DoubleSide, toneMapped: false });
    mat.userData.baseColor = new THREE.Color(ridge.emissiveStreaks.color);
    pulsing.push(mat);
    const streaks = new THREE.Mesh(sg, mat);
    group.add(streaks);
    glow.push(streaks);
  }
  return group;
}

/** Flat-bottomed low-poly clouds: theme.backdrop.clouds = { count, color, y, radius, seed }. */
function buildClouds(clouds) {
  const random = seeded(clouds.seed ?? 5);
  const group = new THREE.Group();
  const mat = new THREE.MeshBasicMaterial({ color: clouds.color || '#ffffff', fog: false, transparent: true, opacity: clouds.opacity ?? 0.92 });
  const puff = new THREE.IcosahedronGeometry(1, 1);
  for (let i = 0; i < (clouds.count ?? 14); i++) {
    const cloud = new THREE.Group();
    const a = random() * Math.PI * 2;
    const r = (clouds.radius ?? 420) * (0.75 + 0.5 * random());
    cloud.position.set(Math.sin(a) * r, (clouds.y ?? 110) * (0.8 + 0.5 * random()), Math.cos(a) * r + 50);
    const size = 14 + 20 * random();
    for (let k = 0; k < 4 + Math.floor(random() * 3); k++) {
      const m = new THREE.Mesh(puff, mat);
      m.position.set((random() - 0.5) * size * 2.6, (random() - 0.2) * size * 0.35, (random() - 0.5) * size);
      m.scale.set(size * (0.6 + random() * 0.6), size * (0.35 + random() * 0.25), size * (0.5 + random() * 0.5));
      cloud.add(m);
    }
    cloud.rotation.y = a;
    group.add(cloud);
  }
  return group;
}

/**
 * Build a park (stream view). options: shadows; paint (default true) draws
 * the park in its baked picture, false in flat colours only.
 * Returns { group, base, glow, pulsing, lights, ready }:
 *   group    everything, to parent under the (x-flipped) world group
 *   base     the lit ground and walls (raycast target for HR truncation)
 *   glow     objects that emit light (lava, lamp glows) — the stills render
 *            these alone for the pulsing overlay
 *   pulsing  emissive materials to pulse each frame (userData.baseColor)
 *   lights   the lamps' point lights
 *   ready    resolves once the park's paint has loaded (draw again then)
 */
// the kinds of ground a field plan covers (tools/trace_fields.py PLAN_TYPES)
const PLAN_KEYS = new Set(['grass', 'dirt', 'rough']);

export function buildStadium(json, theme, { shadows = false, paint: wantPaint = true } = {}) {
  const group = new THREE.Group();
  const glow = [];
  const pulsing = [];
  const lights = [];

  // Ground and walls are collected separately: the collision mesh is a soup of
  // triangles wound both ways, and shading each one by its own normal makes
  // every panel of the floor visible. Ground faces all get a straight-up
  // normal so a surface reads as one surface; walls share vertices so they
  // shade smoothly.
  const ground = { positions: [], colors: [], mow: [], uvs: [] };
  const walls = { positions: [], colors: [], mow: [], uvs: [] };
  const emissivePositions = {};
  const edge1 = new THREE.Vector3(), edge2 = new THREE.Vector3();

  // theme.moundPanels: repaint the zig-zag grass-typed panels ringing the
  // mound (Wario Palace). The green base pads share the same collision type
  // ~19 m out, so membership is by triangle-centroid distance from the mound
  // center, not by type alone — the pads keep the palette green.
  const mp = theme.moundPanels;
  const mpColor = mp ? new THREE.Color(mp.color) : null;
  const mpR2 = mp ? (mp.radius ?? 13) ** 2 : 0;

  const paint = wantPaint && json.Paint && theme.paint !== false ? loadPaint(json.Paint) : null;
  // Collision the game never draws (a wall that only keeps the ball in): left out of every look.
  const hidden = new Set(json.Paint?.hidden || []);
  // theme.hide: kinds of surface a park draws some other way (DK Jungle's foul poles are vines)
  const hideKeys = new Set(theme.hide || []);
  // The colours-only look: json.Colours (tools/bake_paint.py) is { palette,
  // index: per triangle, a palette entry for an out-of-play surface or -1 }.
  // Surfaces, not triangles, carry the colour, so a wall is one colour end to end.
  const flat = !paint && json.Colours ? json.Colours : null;
  // The game's textures carry its lighting baked dark; we light the park
  // ourselves, so the paint is lifted by theme.paint.gain (and tinted).
  const paintColor = new THREE.Color(theme.paint?.tint || '#ffffff').multiplyScalar(theme.paint?.gain ?? 1.6);

  const surfaceColor = (t) => {
    const key = COLLISION_TYPE_KEYS[t & 0x0f];
    const c = new THREE.Color(theme.palette[key] || '#ff00ff');
    if ((t & 0xf0) === 0x80) c.multiplyScalar(theme.foulMult);
    return c;
  };

  const flatColors = flat ? flat.palette.map((hex) => new THREE.Color(hex).multiply(paintColor)) : null;

  // The colours look draws the playing field from the park's plan (json.Plan,
  // tools/trace_fields.py): the ground in one colour, the true shapes of the
  // dirt, pads, paths and stripes laid over it as geometry. The plan's colours
  // already hold the day theme's paint gain; `planTint` is what this theme adds.
  let plan = null, planGround = null;
  if (!paint && json.Plan && theme.paint !== false) {
    const planTint = new THREE.Color(theme.paint?.tint || '#ffffff').multiplyScalar((theme.paint?.gain ?? 1.6) / (json.Plan.gain || 1));
    plan = buildFieldPlan(json.Plan, { tint: planTint, shadows });
    planGround = new THREE.Color(json.Plan.ground).multiply(planTint);
    group.add(plan.group);
  }

  let index = -1;
  forEachTriangle(json, (pa, pb, pc, collisionType) => {
    index++;
    if (hidden.has(index)) return;
    const tri = [pa, pb, pc].map(p => [p.Point.X, -p.Point.Y, p.Point.Z]); // y-down → y-up
    const key = COLLISION_TYPE_KEYS[collisionType & 0x0f];
    if (hideKeys.has(key)) return;
    const emissive = theme.emissive[key];
    if (emissive) {
      (emissivePositions[key] ||= []).push(...tri[0], ...tri[1], ...tri[2]);
      return;
    }
    edge1.set(tri[1][0] - tri[0][0], tri[1][1] - tri[0][1], tri[1][2] - tri[0][2]);
    edge2.set(tri[2][0] - tri[0][0], tri[2][1] - tri[0][1], tri[2][2] - tri[0][2]);
    const normal = edge1.cross(edge2).normalize();
    const isGround = Math.abs(normal.y) > 0.5;
    const bucket = isGround ? ground : walls;
    const cx = (tri[0][0] + tri[1][0] + tri[2][0]) / 3, cz = (tri[0][2] + tri[1][2] + tri[2][2]) / 3;
    const uv = paint ? paint.uv(index) : [0, 0, 0, 0, 0, 0];
    const order = [0, 1, 2];
    // Make the ground face up and the walls face the field (centre ≈ z 50), so
    // the double-sided material shades them alike.
    const facesIn = isGround ? normal.y > 0 : normal.x * (0 - cx) + normal.z * (50 - cz) > 0;
    if (!facesIn) order.reverse();
    let c = paintColor, isGrass = 0;
    if (flat && flat.index[index] >= 0) {
      c = flatColors[flat.index[index]];
    } else if (planGround && PLAN_KEYS.has(key)) {
      c = planGround;                                  // the field plan's shapes are laid over this
    } else if (!paint) {
      c = surfaceColor(collisionType);
      if (mpColor && key === 'grass' && cx * cx + (cz - MOUND_Z) ** 2 < mpR2) c = mpColor;
      isGrass = key === 'grass' || key === 'rough' ? 1 : 0;
    }
    for (const k of order) {
      bucket.positions.push(...tri[k]);
      bucket.colors.push(c.r, c.g, c.b);
      bucket.mow.push(isGrass);
      bucket.uvs.push(uv[k * 2], uv[k * 2 + 1]);
    }
  });

  const toGeometry = (bucket) => {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(bucket.positions, 3));
    g.setAttribute('color', new THREE.Float32BufferAttribute(bucket.colors, 3));
    g.setAttribute('mow', new THREE.Float32BufferAttribute(bucket.mow, 1));
    g.setAttribute('uv', new THREE.Float32BufferAttribute(bucket.uvs, 2));
    return g;
  };
  const groundGeo = toGeometry(ground);
  const up = new Float32Array(ground.positions.length);
  for (let i = 1; i < up.length; i += 3) up[i] = 1;
  groundGeo.setAttribute('normal', new THREE.BufferAttribute(up, 3));
  // walls: smooth round a curve, crisp at a corner
  const wallGeo = toCreasedNormals(toGeometry(walls), Math.PI / 5);
  const geo = mergeGeometries([groundGeo, wallGeo], false) || groundGeo;

  const baseMaterial = new THREE.MeshStandardMaterial({ vertexColors: true, side: THREE.DoubleSide, roughness: 0.92, metalness: 0 });
  if (paint) baseMaterial.map = paint.texture;
  else if (theme.mow && !plan) withMowStripes(baseMaterial, theme.mow, theme.mowCell || 14);
  const base = new THREE.Mesh(geo, baseMaterial);
  base.castShadow = base.receiveShadow = shadows;
  group.add(base);

  // The ground beyond the collision data, so the park does not float in the
  // sky. theme.backdrop.sea makes it a glowing sea (lava) instead of land.
  const backdrop = theme.backdrop || {};
  const seaGlow = backdrop.sea?.glow;
  const horizonMat = seaGlow
    ? new THREE.MeshBasicMaterial({ color: backdrop.sea.color, toneMapped: false })
    : new THREE.MeshStandardMaterial({ color: backdrop.sea?.color || theme.horizon || theme.palette.oob, roughness: backdrop.sea ? 0.35 : 1, metalness: 0 });
  const horizon = new THREE.Mesh(new THREE.CircleGeometry(1400, 64), horizonMat);
  horizon.rotation.x = -Math.PI / 2;
  horizon.position.y = theme.horizonY ?? -0.6;
  horizon.receiveShadow = shadows && !seaGlow;
  group.add(horizon);
  if (seaGlow) {
    horizonMat.userData.baseColor = new THREE.Color(backdrop.sea.color);
    pulsing.push(horizonMat);
    glow.push(horizon);
  }
  for (const ridge of backdrop.ridges || []) group.add(buildRidge(ridge, glow, pulsing));
  if (backdrop.clouds) group.add(buildClouds(backdrop.clouds));

  for (const [key, pos] of Object.entries(emissivePositions)) {
    const hex = theme.emissive[key];
    const eg = new THREE.BufferGeometry();
    eg.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    const mat = new THREE.MeshBasicMaterial({ color: hex, side: THREE.DoubleSide, toneMapped: false });
    mat.userData.baseColor = new THREE.Color(hex);
    pulsing.push(mat);
    const mesh = new THREE.Mesh(eg, mat);
    group.add(mesh);
    glow.push(mesh);
  }

  for (const d of theme.decals || []) {
    const mat = d.color === 'rainbow'
      ? new THREE.MeshBasicMaterial({ map: makeRainbowTexture(), side: THREE.DoubleSide })
      : new THREE.MeshBasicMaterial({ color: d.color, side: THREE.DoubleSide });
    const pad = new THREE.Mesh(new THREE.CircleGeometry(d.r, 48), mat);
    pad.rotation.x = -Math.PI / 2;
    pad.position.set(d.x, 0.06, d.z);
    group.add(pad);
  }

  // Lamps: a point light plus a soft glow sprite where the fixture sits.
  if (theme.lamps?.length) {
    const glowTexture = makeGlowTexture();
    for (const lamp of theme.lamps) {
      const light = new THREE.PointLight(lamp.color, lamp.intensity, lamp.distance || 0, lamp.decay ?? 2);
      light.position.set(lamp.x, lamp.y, lamp.z);
      if (shadows) {
        light.castShadow = true;
        light.shadow.mapSize.set(1024, 1024);
        light.shadow.bias = -0.002;
        light.shadow.normalBias = 0.4;
        light.shadow.camera.far = 400;
      }
      group.add(light);
      lights.push(light);
      if (lamp.glow !== 0) {
        const sprite = new THREE.Sprite(new THREE.SpriteMaterial({
          map: glowTexture, color: lamp.color, transparent: true, depthWrite: false,
          blending: THREE.AdditiveBlending, opacity: 0.7,
        }));
        const size = lamp.glow || 14;
        sprite.scale.set(size, size, 1);
        sprite.position.copy(light.position);
        group.add(sprite);
        glow.push(sprite);
      }
    }
  }

  return { group, base, glow, pulsing, lights, ready: (paint || plan)?.ready ?? Promise.resolve() };
}

/** Point the scene's sky, fog, and key lights at a theme (stream view). */
export function applyEnvironment(scene, hemi, sun, theme) {
  if (scene.background?.dispose) scene.background.dispose();
  scene.background = makeSkyTexture(theme);
  scene.fog = new THREE.FogExp2(new THREE.Color(theme.fog), theme.fogDensity);
  hemi.color.set(theme.hemi.sky);
  hemi.groundColor.set(theme.hemi.ground);
  hemi.intensity = theme.hemi.intensity;
  sun.color.set(theme.sun.color);
  sun.intensity = theme.sun.intensity;
  // pushed out so the whole park sits inside the shadow frustum
  sun.position.set(...theme.sun.position).multiplyScalar(2);
}

/** Configure a directional light to throw shadows over the whole park. */
export function setupSunShadows(sun, mapSize = 2048) {
  sun.castShadow = true;
  sun.shadow.mapSize.set(mapSize, mapSize);
  Object.assign(sun.shadow.camera, { left: -190, right: 190, top: 190, bottom: -190, near: 10, far: 600 });
  sun.shadow.camera.updateProjectionMatrix(); // required after resizing the frustum
  sun.shadow.bias = -0.0004;
  sun.shadow.normalBias = 0.6;
  sun.target.position.set(0, 0, 50);
}

/** Advance the glow pulse (called once per frame). */
export function pulseGlow(pulsing, now, amount = 0.18) {
  const pulse = 1 - amount + amount * Math.sin(now / 280);
  for (const mat of pulsing) mat.color.copy(mat.userData.baseColor).multiplyScalar(pulse);
}

// The fixed camera for the stills: behind home plate, up in the stands. The
// stills carry their projection matrix so things can be pinned on the picture,
// which makes the camera part of the manifest.
export const RENDER_CAMERA = {
  position: [0, 80, -100],
  target: [0, 0, 42],
  fov: 44,
  width: 1400,
  height: 1050,
};
