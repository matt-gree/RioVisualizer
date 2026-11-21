// What stands on the field besides the field: Thwomps, Chain Chomps, Piranha
// Plants, floating blocks, star pads, lava pools, cannons, panels.
//
// Everything here is drawn from the park sheet (stadium JSON "Park", written by
// tools/build_parks.py): the same positions and constants the Python ball
// physics uses, so what is drawn is where the ball actually collides. The
// models are built here from plain shapes, in the visualizer's flat-coloured
// style, to the shape and colours the game gives each one (a Thwomp's
// saw-toothed stone, the copper honeycomb over Bowser's lava, Toy Field's
// tinted plates); where an outline or colour is data, it comes from the sheet.
//
//   const hz = buildHazards(json.Park, theme, { shadows });
//   group.add(hz.group);
//   hz.setEvents(path.events);        // what the ball did, from the sim
//   hz.update(nowMs, playFrame);      // every rendered frame; playFrame is the
//                                     // shot's frame (60 fps) or null
//
// Hazards idle on the wall clock (a Thwomp bobs, a tornado turns, fireballs
// rise from the grates on the game's timing). During a shot, the sim's events
// drive them by frame so the Thwomp drops when the game says it drops and the
// plant spits on the frame the ball leaves it.
//
// Coordinates are game coordinates (y up); the caller parents the group under
// the x-flipped world group.

import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';

const TAU = Math.PI * 2;
const rad = (deg) => (deg * Math.PI) / 180;

function mat(color, extra = {}) {
  return new THREE.MeshStandardMaterial({ color, roughness: 0.85, metalness: 0, flatShading: true, ...extra });
}
function glowMat(color, extra = {}) {
  return new THREE.MeshBasicMaterial({ color, toneMapped: false, ...extra });
}
function mesh(geo, material, shadows) {
  const m = new THREE.Mesh(geo, material);
  m.castShadow = m.receiveShadow = !!shadows;
  return m;
}

// A square canvas with one glyph or word on it, for blocks and panels.
function labelTexture(text, { bg, fg, border = null, size = 128, font = 700 } = {}) {
  const c = document.createElement('canvas');
  c.width = c.height = size;
  const ctx = c.getContext('2d');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, size, size);
  if (border) {
    ctx.strokeStyle = border;
    ctx.lineWidth = size * 0.08;
    ctx.strokeRect(size * 0.04, size * 0.04, size * 0.92, size * 0.92);
  }
  ctx.fillStyle = fg;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  let px = size * 0.7;
  ctx.font = `${font} ${px}px "Arial Rounded MT Bold", "Trebuchet MS", sans-serif`;
  const width = ctx.measureText(text).width;
  if (width > size * 0.8) {
    px *= (size * 0.8) / width;
    ctx.font = `${font} ${px}px "Arial Rounded MT Bold", "Trebuchet MS", sans-serif`;
  }
  ctx.fillText(text, size / 2, size / 2 + px * 0.04);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

function starShape(outer, inner) {
  const s = new THREE.Shape();
  for (let i = 0; i < 10; i++) {
    const r = i % 2 ? inner : outer;
    const a = (i / 10) * TAU + Math.PI / 2;
    if (i === 0) s.moveTo(Math.cos(a) * r, Math.sin(a) * r); else s.lineTo(Math.cos(a) * r, Math.sin(a) * r);
  }
  s.closePath();
  return s;
}

// A soft dark disc under something that floats or moves (shadow maps are baked
// once per park, so moving things cannot use them).
function blobShadow(radius, opacity = 0.32) {
  const m = new THREE.Mesh(new THREE.CircleGeometry(radius, 24),
    new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity, depthWrite: false }));
  m.rotation.x = -Math.PI / 2;
  return m;
}

// ---- one builder per kind: (spec, ctx) -> actor ----------------------------
// An actor is { object, idle?(t), play?(frame, events), reset?() } where t is
// seconds on the wall clock and frame is the shot's frame.

function buildPalm(spec, { shadows, theme }) {
  const g = new THREE.Group();
  const trunkMat = mat(theme.props?.trunk || '#8a6a45');
  const leafMat = mat(theme.props?.leaf || '#3f9a3c', { side: THREE.DoubleSide });
  const height = 9 * (spec.scale || 1);
  let y = 0, lean = 0;
  for (let i = 0; i < 5; i++) {
    const seg = mesh(new THREE.CylinderGeometry(0.34 - i * 0.03, 0.42 - i * 0.03, height / 5, 7), trunkMat, shadows);
    seg.position.set(lean, y + height / 10, 0);
    seg.rotation.z = -0.07 * i;
    g.add(seg);
    y += height / 5;
    lean += 0.07 * i * (height / 5);
  }
  const crown = new THREE.Group();
  crown.position.set(lean, y, 0);
  for (let i = 0; i < 7; i++) {
    const frond = mesh(new THREE.ConeGeometry(0.9, 5.2, 4), leafMat, shadows);
    frond.scale.set(1, 1, 0.22);
    frond.geometry.translate(0, 2.6, 0);
    const holder = new THREE.Group();
    holder.rotation.y = (i / 7) * TAU;
    frond.rotation.z = -1.95;
    holder.add(frond);
    crown.add(holder);
  }
  g.add(crown);
  g.position.set(...spec.pos);
  g.rotation.y = rad(spec.yaw || 0);
  return { object: g, idle: (t) => { crown.rotation.z = Math.sin(t * 0.8 + spec.pos[0]) * 0.05; } };
}

