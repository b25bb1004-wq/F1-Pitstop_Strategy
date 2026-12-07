/* Landing hero: the race car side-on in a dark garage, a red light strip on the floor, and thin callout
 * labels projected from car parts. Light scene on purpose: no reflector floor, no post FX, no HDRI. */
import * as THREE from "three";
import { useEffect, useMemo, useRef, useState } from "react";
import { Canvas, useFrame } from "@react-three/fiber";
import { ContactShadows } from "@react-three/drei";
import { reducedMotion } from "../data";
import { useVisible } from "../ui/kit";
import { DPR, Safe3D } from "../ui/safety";
import { Car } from "./Car";
import { CarModel, hasCar } from "./CarModel";
import { Studio } from "./Scenes";

const CALLOUTS = [
  { at: [-0.85, 1.05, 0], text: "1.6 L V6 turbo hybrid", x: 0.22, y: 0.17, right: false },
  { at: [-2.45, 1.22, 0], text: "Rear wing · DRS", x: 0.05, y: 0.33, right: false },
  { at: [0.4, 0.55, 0.7], text: "Carbon-fibre monocoque", x: 0.74, y: 0.2, right: true },
  { at: [2.75, 0.32, 0.6], text: "4-element front wing", x: 0.95, y: 0.5, right: true },
] as const;

type Refs = {
  lines: { current: (SVGPolylineElement | null)[] };
  dots: { current: (SVGCircleElement | null)[] };
  labels: { current: (HTMLDivElement | null)[] };
};

/* Projects each anchor to screen space every frame and writes straight to the DOM nodes (no React state). */
function Callouts({ lines, dots, labels }: Refs) {
  const v = useMemo(() => new THREE.Vector3(), []);
  useFrame(({ camera, size }) => {
    CALLOUTS.forEach((c, i) => {
      const line = lines.current[i], dot = dots.current[i], label = labels.current[i];
      if (!line || !dot || !label) return;
      v.set(c.at[0], c.at[1], c.at[2]).project(camera);
      const vis = v.z > 1 ? "hidden" : "visible";
      const ax = ((v.x + 1) / 2) * size.width, ay = ((1 - v.y) / 2) * size.height;
      const lx = c.x * size.width, ly = c.y * size.height;
      // one elbow: label point, horizontal to the anchor's x, then up or down to the anchor
      line.setAttribute("points", `${lx},${ly} ${ax},${ly} ${ax},${ay}`);
      line.style.visibility = vis;
      dot.setAttribute("cx", String(ax));
      dot.setAttribute("cy", String(ay));
      dot.style.visibility = vis;
      label.style.transform = `translate3d(${lx}px, ${ly}px, 0)`;
      label.style.visibility = vis;
    });
  });
  return null;
}

/* Slow cinematic drift plus pointer parallax; both off under reduced motion. */
function Rig() {
  useFrame(({ camera, pointer, clock, size, scene }, dt) => {
    const cam = camera as THREE.PerspectiveCamera, aspect = size.width / size.height, phone = aspect < 0.9;
    const fov = phone ? 40 : 26;
    if (cam.fov !== fov) { cam.fov = fov; cam.updateProjectionMatrix(); }
    const half = Math.tan(THREE.MathUtils.degToRad(fov / 2)) * aspect;
    const dist = Math.max(7.5, (phone ? 3.3 : 4.6) / half);
    const lookY = phone ? 0.5 - dist * 0.14 : 0.78;
    const fog = scene.fog as THREE.Fog | null;
    if (fog) { fog.near = dist + 2; fog.far = dist + 20; }
    camera.position.z = dist;
    const still = reducedMotion();
    const k = 1 - Math.pow(0.02, Math.min(dt, 0.05));
    const tx = still ? 0.3 : 0.3 + Math.sin(clock.elapsedTime * 0.12) * 0.5 + pointer.x * 0.35;
    const ty = (still ? 1.05 : 1.05 + pointer.y * 0.12) + (phone ? 0 : 0.15);
    camera.position.x += (tx - camera.position.x) * k;
    camera.position.y += (ty - camera.position.y) * k;
    camera.lookAt(camera.position.x * 0.15, lookY, 0);
  });
  return null;
}

