/* Procedural dim warehouse behind the Pit Wall hero: polished floor, corrugated walls, steel frame, one corner lamp, tyres.
   `dim.current` is 1 for the lit warehouse and 0 for pitch black; everything scales with it. */
import * as THREE from "three";
import { useEffect, useMemo, useRef } from "react";
import { useFrame } from "@react-three/fiber";

// The one light in the room: a lamp high in the top-right corner, aimed at the car. PitStage owns the actual spot
// light (it keeps lighting the car after the room fades); this file draws its fixture and its beam.
export const KEY_LAMP: [number, number, number] = [7.5, 10, 2];
const WINDOWS = [-28, -18, -6, 6, 18, 28];
const COLUMNS: [number, number][] = [[-24, -15.6], [-12, -15.6], [12, -15.6], [24, -15.6], [-29.6, -8], [-29.6, 0], [-29.6, 8], [29.6, -8], [29.6, 0], [29.6, 8]];
const TRUSS_Z = [-14, -8, -2, 4, 10];

type Lit = { m: THREE.MeshStandardMaterial; base: THREE.Color; emBase?: THREE.Color };

function tex(w: number, h: number, paint: (g: CanvasRenderingContext2D) => void, repeat: [number, number]) {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  paint(c.getContext("2d")!);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(repeat[0], repeat[1]);
  return t;
}

function paintNoise(g: CanvasRenderingContext2D, base: string) {
  g.fillStyle = base;
  g.fillRect(0, 0, 512, 512);
  for (let i = 0; i < 160; i++) {
    g.fillStyle = Math.random() < 0.6 ? `rgba(0,0,0,${0.03 + Math.random() * 0.07})` : `rgba(255,255,255,${0.03 + Math.random() * 0.06})`;
    g.beginPath();
    g.arc(Math.random() * 512, Math.random() * 512, 8 + Math.random() * 60, 0, Math.PI * 2);
    g.fill();
  }
}

// One 512px tile = 12 m, so joints sit every 6 m (at the tile edge and its middle).
function paintFloor(g: CanvasRenderingContext2D) {
  paintNoise(g, "#c4c4c4");
  g.strokeStyle = "#4a4a4a";
  g.lineWidth = 3;
  g.beginPath();
  for (const p of [0, 256]) {
    g.moveTo(p, 0);
    g.lineTo(p, 512);
    g.moveTo(0, p);
    g.lineTo(512, p);
  }
  g.stroke();
}

function paintCorrug(g: CanvasRenderingContext2D) {
  for (let x = 0; x < 64; x += 8) {
    const s = g.createLinearGradient(x, 0, x + 8, 0);
    s.addColorStop(0, "#6e6e6e");
    s.addColorStop(0.5, "#ffffff");
    s.addColorStop(1, "#6e6e6e");
    g.fillStyle = s;
    g.fillRect(x, 0, 8, 64);
  }
}