// A Thwomp as the game carves it: a blue-grey stone block with a saw-toothed
// rim all the way round and a scowl sunk into its face.
function buildThwomp(spec, { shadows, theme }) {
  const g = new THREE.Group();
  const stoneColor = new THREE.Color(theme.props?.thwomp || '#7f8a92');
  const stone = mat(stoneColor);
  const recess = mat(stoneColor.clone().multiplyScalar(0.45));
  const dark = mat('#1d2024');
  const pale = mat(stoneColor.clone().lerp(new THREE.Color('#ffffff'), 0.45));
  const W = 10.2, H = 11.8, D = 8.3;                    // its collision box
  const body = mesh(new THREE.BoxGeometry(W - 1.4, H - 1.4, D), stone, shadows);
  body.position.y = H / 2;
  g.add(body);
  // the saw-toothed rim: stubby pyramids along all four edges
  const tooth = new THREE.ConeGeometry(0.95, 1.5, 4);
  tooth.rotateY(Math.PI / 4);
  tooth.scale(1, 1, D / 1.6);
  const rim = (x, y, turn) => {
    const t = mesh(tooth, stone, shadows);
    t.position.set(x, y, 0);
    t.rotation.z = turn;
    g.add(t);
  };
  for (let i = 0; i < 6; i++) {
    const x = -W / 2 + 1.35 + i * ((W - 2.7) / 5);
    rim(x, H - 0.3, 0);
    rim(x, 0.3, Math.PI);
  }
  for (let i = 0; i < 7; i++) {
    const y = 1.3 + i * ((H - 2.6) / 6);
    rim(-W / 2 + 0.3, y, Math.PI / 2);
    rim(W / 2 - 0.3, y, -Math.PI / 2);
  }
  // the face, on the side toward the field (-z)
  const face = new THREE.Group();
  face.position.set(0, H / 2, -D / 2 - 0.05);
  const slab = (w, h, material, x, y, z = 0, turn = 0) => {
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, 0.16), material);
    m.position.set(x, y, z);
    m.rotation.z = turn;
    face.add(m);
    return m;
  };
  for (const sx of [-1, 1]) {
    slab(3.3, 2.1, recess, sx * 2.05, 1.75, 0, sx * 0.3);           // the eye socket, slanted to a scowl
    slab(3.7, 0.75, dark, sx * 2.15, 2.85, -0.03, sx * 0.42);       // brow
    const eye = new THREE.Mesh(new THREE.CircleGeometry(0.78, 14), glowMat('#eef0ea', { side: THREE.DoubleSide }));
    eye.position.set(sx * 1.75, 1.45, -0.1);
    const pupil = new THREE.Mesh(new THREE.CircleGeometry(0.34, 10), glowMat('#101214', { side: THREE.DoubleSide }));
    pupil.position.set(sx * 1.55, 1.35, -0.13);
    face.add(eye, pupil);
  }
  slab(6.6, 2.7, recess, 0, -2.35);                                 // the mouth
  for (let row = 0; row < 2; row++) for (let i = 0; i < 5; i++) {
    slab(1.05, 0.95, pale, -2.5 + i * 1.25, -1.78 - row * 1.14, -0.05);
  }
  g.add(face);
  g.position.set(...spec.pos);
  // its face (local -z) looks down at the infield
  g.rotation.y = Math.atan2(spec.pos[0], spec.pos[2] - 30);
  const homeY = spec.pos[1];
  const s = spec.slam;

  // thwomp_slamControl: rise, drop, sit, climb back — by frames since the trigger
  const slamY = (f, fall) => {
    if (f < s.riseFrames) return homeY + s.rise * (f / s.riseFrames);
    const top = homeY + s.rise;
    const fallFrames = Math.ceil((top - s.floorY) / fall);
    if (f < s.riseFrames + fallFrames) return Math.max(s.floorY, top - fall * (f - s.riseFrames));
    const sat = s.riseFrames + fallFrames + s.holdFrames;
    if (f < sat) return s.floorY;
    return Math.min(homeY, s.floorY + s.returnSpeed * (f - sat));
  };
  return {
    object: g,
    idle: (t) => { g.position.y = homeY + Math.sin(t * 1.3 + spec.pos[0]) * 0.25; },
    play: (frame, events) => {
      const slam = events.find((e) => e.result === 'slam');
      if (slam && frame >= slam.frame) g.position.y = slamY(frame - slam.frame, slam.fall || 3);
    },
  };
}

// Star pads. Bowser Castle's is a stone slab with a pale star, ringed like a
// Koopa shell: a green band with orange spikes. Wario Palace's is a star
// pressed into the sand.
function buildStarPad(spec, { theme }) {
  const g = new THREE.Group();
  const sand = !!spec.sand;
  const flat = (geo, color, z, basic = false) => {
    const m = new THREE.Mesh(geo, basic ? glowMat(color, { side: THREE.DoubleSide })
      : new THREE.MeshStandardMaterial({ color, roughness: 0.9, side: THREE.DoubleSide }));
    m.position.z = z;
    g.add(m);
    return m;
  };
  let star;
  if (sand) {
    // pressed into the sand: a darker groove round a paler star
    flat(new THREE.ShapeGeometry(starShape(2.95, 1.3)), theme.props?.sandPad || '#b08d55', 0.01);
    star = flat(new THREE.ShapeGeometry(starShape(2.45, 1.08)), theme.props?.sandStar || '#e6d3a0', 0.03);
  } else {
    flat(new THREE.RingGeometry(2.55, 3.25, 28), theme.props?.padRing || '#3f8f2c', 0.01);
    const spike = new THREE.Shape();
    spike.moveTo(-0.52, 0); spike.lineTo(0.52, 0); spike.lineTo(0, 1.0); spike.closePath();
    const spikeGeo = new THREE.ShapeGeometry(spike);
    for (let i = 0; i < 8; i++) {
      const a = (i / 8) * TAU;
      const m = flat(spikeGeo, theme.props?.padSpike || '#f0a024', 0.02);
      m.position.set(Math.sin(a) * 3.0, Math.cos(a) * 3.0, 0.02);
      m.rotation.z = -a;
    }
    flat(new THREE.CircleGeometry(2.6, 28), theme.props?.pad || '#7d7658', 0.015);
    star = flat(new THREE.ShapeGeometry(starShape(2.15, 0.95)), theme.props?.padStar || '#e2cf8c', 0.03, true);
  }
  const starMat = star.material;
  starMat.userData.baseColor = starMat.color.clone();
  if (spec.upright) {
    g.rotation.y = rad(spec.yaw || 0) + Math.PI;     // faces the field
  } else {
    g.rotation.x = -Math.PI / 2;                     // lies on the ground
  }
  g.position.set(spec.pos[0], spec.upright ? spec.pos[1] : Math.max(spec.pos[1], 0) + 0.05, spec.pos[2]);
  return {
    object: g, pulse: starMat,
    play: (frame, events) => {
      const hit = events.find((e) => e.type === 'star');
      const since = hit ? frame - hit.frame : -1;
      // the pad is spent once a ball has claimed its star
      star.visible = since < 30;
      if (since >= 0 && since < 30) star.scale.setScalar(1 + since / 12);
      else star.scale.setScalar(1);
    },
    reset: () => { star.visible = true; star.scale.setScalar(1); },
  };
}

/**
 * Lava seen through a honeycomb grate: copper bars with a rivet at every
 * joint. The pattern is drawn in world space, so it keeps its shape whatever
 * the pool's triangles are. grate: { cell, width, color, rivet } in metres.
 */
