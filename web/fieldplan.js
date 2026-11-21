// The field plan: a park's playing field as clean vector shapes.
//
// Each park has web/parks/<slug>.svg (written by tools/trace_fields.py, and
// editable by hand): the true shapes of its dirt, pads, paths and mown stripes
// in metres, x across and y the distance out from home plate. This lays those
// shapes on the ground as geometry, one flat colour each, so an edge is as
// sharp from a metre away as it is from the stands. Nothing here is a picture.
//
//   const plan = buildFieldPlan(json.Plan, { tint, shadows });
//   group.add(plan.group);          // fills in once the SVG has loaded
//   await plan.ready;
//
// SVG support is what the plans use: filled paths (with holes, even-odd),
// circles, rects, polygons, and stroked lines. Elements paint in document
// order. The element with id="ground" is skipped: the park's own ground
// triangles are drawn in that colour (json.Plan.ground) instead.

import * as THREE from 'three';
import { SVGLoader } from 'three/addons/loaders/SVGLoader.js';

const LIFT = 0.02;          // metres above the ground the plan lies
const CURVE_STEPS = 48;     // straight pieces per curve: a 9 m circle stays round

// A flat shape or stroke from the loader (x, y in the z = 0 plane) laid on the
// ground: x stays, y becomes z, faces and normals turned to look up.
function onGround(geometry) {
  const src = geometry.getAttribute('position');
  const pos = new Float32Array(src.count * 3);
  const up = new Float32Array(src.count * 3);
  for (let i = 0; i < src.count; i++) {
    pos[i * 3] = src.getX(i);
    pos[i * 3 + 1] = LIFT;
    pos[i * 3 + 2] = src.getY(i);
    up[i * 3 + 1] = 1;
  }
  const out = new THREE.BufferGeometry();
  out.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  out.setAttribute('normal', new THREE.BufferAttribute(up, 3));
  const index = geometry.getIndex();
  const order = index ? Array.from(index.array) : Array.from({ length: src.count }, (_, i) => i);
  // swapping x-y for x-z mirrors the winding; put the front face on top again
  for (let i = 0; i < order.length; i += 3) [order[i + 1], order[i + 2]] = [order[i + 2], order[i + 1]];
  out.setIndex(order);
  geometry.dispose();
  return out;
}

/**
 * Build the plan named by `plan` ({ svg, ground, gain }).
 * `tint` (THREE.Color) multiplies every colour: the theme's light for the park.
 * Returns { group, ready }; the group is empty until `ready` resolves.
 */
export function buildFieldPlan(plan, { tint = new THREE.Color('#ffffff'), shadows = false } = {}) {
  const group = new THREE.Group();
  group.name = 'field-plan';
  const materials = new Map();
  const material = (style, layer) => {
    const key = `${style}|${layer}`;
    if (!materials.has(key)) {
      materials.set(key, new THREE.MeshStandardMaterial({
        color: new THREE.Color().setStyle(style).multiply(tint), roughness: 0.92, metalness: 0,
        // every shape lies at one height; the later one wins the depth test
        polygonOffset: true, polygonOffsetFactor: -1 - layer, polygonOffsetUnits: -1 - layer,
      }));
    }
    return materials.get(key);
  };
  const add = (geometry, style, layer) => {
    const mesh = new THREE.Mesh(onGround(geometry), material(style, layer));
    mesh.renderOrder = layer;
    mesh.receiveShadow = shadows;
    group.add(mesh);
  };

  const url = new URL(`./parks/${plan.svg}`, import.meta.url).href;
  const ready = fetch(url)
    .then((response) => (response.ok ? response.text() : Promise.reject(new Error(`${plan.svg}: ${response.status}`))))
    .then((text) => {
      const { paths } = new SVGLoader().parse(text);
      paths.forEach((path, layer) => {
        if (path.userData.node?.id === 'ground') return;
        const style = path.userData.style;
        if (style.fill && style.fill !== 'none') {
          const shapes = SVGLoader.createShapes(path);
          if (shapes.length) add(new THREE.ShapeGeometry(shapes, CURVE_STEPS), style.fill, layer);
        }
        if (style.stroke && style.stroke !== 'none') {
          for (const sub of path.subPaths) {
            const stroke = SVGLoader.pointsToStroke(sub.getPoints(CURVE_STEPS), style);
            if (stroke) add(stroke, style.stroke, layer);
          }
        }
      });
    })
    .catch((error) => { console.warn('field plan not drawn:', error.message); });
  return { group, ready };
}