function build() {
  const disposables: { dispose(): void }[] = [];
  const colored: Lit[] = [];
  // Every lit material is registered with its base colour so useFrame can scale it by dim.
  const std = (hex: string, extra: THREE.MeshStandardMaterialParameters = {}, glow = false) => {
    // transparent so the whole room can fade out by opacity as the page scrolls (colour alone pops against the key light)
    const m = new THREE.MeshStandardMaterial({ color: hex, transparent: true, ...extra });
    colored.push({ m, base: new THREE.Color(hex), emBase: glow ? new THREE.Color(hex) : undefined });
    disposables.push(m);
    return m;
  };

  const floorTex = tex(512, 512, paintFloor, [10, 10]);
  floorTex.colorSpace = THREE.SRGBColorSpace;
  const roughTex = tex(512, 512, (g) => paintNoise(g, "#c8c8c8"), [10, 10]);
  const wallTex = tex(64, 64, paintCorrug, [35, 3]);
  wallTex.colorSpace = THREE.SRGBColorSpace;
  const sideTex = wallTex.clone();
  sideTex.repeat.set(18, 3);
  disposables.push(floorTex, roughTex, wallTex, sideTex);

  const floor = std("#1b1d22", { roughness: 0.75, metalness: 0.15, map: floorTex, roughnessMap: roughTex });
  const backWall = std("#22262d", { roughness: 0.8, map: wallTex });
  const sideWall = std("#22262d", { roughness: 0.8, map: sideTex });
  const ceiling = std("#101217", { roughness: 0.9 });
  const steel = std("#30343b", { roughness: 0.5, metalness: 0.6 });
  const darkMetal = std("#222428", { roughness: 0.4, metalness: 0.8, side: THREE.DoubleSide });
  const bulb = std("#eef3ff", { emissive: "#eef3ff", emissiveIntensity: 3, toneMapped: false }, true);
  const cabMat = std("#5a0f0c", { roughness: 0.5 });
  const tyreMat = std("#111114", { roughness: 0.6 });
  const crateMat = std("#3b3024", { roughness: 0.9 });

  // Windows and volumetric cones are not colour-scaled: their opacity is set directly in useFrame.
  const winMat = new THREE.MeshBasicMaterial({ color: "#7d93b8", transparent: true, opacity: 0.16, depthWrite: false });
  // Soft light beam: brightest near the lamp, fading to nothing well before the floor, and soft at its edges.
  const coneMat = new THREE.ShaderMaterial({
    uniforms: { uOpacity: { value: 0.13 }, uColor: { value: new THREE.Color("#dfe8ff") } },
    vertexShader: `varying vec2 vUv; varying vec3 vN; varying vec3 vV;
      void main() { vUv = uv; vec4 mv = modelViewMatrix * vec4(position, 1.0);
        vN = normalize(normalMatrix * normal); vV = normalize(-mv.xyz); gl_Position = projectionMatrix * mv; }`,
    fragmentShader: `uniform float uOpacity; uniform vec3 uColor; varying vec2 vUv; varying vec3 vN; varying vec3 vV;
      void main() { float along = smoothstep(0.05, 0.9, vUv.y); float edge = pow(abs(dot(vN, vV)), 2.5);
        gl_FragColor = vec4(uColor, uOpacity * along * along * edge); }`,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
  });
  disposables.push(winMat, coneMat);

  // Tyres lie flat in two stacks: 5 at (-9, -6) and 4 at (10, -8).
  const tyreGeo = new THREE.TorusGeometry(0.33, 0.16, 12, 24);
  const tyres = new THREE.InstancedMesh(tyreGeo, tyreMat, 9);
  const crateGeo = new THREE.BoxGeometry(1, 1, 1);
  const crates = new THREE.InstancedMesh(crateGeo, crateMat, 4);
  disposables.push(tyreGeo, crateGeo);
  const dummy = new THREE.Object3D();
  let n = 0;
  for (const [x, z, high] of [[-9, -6, 5], [10, -8, 4]] as const) {
    for (let i = 0; i < high; i++) {
      dummy.position.set(x, 0.16 + i * 0.32, z);
      dummy.rotation.set(Math.PI / 2, 0, 0);
      dummy.scale.set(1, 1, 1);
      dummy.updateMatrix();
      tyres.setMatrixAt(n++, dummy.matrix);
    }
  }
  // Crates and a stacked pair at the back: [x, y, z, sx, sy, sz].
  const CRATES: [number, number, number, number, number, number][] = [
    [14, 0.45, -13, 1, 0.9, 1], [15.2, 0.45, -13.1, 1, 0.9, 1], [14.6, 1.35, -13, 0.9, 0.9, 0.9], [-20, 0.45, -12.5, 2.2, 0.9, 1.2],
  ];
  CRATES.forEach(([x, y, z, sx, sy, sz], i) => {
    dummy.position.set(x, y, z);
    dummy.rotation.set(0, 0, 0);
    dummy.scale.set(sx, sy, sz);
    dummy.updateMatrix();
    crates.setMatrixAt(i, dummy.matrix);
  });

  // The beam: an open cone with its tip at the lamp and its base on the floor around the car.
  const lamp = new THREE.Vector3(...KEY_LAMP), foot = new THREE.Vector3(0, 0, 0);
  const beamLen = lamp.distanceTo(foot);
  const beam = { pos: lamp.clone().add(foot).multiplyScalar(0.5), quat: new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), lamp.clone().sub(foot).normalize()), len: beamLen };

  return { colored, disposables, floor, backWall, sideWall, ceiling, steel, darkMetal, bulb, cabMat, winMat, coneMat, tyres, crates, beam };
}