/* Red strip on the floor under the car, with a soft additive glow around it. */
function LightStrip() {
  const tex = useMemo(() => {
    const c = document.createElement("canvas");
    c.width = c.height = 256;
    const g = c.getContext("2d")!;
    const grd = g.createRadialGradient(128, 128, 0, 128, 128, 128);
    grd.addColorStop(0, "rgba(255,42,31,1)");
    grd.addColorStop(0.3, "rgba(255,42,31,.35)");
    grd.addColorStop(1, "rgba(255,42,31,0)");
    g.fillStyle = grd;
    g.fillRect(0, 0, 256, 256);
    return new THREE.CanvasTexture(c);
  }, []);
  useEffect(() => () => tex.dispose(), [tex]);
  return (
    <>
      <mesh rotation-x={-Math.PI / 2} position={[0, 0.01, 0]}>
        <planeGeometry args={[5, 0.18]} />
        <meshBasicMaterial color="#ff2a1f" toneMapped={false} transparent depthWrite={false} />
      </mesh>
      <mesh rotation-x={-Math.PI / 2} position={[0, 0.012, 0]}>
        <planeGeometry args={[7, 1.6]} />
        <meshBasicMaterial map={tex} transparent opacity={0.55} blending={THREE.AdditiveBlending} depthWrite={false} toneMapped={false} />
      </mesh>
    </>
  );
}

function Scene({ lines, dots, labels }: Refs) {
  return (
    <>
      <Studio floor={false} />
      <color attach="background" args={["#030305"]} />
      <fog attach="fog" args={["#030305", 10, 28]} />
      <mesh rotation-x={-Math.PI / 2} receiveShadow>
        <planeGeometry args={[60, 60]} />
        <meshStandardMaterial color="#050506" roughness={0.6} metalness={0.4} />
      </mesh>
      <LightStrip />
      <ContactShadows position={[0, 0.005, 0]} opacity={0.75} scale={9} blur={2.4} far={2} frames={1} />
      {hasCar() ? <CarModel compound="SOFT" /> : <Car compound="SOFT" />}
      <Rig />
      <Callouts lines={lines} dots={dots} labels={labels} />
    </>
  );
}

export default function HeroScene() {
  const [ref, visible] = useVisible<HTMLDivElement>();
  const [ready, setReady] = useState(false);
  const lines = useRef<(SVGPolylineElement | null)[]>([]);
  const dots = useRef<(SVGCircleElement | null)[]>([]);
  const labels = useRef<(HTMLDivElement | null)[]>([]);
  const still = reducedMotion();
  return (
    <div ref={ref} className="hero-scene"
      style={{ position: "absolute", inset: 0, opacity: ready || still ? 1 : 0, transition: still ? undefined : "opacity .8s ease" }}>
      <Safe3D label="Hero">{(key, onLost) => (
        <Canvas key={key} dpr={DPR} frameloop={visible ? "always" : "never"} camera={{ position: [0.3, 1.05, 7.6], fov: 26 }}
          onCreated={({ gl }) => { gl.localClippingEnabled = true; onLost(gl); setReady(true); }}>
          <Scene lines={lines} dots={dots} labels={labels} />
        </Canvas>)}
      </Safe3D>
      <svg className="callouts" aria-hidden="true"
        style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none", overflow: "visible" }}>
        {CALLOUTS.map((_, i) => (
          <g key={i}>
            <polyline ref={(el) => { lines.current[i] = el; }} fill="none" stroke="rgba(255,255,255,.55)" strokeWidth={1} />
            <circle ref={(el) => { dots.current[i] = el; }} r={3} fill="#fff" />
          </g>
        ))}
      </svg>
      <div className="callouts" style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
        {CALLOUTS.map((c, i) => (
          <div key={i} ref={(el) => { labels.current[i] = el; }} style={{ position: "absolute", left: 0, top: 0 }}>
            <span style={{
              position: "absolute", left: 0, bottom: 6, whiteSpace: "nowrap",
              transform: c.right ? "translateX(-100%)" : undefined,
              font: "600 11px var(--ui)", letterSpacing: ".14em", textTransform: "uppercase", color: "rgba(255,255,255,.85)",
            }}>{c.text}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