function grateMaterial(lava, grate = {}) {
  const material = glowMat(lava, { side: THREE.DoubleSide });
  material.onBeforeCompile = (shader) => {
    shader.uniforms.uGrateCell = { value: grate.cell ?? 1.1 };
    shader.uniforms.uGrateWidth = { value: grate.width ?? 0.24 };
    shader.uniforms.uGrateColor = { value: new THREE.Color(grate.color || '#9a6238') };
    shader.uniforms.uRivetColor = { value: new THREE.Color(grate.rivet || '#4f5258') };
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', '#include <common>\nvarying vec3 vGratePos;')
      .replace('#include <begin_vertex>', '#include <begin_vertex>\nvGratePos = (modelMatrix * vec4(position, 1.0)).xyz;');
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <common>', `#include <common>
        uniform float uGrateCell; uniform float uGrateWidth; uniform vec3 uGrateColor; uniform vec3 uRivetColor;
        varying vec3 vGratePos;
        // position inside the hexagon p falls in (hexagons 1 across flats), folded to one corner
        vec2 hexLocal(vec2 p) {
          const vec2 s = vec2(1.0, 1.7320508);
          vec4 c = floor(vec4(p, p - vec2(0.5, 0.8660254)) / s.xyxy) + 0.5;
          vec4 h = vec4(p - c.xy * s, p - (c.zw + 0.5) * s);
          return abs(dot(h.xy, h.xy) < dot(h.zw, h.zw) ? h.xy : h.zw);
        }`)
      .replace('#include <color_fragment>', `#include <color_fragment>
        {
          vec2 q = hexLocal(vGratePos.xz / uGrateCell);
          float edge = (0.5 - max(dot(q, vec2(0.5, 0.8660254)), q.x)) * uGrateCell;
          float joint = min(distance(q, vec2(0.0, 0.57735)), distance(q, vec2(0.5, 0.288675))) * uGrateCell;
          float aa = fwidth(edge) + 0.0001;
          float bar = 1.0 - smoothstep(uGrateWidth * 0.5 - aa, uGrateWidth * 0.5 + aa, edge);
          float rivet = 1.0 - smoothstep(uGrateWidth * 0.62 - aa, uGrateWidth * 0.62 + aa, joint);
          // the lava is hottest in the middle of each opening
          float heat = 0.72 + 0.4 * smoothstep(0.0, 0.4 * uGrateCell, edge);
          vec3 grate = mix(uGrateColor * (0.75 + 0.5 * smoothstep(0.0, uGrateWidth * 0.5, edge)), uRivetColor, rivet);
          diffuseColor.rgb = mix(diffuseColor.rgb * heat, grate, max(bar, rivet));
        }`);
  };
  material.customProgramCacheKey = () => `grate-${grate.cell}-${grate.width}-${grate.color}-${grate.rivet}`;
  return material;
}

// A lava pool under its grate. spec.tris is the pool's own outline from the
// park model, as flat [x, z] triangles; the ball treats it as solid floor.
// Round it runs the riveted copper band the game frames each pool with.
function buildLavaPool(spec, { glow, pulsing, theme }) {
  const g = new THREE.Group();
  const t = spec.tris;
  const positions = [];
  for (let i = 0; i < t.length; i += 2) positions.push(t[i], 0.05, t[i + 1]);
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  const lavaMat = grateMaterial(theme.props?.lava || '#ff6410', { color: theme.props?.grate, rivet: theme.props?.rivet });
  lavaMat.userData.baseColor = lavaMat.color.clone();
  pulsing.push(lavaMat);
  const pool = new THREE.Mesh(geo, lavaMat);
  glow.push(pool);
  g.add(pool);

  // the outline: edges that belong to one triangle only
  const key = (x, z) => `${x.toFixed(2)},${z.toFixed(2)}`;
  const edges = new Map();
  let cx = 0, cz = 0;
  for (let i = 0; i < t.length; i += 6) {
    for (let k = 0; k < 3; k++) {
      const a = [t[i + k * 2], t[i + k * 2 + 1]], b = [t[i + ((k + 1) % 3) * 2], t[i + ((k + 1) % 3) * 2 + 1]];
      const id = [key(...a), key(...b)].sort().join('|');
      if (edges.has(id)) edges.set(id, null); else edges.set(id, [a, b]);
      cx += a[0]; cz += a[1];
    }
  }
  cx /= t.length / 2; cz /= t.length / 2;
  const BAND = 0.95, rim = [], studs = [];
  for (const edge of edges.values()) {
    if (!edge) continue;
    const [a, b] = edge;
    // push the edge outward, away from the pool's middle
    let nx = b[1] - a[1], nz = -(b[0] - a[0]);
    const len = Math.hypot(nx, nz) || 1;
    nx /= len; nz /= len;
    if (nx * ((a[0] + b[0]) / 2 - cx) + nz * ((a[1] + b[1]) / 2 - cz) < 0) { nx = -nx; nz = -nz; }
    const a2 = [a[0] + nx * BAND, a[1] + nz * BAND], b2 = [b[0] + nx * BAND, b[1] + nz * BAND];
    for (const v of [a, b, a2, b, b2, a2]) rim.push(v[0], 0.06, v[1]);
    studs.push([a[0] + nx * BAND * 0.5, a[1] + nz * BAND * 0.5]);
    for (let d = 2.2; d < len - 1; d += 2.2) {
      studs.push([a[0] + (b[0] - a[0]) * d / len + nx * BAND * 0.5, a[1] + (b[1] - a[1]) * d / len + nz * BAND * 0.5]);
    }
  }
  const copper = new THREE.MeshStandardMaterial({ color: theme.props?.grate || '#9a6238', roughness: 0.6, metalness: 0.25, side: THREE.DoubleSide });
  const rimGeo = new THREE.BufferGeometry();
  rimGeo.setAttribute('position', new THREE.Float32BufferAttribute(rim, 3));
  rimGeo.computeVertexNormals();
  g.add(new THREE.Mesh(rimGeo, copper));
  // a round cap at each corner closes the gaps between the straight runs, and a stud sits on each
  const capGeo = new THREE.CircleGeometry(BAND, 14);
  capGeo.rotateX(-Math.PI / 2);
  const corners = new Set();
  for (const edge of edges.values()) if (edge) for (const v of edge) corners.add(key(...v));
  for (const c of corners) {
    const [x, z] = c.split(',').map(Number);
    const cap = new THREE.Mesh(capGeo, copper);
    cap.position.set(x, 0.045, z);
    g.add(cap);
  }
  const studGeo = new THREE.SphereGeometry(0.2, 8, 5, 0, TAU, 0, Math.PI / 2);
  const studMat = mat(theme.props?.rivet || '#4f5258', { flatShading: false, metalness: 0.4, roughness: 0.5 });
  for (const [x, z] of studs) {
    const stud = new THREE.Mesh(studGeo, studMat);
    stud.position.set(x, 0.06, z);
    g.add(stud);
  }
  return { object: g };
}

// flameControl: each grate waits rng(240)+1 frames, then lobs a fireball that
// rises to ~10 m and lands 9-12 m away. Visual only — a fireball never moves
// the ball (it stuns fielders).
function buildFireGrate(spec, { glow, glowTexture }) {
  const g = new THREE.Group();
  const ball = new THREE.Mesh(new THREE.SphereGeometry(1.15, 12, 10), glowMat('#ffb020'));
  const halo = new THREE.Sprite(new THREE.SpriteMaterial({
    map: glowTexture, color: '#ff6a10', transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0.85,
  }));
  halo.scale.set(7, 7, 1);
  ball.add(halo);
  ball.visible = false;
  g.add(ball);
  glow.push(ball);
  let seed = (Math.abs(spec.pos[0]) * 131 + spec.pos[2] * 17) | 0;
  const rng = (max) => { seed = (seed * 5 + 1) % 32768; return seed % max; };   // the stadium LCG
  let nextAt = (rng(spec.maxIdle) + 1) / 60;
  let flight = null;
  return {
    object: g,
    idle: (t) => {
      if (!flight && t >= nextAt) {
        const heading = rad(spec.angleBase + rng(spec.angleSpread));
        const speed = spec.speeds[rng(3)];
        flight = { t0: t, vx: Math.cos(heading) * speed, vz: Math.sin(heading) * speed };
      }
      if (!flight) return;
      const f = (t - flight.t0) * 60;
      const y = spec.pos[1] + spec.launchVy * f - 0.5 * spec.gravity * f * f;
      if (y < spec.pos[1] - 0.5 && f > 10) {
        flight = null;
        ball.visible = false;
        nextAt = t + (rng(spec.maxIdle) + 1) / 60;
        return;
      }
      ball.visible = y > -1;
      ball.position.set(spec.pos[0] + flight.vx * f, y, spec.pos[2] + flight.vz * f);
      ball.scale.setScalar(1 + 0.12 * Math.sin(t * 22));
    },
  };
}

function buildChomp(spec, { shadows }) {
  const g = new THREE.Group();
  const body = new THREE.Group();
  const R = 4.2;
  const shell = mesh(new THREE.SphereGeometry(R, 20, 14), new THREE.MeshStandardMaterial({ color: '#17171c', roughness: 0.35, metalness: 0.2 }), shadows);
  body.add(shell);
  // lit, not glowing: a glowing white blooms the grin into a blob
  const white = new THREE.MeshStandardMaterial({ color: '#f2efe6', roughness: 0.6, emissive: '#f2efe6', emissiveIntensity: 0.22 });
  for (const sx of [-1, 1]) {
    const eye = new THREE.Mesh(new THREE.SphereGeometry(0.95, 12, 8), white);
    eye.position.set(R * 0.72, R * 0.42, sx * R * 0.38);
    const pupil = new THREE.Mesh(new THREE.SphereGeometry(0.42, 8, 6), new THREE.MeshBasicMaterial({ color: '#101014' }));
    pupil.position.set(R * 0.92, R * 0.44, sx * R * 0.36);
    body.add(eye, pupil);
  }
  // a grin of teeth round the front
  const jaw = new THREE.Group();
  for (let i = -4; i <= 4; i++) {
    const a = (i / 4) * 1.05;
    for (const sy of [-1, 1]) {
      const tooth = new THREE.Mesh(new THREE.ConeGeometry(0.42, 1.1, 4), white);
      tooth.position.set(Math.cos(a) * R * 0.97, -R * 0.12 + sy * 0.5, Math.sin(a) * R * 0.97);
      tooth.rotation.z = sy > 0 ? Math.PI : 0;
      jaw.add(tooth);
    }
  }
  body.add(jaw);
  body.position.y = spec.bite.centerY;
  g.add(body);
  // chain to the stake
  const linkGeo = new THREE.TorusGeometry(0.55, 0.16, 6, 10);
  const linkMat = mat('#3a3a44', { metalness: 0.4, roughness: 0.5 });
  const links = [];
  for (let i = 0; i < 8; i++) { const l = mesh(linkGeo, linkMat, false); links.push(l); g.add(l); }
  const post = mesh(new THREE.CylinderGeometry(0.45, 0.6, 2.2, 8), mat('#6b5a44'), shadows);
  const shadow = blobShadow(R * 0.95);
  g.add(post, shadow);

  const home = new THREE.Vector3(...spec.pos);
  const stake = new THREE.Vector3(...spec.stake);
  const cur = home.clone();
  const place = () => {
    body.position.set(cur.x, cur.y + spec.bite.centerY, cur.z);
    shadow.position.set(cur.x, 0.05, cur.z);
    post.position.set(stake.x, 1.1, stake.z);
    for (let i = 0; i < links.length; i++) {
      const k = (i + 0.5) / links.length;
      const sag = Math.sin(k * Math.PI) * 1.6;
      links[i].position.set(stake.x + (cur.x - stake.x) * k, 0.9 + (cur.y + spec.bite.centerY - 2.6) * k - sag + 1.2, stake.z + (cur.z - stake.z) * k);
      links[i].rotation.set(i % 2 ? Math.PI / 2 : 0, Math.atan2(cur.x - stake.x, cur.z - stake.z), 0);
    }
  };
  const face = (x, z) => { body.rotation.y = -Math.atan2(z - cur.z, x - cur.x); };
  face(0, 20);
  place();
  return {
    object: g,
    idle: (t) => {
      cur.copy(home);
      cur.y = Math.abs(Math.sin(t * 2.1 + home.x)) * 0.7;      // restless hop on the spot
      face(0, 30);
      place();
    },
    play: (frame, events) => {
      const lunge = events.find((e) => e.result === 'lunge');
      if (!lunge || frame < lunge.frame) return;
      // straight hops toward where the ball was when it charged
      const dir = new THREE.Vector3(lunge.pos[0] - home.x, 0, lunge.pos[2] - home.z).normalize();
      const L = spec.lunge;
      let x = home.x, z = home.z, y = 0, vy = L.hopVy;
      const n = Math.min(frame - lunge.frame, 240);
      for (let i = 0; i < n; i++) {
        const nx = x + dir.x * L.speed, nz = z + dir.z * L.speed;
        if (Math.hypot(nx - stake.x, nz - stake.z) > L.maxChain) break;
        x = nx; z = nz; y = Math.max(0, y + vy); vy -= L.gravity;
        if (y <= 0 && vy < 0) vy = 0.2;
      }
      cur.set(x, y, z);
      face(x + dir.x, z + dir.z);
      const bite = events.find((e) => e.result === 'bite');
      jaw.scale.y = bite && frame >= bite.frame && frame < bite.frame + 12 ? 0.4 : 1;
      place();
    },
  };
}

function buildTornado(spec, { theme }) {
  const g = new THREE.Group();
  const color = theme.props?.tornado || '#d9c08a';
  const rings = [];
  for (let i = 0; i < 9; i++) {
    const k = i / 8;
    const ring = new THREE.Mesh(new THREE.TorusGeometry(0.9 + k * 3.6, 0.28 + k * 0.25, 5, 18, TAU * 0.82),
      new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.2 + 0.25 * (1 - k), depthWrite: false }));
    ring.rotation.x = Math.PI / 2;
    ring.position.y = -6.4 + k * 10;
    rings.push(ring);
    g.add(ring);
  }
  g.position.set(...spec.pos);
  let spin = 0;
  const turn = (t, speed, swell) => {
    spin = t * speed;
    rings.forEach((r, i) => {
      r.rotation.z = spin * (1 + i * 0.07) + i;
      r.position.x = Math.sin(t * 1.7 + i * 0.6) * 0.25 * (i / 8);
      r.scale.setScalar(swell);
    });
  };
  return {
    object: g,
    idle: (t) => { g.position.y = spec.pos[1] + Math.sin(t * 1.8) * spec.bob; turn(t, 2.2, 0.8); },
    play: (frame, events) => {
      const cap = events.find((e) => e.type === 'capture');
      if (!cap || frame < cap.frame) return;
      const rel = events.find((e) => e.type === 'release');
      const active = !rel || frame < rel.frame + 60;
      // 4 degrees a frame while it holds the ball
      turn(frame / 60, (cap.spin || 1) * rad(spec.spin) * 60, active ? 1.15 : 0.8);
    },
  };
}

function buildPiranha(spec, { shadows }) {
  const g = new THREE.Group();
  const stem = mesh(new THREE.CylinderGeometry(0.42, 0.55, 3.4, 8), mat('#3d9a3a'), shadows);
  stem.position.y = 1.7;
  const head = new THREE.Group();
  head.position.y = 3.5;
  const red = mat('#d8362e');
  const upper = mesh(new THREE.SphereGeometry(1.45, 14, 10, 0, TAU, 0, Math.PI / 2), red, shadows);
  const lower = mesh(new THREE.SphereGeometry(1.45, 14, 10, 0, TAU, Math.PI / 2, Math.PI / 2), red, shadows);
  const lipMat = glowMat('#f6f4ec');
  const lipU = new THREE.Mesh(new THREE.TorusGeometry(1.45, 0.2, 6, 18), lipMat);
  const lipL = lipU.clone();
  lipU.rotation.x = lipL.rotation.x = Math.PI / 2;
  upper.add(lipU); lower.add(lipL);
  for (let i = 0; i < 6; i++) {           // white spots
    const a = (i / 6) * TAU;
    const spot = new THREE.Mesh(new THREE.SphereGeometry(0.3, 6, 5), lipMat);
    spot.position.set(Math.cos(a) * 1.2, 0.85, Math.sin(a) * 1.2);
    upper.add(spot);
  }
  head.add(upper, lower);
  head.rotation.z = Math.PI / 2;           // mouth faces +x of the plant's own frame
  for (const sx of [-1, 1]) {
    const leaf = mesh(new THREE.ConeGeometry(0.55, 2.2, 4), mat('#2f7f2e'), shadows);
    leaf.position.set(sx * 0.9, 0.6, 0);
    leaf.rotation.z = -sx * 1.25;
    g.add(leaf);
  }
  g.add(stem, head);
  g.position.set(...spec.pos);
  const full = spec.scale, rest = 0.2;
  const setOpen = (k) => { upper.rotation.z = k * 0.6; lower.rotation.z = -k * 0.35; };
  const faceHeading = (h) => { g.rotation.y = -h + Math.PI / 2; };        // heading h -> (sin h, 0, -cos h)
  const reset = () => { g.scale.setScalar(rest); setOpen(0.15); g.rotation.y = 0; };
  reset();
  return {
    object: g, reset,
    idle: (t) => { g.scale.setScalar(rest * (1 + 0.06 * Math.sin(t * 2 + spec.pos[0]))); },
    play: (frame, events) => {
      const pop = events.find((e) => e.result === 'pop');
      if (!pop || frame < pop.frame) return;
      const cap = events.find((e) => e.type === 'capture');
      const rel = events.find((e) => e.type === 'release');
      const grown = Math.min(1, (frame - pop.frame) / spec.popFrames);
      let scale = rest + (full - rest) * grown;
      setOpen(0.5 + 0.4 * Math.sin(frame * 0.3));
      if (cap && frame >= cap.frame) {
        setOpen(0.05);                                        // holding the ball
        const turned = Math.min(1, (frame - cap.frame) / spec.turnFrames);
        faceHeading(rad(cap.heading || 0) * turned);
      }
      if (rel && frame >= rel.frame) {
        const since = frame - rel.frame;
        setOpen(since < 20 ? 1 : 0.2);
        scale = Math.max(rest, full - (full - rest) * Math.max(0, since - 40) / 40);   // sinks back
      }
      g.scale.setScalar(scale);
    },
  };
}

// Peach Garden's blocks as the game paints them: gold brick, a gold plate and
// a pale note block, not the red brick and brown of other Mario games. The
// fourth kind, the mystery block, is not a box at all until the ball finds it.
function blockCanvas(draw) {
  const c = document.createElement('canvas');
  c.width = c.height = 128;
  const ctx = c.getContext('2d');
  ctx.translate(128, 0);                               // the world group is x-flipped: draw the face
  ctx.scale(-1, 1);                                    // in mirror image so the note reads the right way
  draw(ctx);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}
// a raised plate: lighter along the top and left edge, darker along the bottom and right
function bevel(ctx, base, light, dark, inset = 0) {
  ctx.fillStyle = base;
  ctx.fillRect(inset, inset, 128 - inset * 2, 128 - inset * 2);
  ctx.lineWidth = 6;
  ctx.strokeStyle = light;
  ctx.beginPath(); ctx.moveTo(inset + 3, 125 - inset); ctx.lineTo(inset + 3, inset + 3); ctx.lineTo(125 - inset, inset + 3); ctx.stroke();
  ctx.strokeStyle = dark;
  ctx.beginPath(); ctx.moveTo(125 - inset, inset + 3); ctx.lineTo(125 - inset, 125 - inset); ctx.lineTo(inset + 3, 125 - inset); ctx.stroke();
}
const BLOCK_FACES = {
  // staggered courses of mustard brick
  brick: (ctx) => {
    ctx.fillStyle = '#a87c22';
    ctx.fillRect(0, 0, 128, 128);
    for (let row = 0; row < 4; row++) {
      const shift = row % 2 ? -32 : 0;
      for (let x = shift; x < 128; x += 64) {
        ctx.fillStyle = '#dcaa38';
        ctx.fillRect(x + 3, row * 32 + 3, 58, 26);
        ctx.fillStyle = '#ecc45a';
        ctx.fillRect(x + 3, row * 32 + 3, 58, 4);
      }
    }
  },
  // a plain plate with a rivet in each corner
  used: (ctx) => {
    bevel(ctx, '#c9982e', '#e2b648', '#a57a1e');
    for (const [x, y] of [[22, 22], [106, 22], [22, 106], [106, 106]]) {
      ctx.fillStyle = '#a57a1e';
      ctx.beginPath(); ctx.arc(x + 1.5, y + 1.5, 9, 0, TAU); ctx.fill();
      ctx.fillStyle = '#e8c05a';
      ctx.beginPath(); ctx.arc(x, y, 8, 0, TAU); ctx.fill();
    }
  },
  // pale grey with one black note
  note: (ctx) => {
    bevel(ctx, '#e4e4e4', '#f8f8f8', '#b9b9b9');
    ctx.fillStyle = '#18181a';
    ctx.save();
    ctx.translate(50, 92);
    ctx.rotate(-0.38);
    ctx.beginPath(); ctx.ellipse(0, 0, 26, 17, 0, 0, TAU); ctx.fill();
    ctx.restore();
    ctx.beginPath(); ctx.moveTo(68, 88); ctx.lineTo(76, 22); ctx.lineTo(86, 24); ctx.lineTo(78, 90); ctx.closePath(); ctx.fill();
  },
  blank: (ctx) => bevel(ctx, '#e4e4e4', '#f8f8f8', '#b9b9b9'),
};
const face = (name) => new THREE.MeshStandardMaterial({ map: blockCanvas(BLOCK_FACES[name]), roughness: 0.75 });
// BoxGeometry faces: +x, -x, +y, -y, +z, -z. A note block carries its note on
// the face toward the field and its back; the others look the same all round.
const BLOCK_LOOKS = {
  used: () => face('used'),
  brick: () => face('brick'),
  note: () => { const blank = face('blank'), note = face('note'); return [blank, blank, blank, blank, note, note]; },
};


// A mystery block before the ball finds it: the edges of a 4 m cube drawn in
// gold dashes - a bracket at each corner and one dash in the middle of each
// edge (the game's own model, to its measurements). `bar` is the thickness.
function dashedCubeGeometry(bar = 0.14, size = 4, arm = 0.56, dash = 0.68) {
  const parts = [];
  const h = size / 2;
  const inset = h - bar / 2;
  for (const axis of [0, 1, 2]) {
    const [u, v] = [0, 1, 2].filter((a) => a !== axis);
    for (const su of [-1, 1]) for (const sv of [-1, 1]) {
      // one of the four edges that run along this axis: arm, dash, arm
      for (const [length, at] of [[arm, -(h - arm / 2)], [dash, 0], [arm, h - arm / 2]]) {
        const s = [bar, bar, bar];
        const p = [0, 0, 0];
        s[axis] = length; p[axis] = at; p[u] = su * inset; p[v] = sv * inset;
        parts.push(new THREE.BoxGeometry(...s).translate(...p));
      }
    }
  }
  return mergeGeometries(parts);
}

function buildBlock(spec, { shadows }) {
  const g = new THREE.Group();
  const looks = {};
  const look = (name) => (looks[name] ||= (BLOCK_LOOKS[name] || BLOCK_LOOKS.used)());
  const hidden = spec.type === 'mystery';
  const body = new THREE.Group();                       // the collision box stands on its origin
  body.position.y = 2;
  const cube = mesh(new THREE.BoxGeometry(4, 4, 4), look(hidden ? 'used' : spec.type), shadows);
  body.add(cube);
  let outline = null;
  if (hidden) {
    // a little thicker than the game's 14 cm so the dashes hold up from the broadcast camera
    outline = new THREE.Mesh(dashedCubeGeometry(0.2), new THREE.MeshStandardMaterial({
      color: '#e2ae2a', emissive: '#6a4a08', roughness: 0.6,
    }));
    body.add(outline);
  }
  const shadow = blobShadow(2.6, 0.26);
  shadow.position.y = -spec.pos[1] + 0.06;
  g.add(body, shadow);
  g.position.set(...spec.pos);
  g.rotation.y = rad(spec.yaw || 0);
  const reset = () => {
    shadow.visible = true;
    cube.visible = !hidden;
    if (outline) outline.visible = true;
    if (!hidden) cube.material = look(spec.type);
    body.position.y = 2;
    cube.scale.setScalar(1);
  };
  reset();
  return {
    object: g, reset,
    idle: (t) => { body.position.y = 2 + Math.sin(t * 1.4 + spec.pos[0] * 0.3) * 0.12; },
    play: (frame, events) => {
      const hit = events.find((e) => e.what === 'block' && e.type === 'hazard' && (!e.hazard || e.hazard === spec.id));
      if (!hit || frame < hit.frame) { reset(); return; }     // also when a replay starts over
      const since = frame - hit.frame;
      // the ball shows a mystery block for what it was all along
      if (outline) { outline.visible = false; cube.visible = true; cube.material = look(hit.variant); }
      if (hit.result === 'break') {
        // a brick bursts and is gone for the rest of the game
        cube.scale.setScalar(Math.max(0, 1 + since / 8));
        cube.visible = shadow.visible = since < 6;
      } else {
        if (!outline) cube.material = look(hit.variant || spec.type);
        body.position.y = 2 + Math.exp(-since / 14) * Math.sin(since * 0.55) * 0.9;   // the knock
      }
    },
  };
}

function buildFountain(spec, { glow }) {
  const g = new THREE.Group();
  const stone = mat('#c9c4cf');
  const rim = mesh(new THREE.TorusGeometry(spec.radius, 0.7, 6, 32), stone, false);
  rim.rotation.x = Math.PI / 2;
  rim.position.y = 0.4;
  const column = mesh(new THREE.CylinderGeometry(0.7, 1.1, 3.2, 10), stone, false);
  column.position.y = 1.6;
  const N = 42;
  const positions = new Float32Array(N * 3);
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  const spray = new THREE.Points(geo, new THREE.PointsMaterial({ color: '#dff4ff', size: 0.55, transparent: true, opacity: 0.85, depthWrite: false }));
  g.add(rim, column, spray);
  g.position.set(spec.pos[0], 0, spec.pos[2]);
  return {
    object: g,
    idle: (t) => {
      // fn_3_F8878: 42 drops, 12 directions, up at 0.123 with gravity 0.003, 128 frames each
      for (let i = 0; i < N; i++) {
        const f = ((t * 60 + i * 3) % 128);
        const a = (i % 12) * (TAU / 12) + ((i / 12) | 0) * (TAU / 24);
        positions[i * 3] = Math.cos(a) * 0.05 * f;
        positions[i * 3 + 1] = Math.max(0.2, 1.5 + 0.123 * f - 0.0015 * f * f);
        positions[i * 3 + 2] = Math.sin(a) * 0.05 * f;
      }
      geo.attributes.position.needsUpdate = true;
    },
  };
}

// DK Jungle's barrel cannons: a banded barrel lying on its side at the back of
// the field, its open end toward the plate.
function buildCannon(spec, { shadows }) {
  const g = new THREE.Group();
  const wood = mat('#c98f3e');
  const band = mat('#aab0b6', { metalness: 0.5, roughness: 0.45 });
  const tube = new THREE.Group();
  // staves bulge in the middle: two tapered halves
  for (const sy of [-1, 1]) {
    const half = mesh(new THREE.CylinderGeometry(sy > 0 ? 2.25 : 2.75, sy > 0 ? 2.75 : 2.25, 3.3, 14), wood, shadows);
    half.position.y = sy * 1.65;
    tube.add(half);
  }
  const hoopGeo = new THREE.TorusGeometry(1, 0.2, 6, 18);
  for (const [y, r] of [[-3.1, 2.32], [-1.2, 2.72], [1.2, 2.72], [3.1, 2.32]]) {
    const hoop = mesh(hoopGeo, band, false);
    hoop.rotation.x = Math.PI / 2;
    hoop.scale.set(r, r, 1.6);
    hoop.position.y = y;
    tube.add(hoop);
  }
  const mouth = new THREE.Mesh(new THREE.CircleGeometry(2.0, 16), new THREE.MeshBasicMaterial({ color: '#1a120b' }));
  mouth.rotation.x = -Math.PI / 2;
  mouth.position.y = 3.31;
  // the red DK badge on the staves
  const badge = new THREE.Mesh(new THREE.PlaneGeometry(3.0, 2.2),
    new THREE.MeshBasicMaterial({ map: labelTexture('DK', { bg: '#c98f3e', fg: '#d6281c', size: 128 }), toneMapped: false }));
  badge.position.set(0, 0, 2.78);
  badge.rotation.z = Math.PI / 2;
  badge.scale.x = -1;
  tube.add(mouth, badge);
  tube.rotation.x = -1.32;                 // on its side, the mouth a little raised
  tube.position.y = 2.9;
  g.add(tube);
  g.position.set(...spec.pos);
  g.rotation.y = Math.atan2(-spec.pos[0], -spec.pos[2] + 55);
  return { object: g, idle: (t) => { tube.rotation.x = -1.32 + Math.sin(t * 0.7 + spec.pos[0]) * 0.04; } };
}

function buildKlaptrap(spec, { shadows }) {
  const g = new THREE.Group();
  const hide = mat('#3f8fc0');
  const belly = mat('#e8d27a');
  const body = mesh(new THREE.BoxGeometry(2.6, 0.7, 1.0), hide, shadows);
  body.position.y = 0.45;
  const upper = mesh(new THREE.BoxGeometry(1.5, 0.3, 0.95), hide, shadows);
  upper.geometry.translate(0.75, 0, 0);
  upper.position.set(1.1, 0.72, 0);
  const lower = mesh(new THREE.BoxGeometry(1.5, 0.22, 0.9), belly, shadows);
  lower.position.set(1.85, 0.3, 0);
  g.add(body, upper, lower);
  g.position.set(spec.pos[0], 0.05, spec.pos[2]);
  return {
    object: g,
    idle: (t) => {
      // roams its stretch of the bank at 0.08 m/frame
      const phase = t * spec.roam * 60 / 6 + spec.pos[0];
      g.position.x = spec.pos[0] + Math.sin(phase) * 4;
      g.rotation.y = Math.cos(phase) > 0 ? 0 : Math.PI;
      upper.rotation.z = 0.25 + 0.25 * Math.sin(t * 9);
    },
  };
}

// Fat cream lettering with a grey drop, on a clear ground: Toy Field's words.
function wordTexture(label, { fill = '#f7f5e4', drop = '#4a4a4e', width = 512, height = 256 } = {}) {
  const c = document.createElement('canvas');
  c.width = width; c.height = height;
  const ctx = c.getContext('2d');
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.lineJoin = 'round';
  const lines = label.split('\n');
  let px = (height * 0.76) / lines.length;
  const font = () => { ctx.font = `900 ${px}px "Arial Rounded MT Bold", "Arial Black", "Trebuchet MS", sans-serif`; };
  font();
  const widest = Math.max(...lines.map((line) => ctx.measureText(line).width));
  if (widest > width * 0.86) { px *= (width * 0.86) / widest; font(); }
  const off = px * 0.05;
  lines.forEach((line, i) => {
    const y = height / 2 + (i - (lines.length - 1) / 2) * px * 0.98;
    ctx.lineWidth = px * 0.16;
    ctx.strokeStyle = ctx.fillStyle = drop;
    ctx.strokeText(line, width / 2 + off, y + off * 1.6);
    ctx.fillText(line, width / 2 + off, y + off * 1.6);
    ctx.fillStyle = fill;
    ctx.fillText(line, width / 2, y);
  });
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  return tex;
}

// A closed outline with its corners rounded off, as a THREE.Shape.
function roundedShape(points, radius) {
  const shape = new THREE.Shape();
  const n = points.length;
  points.forEach(([x, y], i) => {
    const [px, py] = points[(i + n - 1) % n];
    const [nx, ny] = points[(i + 1) % n];
    const toPrev = Math.hypot(px - x, py - y), toNext = Math.hypot(nx - x, ny - y);
    const a = [x + ((px - x) / toPrev) * radius, y + ((py - y) / toPrev) * radius];
    const b = [x + ((nx - x) / toNext) * radius, y + ((ny - y) / toNext) * radius];
    if (i === 0) shape.moveTo(...a); else shape.lineTo(...a);
    shape.quadraticCurveTo(x, y, ...b);
  });
  shape.closePath();
  return shape;
}

// Toy Field's floor panels: a brushed-metal plate whose centre the game tints
// by what the panel awards (red HIT, green COIN, orange 2B HIT, amber 3B HIT,
// yellow HR, pale "?"), with the word standing on it in cream. The eight on
// the grass are round buttons; the seven at the foot of the outfield wall are
// wedges, wider toward the wall, that sit edge to edge along its curve. The
// panel under the ball when it lands flashes its bright colour.
function buildPanel(spec) {
  const g = new THREE.Group();
  const colors = spec.colors || { base: '#888888', hit: '#ffffff' };
  const rimMat = new THREE.MeshStandardMaterial({ color: '#b9bcc4', roughness: 0.45, metalness: 0.35 });
  const plateMat = glowMat(colors.base);
  plateMat.userData.baseColor = plateMat.color.clone();
  let rim, plate, wordW, wordH;
  if (spec.wedge) {
    // In the plate's own plane +y is toward the wall (the game's local +z).
    const [far, near, depth] = spec.wedge;
    const edge = spec.rim ?? 0.8;
    const lean = (far - near) / (2 * depth);            // how fast a side runs out with depth
    const outline = (grow) => [
      [-(far + grow + lean * grow), depth + grow], [far + grow + lean * grow, depth + grow],
      [near + grow - lean * grow, -depth - grow], [-(near + grow - lean * grow), -depth - grow],
    ];
    rim = new THREE.Mesh(new THREE.ShapeGeometry(roundedShape(outline(edge), edge), 6), rimMat);
    plate = new THREE.Mesh(new THREE.ShapeGeometry(roundedShape(outline(0), 0.35), 4), plateMat);
    const lines = spec.label.split('\n').length;
    wordH = depth * (lines > 1 ? 1.9 : 1.5);
    wordW = Math.min(near * 1.9, wordH * 2);
  } else {
    rim = new THREE.Mesh(new THREE.CircleGeometry(spec.radius, 48), rimMat);
    plate = new THREE.Mesh(new THREE.CircleGeometry(spec.inner || spec.radius * 0.91, 48), plateMat);
    const big = spec.label.length < 2 ? 1.45 : spec.label.includes('\n') ? 1.3 : 1;   // the lone "?" fills its plate
    wordW = spec.radius * 1.6 * big;
    wordH = spec.radius * 0.8 * big;
  }
  plate.position.z = 0.02;
  const word = new THREE.Mesh(new THREE.PlaneGeometry(wordW, wordH),
    new THREE.MeshBasicMaterial({ map: wordTexture(spec.label), transparent: true, depthWrite: false, toneMapped: false }));
  word.position.z = 0.05;
  word.scale.x = -1;                                   // the world group is x-flipped: flip the word back
  g.add(rim, plate, word);
  g.rotation.set(-Math.PI / 2, 0, rad(spec.yaw || 0) + Math.PI);
  g.position.set(spec.pos[0], Math.max(spec.pos[1], 0) + 0.06, spec.pos[2]);   // the table sinks them into the floor
  return {
    object: g, pulse: plateMat,
    play: (frame, events) => {
      const hit = events.find((e) => e.type === 'panel');
      const since = hit ? frame - hit.frame : -1;
      plateMat.color.copy(plateMat.userData.baseColor);
      if (since >= 0 && since < 90 && Math.floor(since / 8) % 2 === 0) plateMat.color.set(colors.hit);
    },
    reset: () => plateMat.color.copy(plateMat.userData.baseColor),
  };
}

// Toy Field's outfield wall: seven blue boards, one letter of HOMERUN on each
// in gold with a dark body behind it.
function buildWallPanel(spec) {
  const g = new THREE.Group();
  const [w, h] = spec.size;
  const board = new THREE.Mesh(new THREE.BoxGeometry(w, h, 0.8), new THREE.MeshStandardMaterial({ color: '#0d2aa8', roughness: 0.6 }));
  board.position.y = h / 2;
  const c = document.createElement('canvas');
  c.width = c.height = 256;
  const ctx = c.getContext('2d');
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.lineJoin = 'round';
  ctx.font = '900 210px "Arial Rounded MT Bold", "Arial Black", "Trebuchet MS", sans-serif';
  ctx.lineWidth = 26;
  ctx.strokeStyle = ctx.fillStyle = '#3c3c40';
  ctx.strokeText(spec.letter, 128, 140);
  const gold = ctx.createLinearGradient(40, 0, 216, 0);
  gold.addColorStop(0, '#b89a12'); gold.addColorStop(0.5, '#f7e61c'); gold.addColorStop(1, '#b89a12');
  ctx.fillStyle = gold;
  ctx.fillText(spec.letter, 128, 140);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  const letter = new THREE.Mesh(new THREE.PlaneGeometry(6.6, 6.6),
    new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false, toneMapped: false }));
  letter.position.set(0, 4.65, -0.46);
  letter.rotation.y = Math.PI;                         // the board's face looks down the field (-z)
  letter.scale.x = -1;                                 // and the world group is x-flipped
  g.add(board, letter);
  g.position.set(spec.pos[0], Math.max(spec.pos[1], 0), spec.pos[2]);
  g.rotation.y = rad(spec.yaw || 0);
  return { object: g };
}

// Yoshi Park's windmill sails: four tapered lattice sails, cream slats in a
// wooden frame, turning on an axle that tips a little upward. The tower itself is part of
// the park's collision scenery. `turn` is radians a second (the game turns
// them by a model animation whose speed is not in the decomp: an estimate).
function buildWindmill(spec, { shadows }) {
  const g = new THREE.Group();
  const wheel = new THREE.Group();
  // the lattice: cream slats with the gaps and the frame in wood
  const c = document.createElement('canvas');
  c.width = 64; c.height = 256;
  const ctx = c.getContext('2d');
  ctx.fillStyle = '#f4efdc';
  ctx.fillRect(0, 0, 64, 256);
  ctx.strokeStyle = '#b3a273';
  ctx.lineWidth = 3;
  for (let x = 0; x <= 64; x += 16) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, 256); ctx.stroke(); }
  for (let y = 0; y <= 256; y += 16) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(64, y); ctx.stroke(); }
  ctx.lineWidth = 8;
  ctx.strokeRect(0, 0, 64, 256);
  const lattice = new THREE.CanvasTexture(c);
  lattice.colorSpace = THREE.SRGBColorSpace;
  lattice.anisotropy = 4;
  // lit a little from within, so the sails stay pale when they face away from the sun
  const canvas = new THREE.MeshStandardMaterial({
    map: lattice, emissive: '#ffffff', emissiveMap: lattice, emissiveIntensity: 0.35, roughness: 0.9, side: THREE.DoubleSide,
  });
  const wood = mat('#8b7c46');
  const pale = mat('#e2e0d2');
  const [w0, w1] = spec.width;
  const length = spec.radius - spec.inner;
  for (let i = 0; i < 4; i++) {
    const arm = new THREE.Group();
    // the sail: a tapered sheet, wider at the tip, hung to one side of its spar
    const sheet = new THREE.BufferGeometry();
    sheet.setAttribute('position', new THREE.Float32BufferAttribute([
      -w0 / 2, spec.inner, 0, w0 / 2, spec.inner, 0, w1 / 2, spec.radius, 0, -w1 / 2, spec.radius, 0], 3));
    sheet.setAttribute('uv', new THREE.Float32BufferAttribute([0, 0, 1, 0, 1, 1, 0, 1], 2));
    sheet.setIndex([0, 1, 2, 0, 2, 3]);
    sheet.computeVertexNormals();
    const sail = mesh(sheet, canvas, shadows);
    sail.rotation.y = rad(spec.pitch || 0);            // each sail is feathered into the wind
    const spar = mesh(new THREE.BoxGeometry(0.35, length + 0.6, 0.35), wood, shadows);
    spar.position.set(0, spec.inner + length / 2, 0.25);
    const root = mesh(new THREE.BoxGeometry(0.7, spec.inner, 0.5), pale, shadows);
    root.position.set(0, spec.inner / 2, 0.2);
    arm.add(sail, spar, root);
    arm.rotation.z = (i * Math.PI) / 2;
    wheel.add(arm);
  }
  const hub = mesh(new THREE.BoxGeometry(1.5, 1.5, 1.2), mat('#d2a25c'), shadows);
  const axle = mesh(new THREE.CylinderGeometry(0.5, 0.5, 6.5, 8).rotateX(Math.PI / 2), wood, shadows);
  axle.position.z = 3.4;                               // runs back into the tower
  wheel.add(hub);
  g.add(wheel, axle);
  g.position.set(...spec.pos);
  g.lookAt(new THREE.Vector3(...spec.pos).add(new THREE.Vector3(...spec.axis)));   // local +z down the axle
  return {
    object: g,
    idle: (t) => { wheel.rotation.z = t * (spec.turn ?? 0.5); },
  };
}

// Peach Garden's clipped hedges: a long low block of dark green, narrower at
// the top. `heading` is the long side's direction, degrees from +x toward +z.
function buildHedge(spec, { shadows, theme }) {
  const [length, width, height] = spec.size;
  const geo = new THREE.BoxGeometry(length, height, width, 1, 1, 1);
  const pos = geo.getAttribute('position');
  for (let i = 0; i < pos.count; i++) {
    if (pos.getY(i) > 0) {                             // pinch the top in: a clipped, sloping shoulder
      pos.setZ(i, pos.getZ(i) * 0.62);
      pos.setX(i, pos.getX(i) * (1 - 1.2 / length));
    }
  }
  geo.translate(0, height / 2, 0);
  const hedge = mesh(geo.toNonIndexed(), mat(theme?.props?.hedge || '#3d7a36'), shadows);
  hedge.geometry.computeVertexNormals();
  hedge.position.set(...spec.pos);
  hedge.rotation.y = -rad(spec.heading || 0);
  return { object: hedge };
}

// DK Jungle's foul poles: a beanstalk. A thin stem that wanders a little on
// its way up, a whorl of three broad leaves at each height in `leaves`, and a
// curl at the top.
function buildVine(spec, { shadows, theme }) {
  const g = new THREE.Group();
  const stemMat = mat(theme?.props?.vine || '#3f7f3c');
  const leafMat = mat(theme?.props?.leaf || '#5aa046', { side: THREE.DoubleSide });
  const top = spec.height;
  const path = [];
  for (let y = 0; y <= top; y += 1.5) {
    const sway = 0.45 * Math.sin(y * 0.55);
    path.push(new THREE.Vector3(sway * Math.cos(y * 0.9), y, sway * Math.sin(y * 0.9)));
  }
  path.push(new THREE.Vector3(0.9, top + 0.9, 0), new THREE.Vector3(1.5, top + 0.2, 0));   // the curl
  const curve = new THREE.CatmullRomCurve3(path);
  g.add(mesh(new THREE.TubeGeometry(curve, 80, 0.36, 7), stemMat, shadows));
  // one leaf: a pointed oval, creased up the middle
  const leaf = new THREE.BufferGeometry();
  leaf.setAttribute('position', new THREE.Float32BufferAttribute([
    0, 0, 0, 1.3, 0.25, -0.9, 3.6, -0.5, 0, 1.3, 0.25, 0.9], 3));
  leaf.setIndex([0, 1, 2, 0, 2, 3]);
  leaf.computeVertexNormals();
  spec.leaves.forEach((y, whorl) => {
    const at = curve.getPoint(y / (top + 1.5));
    for (let k = 0; k < 3; k++) {
      const blade = mesh(leaf, leafMat, shadows);
      blade.position.set(at.x, y, at.z);
      blade.rotation.y = (k * TAU) / 3 + whorl * 1.1;
      blade.scale.setScalar(1.15 - whorl * 0.08);        // the leaves get smaller toward the top
      g.add(blade);
    }
  });
  g.position.set(...spec.pos);
  return { object: g };
}

const BUILDERS = {
  palm: buildPalm, thwomp: buildThwomp, starPad: buildStarPad, lavaPool: buildLavaPool, fireGrate: buildFireGrate,
  chomp: buildChomp, tornado: buildTornado, piranha: buildPiranha, block: buildBlock, fountain: buildFountain,
  cannon: buildCannon, klaptrap: buildKlaptrap, panel: buildPanel, wallPanel: buildWallPanel,
  windmill: buildWindmill, hedge: buildHedge, vine: buildVine,
};

/**
 * Build a park's hazards and set pieces.
 * Returns { group, glow, pulsing, animated, update(nowMs, playFrame), setEvents(events) }.
 */
export function buildHazards(park, theme, { shadows = false, glowTexture = null } = {}) {
  const group = new THREE.Group();
  const glow = [], pulsing = [];
  const actors = new Map();
  const ctx = { shadows, theme, glow, pulsing, glowTexture };
  for (const spec of park?.hazards || []) {
    const build = BUILDERS[spec.kind];
    if (!build) continue;
    const actor = build(spec, ctx);
    actor.events = [];
    actors.set(spec.id, actor);
    group.add(actor.object);
    if (actor.pulse) pulsing.push(actor.pulse);
  }
  let hasEvents = false;
  return {
    group, glow, pulsing,
    animated: [...actors.values()].some((a) => a.idle),
    /** Hand over a path's sim events; each hazard keeps the ones that name it. */
    setEvents(events) {
      hasEvents = false;
      for (const actor of actors.values()) { actor.events = []; actor.reset?.(); }
      for (const e of events || []) {
        const actor = e.hazard && actors.get(e.hazard);
        if (actor) { actor.events.push(e); hasEvents = true; }
      }
    },
    /** Advance to wall-clock `nowMs`; `playFrame` is the running shot's frame, or null. */
    update(nowMs, playFrame = null) {
      const t = nowMs / 1000;
      for (const actor of actors.values()) {
        actor.idle?.(t);
        if (playFrame != null && actor.events.length) actor.play?.(playFrame, actor.events);
      }
    },
    get hasEvents() { return hasEvents; },
  };
}

/** Debug view: every hazard's collision triangles, where the physics tests them. */
export function buildHazardColliders(park) {
  const positions = [];
  for (const spec of park?.hazards || []) {
    const m = park.meshes?.[spec.mesh];
    if (!m) continue;
    const c = Math.cos(rad(spec.yaw || 0)), s = Math.sin(rad(spec.yaw || 0));
    for (const tri of m.tris) {
      const pts = tri.map(([x, y, z]) => [x * c + z * s + spec.pos[0], -y + spec.pos[1], -x * s + z * c + spec.pos[2]]);
      for (const [i, j] of [[0, 1], [1, 2], [2, 0]]) positions.push(...pts[i], ...pts[j]);
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  return new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ color: 0xff40ff }));
}