export default function Warehouse({ dim }: { dim: { current: number } }) {
  const R = useMemo(build, []);
  const hemi = useRef<THREE.HemisphereLight>(null);
  const last = useRef(-1);

  useEffect(() => () => R.disposables.forEach((d) => d.dispose()), [R]);

  useFrame(() => {
    const d = Math.max(0, Math.min(1, dim.current));
    if (d === last.current) return;
    last.current = d;
    for (const e of R.colored) {
      e.m.opacity = d;
      if (e.emBase) e.m.emissive.copy(e.emBase).multiplyScalar(d);
    }
    R.winMat.opacity = 0.16 * d;
    R.coneMat.uniforms.uOpacity.value = 0.13 * d;
    if (hemi.current) hemi.current.intensity = 0.2 * d;
  });

  return (
    <group>
      <primitive object={R.tyres} />
      <primitive object={R.crates} />

      <mesh material={R.floor} rotation={[-Math.PI / 2, 0, 0]}>
        <planeGeometry args={[120, 120]} />
      </mesh>
      <mesh material={R.backWall} position={[0, 6, -16]}>
        <planeGeometry args={[70, 12]} />
      </mesh>
      <mesh material={R.sideWall} position={[-30, 6, 2]} rotation={[0, Math.PI / 2, 0]}>
        <planeGeometry args={[36, 12]} />
      </mesh>
      <mesh material={R.sideWall} position={[30, 6, 2]} rotation={[0, -Math.PI / 2, 0]}>
        <planeGeometry args={[36, 12]} />
      </mesh>
      <mesh material={R.ceiling} position={[0, 11, 2]} rotation={[Math.PI / 2, 0, 0]}>
        <planeGeometry args={[60, 36]} />
      </mesh>

      {COLUMNS.map(([x, z]) => (
        <mesh key={`c${x}_${z}`} material={R.steel} position={[x, 5.5, z]}>
          <boxGeometry args={[0.4, 11, 0.4]} />
        </mesh>
      ))}
      {TRUSS_Z.map((z) => (
        <mesh key={`r${z}`} material={R.steel} position={[0, 10.6, z]}>
          <boxGeometry args={[60, 0.3, 0.3]} />
        </mesh>
      ))}
      {WINDOWS.map((x) => (
        <mesh key={`w${x}`} material={R.winMat} position={[x, 8.5, -15.95]}>
          <planeGeometry args={[5, 1.6]} />
        </mesh>
      ))}

      <mesh material={R.cabMat} position={[-12, 0.55, -12]}>
        <boxGeometry args={[1.6, 1.1, 0.6]} />
      </mesh>

      <group position={KEY_LAMP}>
        <mesh material={R.darkMetal} position={[0, 0.25, 0]}><coneGeometry args={[0.6, 0.6, 20, 1, true]} /></mesh>
        <mesh material={R.bulb} position={[0, -0.1, 0]}><sphereGeometry args={[0.15, 12, 8]} /></mesh>
      </group>
      <mesh material={R.coneMat} position={R.beam.pos} quaternion={R.beam.quat}>
        <coneGeometry args={[4.6, R.beam.len, 48, 1, true]} />
      </mesh>

      <hemisphereLight ref={hemi} args={["#3f5683", "#05060a", 0.2]} />
    </group>
  );
}
