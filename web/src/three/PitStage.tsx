/* Pit Wall's one 3D stage: a fixed full-viewport canvas behind the page. At the top the car sits side-on in a dim
 * warehouse (the hero). As the page scrolls it turns, shrinks and lands in the garage panel while the warehouse
 * fades to black. The car's pose comes from the panel's on-screen rect every frame, so it tracks the panel. */
import * as THREE from "three";
import { MutableRefObject, RefObject, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Canvas, useFrame } from "@react-three/fiber";
import { ContactShadows, Environment, Lightformer } from "@react-three/drei";
import { reducedMotion } from "../data";
import { DPR, Safe3D } from "../ui/safety";
import { Car } from "./Car";
import { CarModel, hasCar } from "./CarModel";
import Warehouse, { KEY_LAMP } from "./Warehouse";

type El = RefObject<HTMLElement | null>;
type Nodes = MutableRefObject<(HTMLElement | null)[]>;
type Props = { hero: El; slot: El; compound: string; spin?: MutableRefObject<number>; points: number[][]; nodes: Nodes };

const CAR_LEN = 6;                  // world units the car spans in its turned 3/4 pose
const TURN = (-150 * Math.PI) / 180; // passes through a head-on view on the way to nose-left 3/4
const CALLOUTS = [
  { at: [-0.85, 1.05, 0], text: "1.6 L V6 turbo hybrid", x: 0.22, y: 0.17, right: false },
  { at: [-2.45, 1.22, 0], text: "Rear wing · DRS", x: 0.05, y: 0.33, right: false },
  { at: [0.4, 0.55, 0.7], text: "Carbon-fibre monocoque", x: 0.74, y: 0.2, right: true },
  { at: [2.75, 0.32, 0.6], text: "4-element front wing", x: 0.95, y: 0.5, right: true },
];
const smooth = (t: number) => t * t * (3 - 2 * t);

type Overlay = { lines: (SVGPolylineElement | null)[]; dots: (SVGCircleElement | null)[]; labels: (HTMLDivElement | null)[]; wrap: HTMLDivElement | null };

function Rig({ hero, slot, car, dim, strip, points, nodes, overlay, room, keyLight }: {
  keyLight: RefObject<THREE.SpotLight | null>; hero: El; slot: El; car: RefObject<THREE.Group | null>; room: RefObject<THREE.Group | null>; dim: MutableRefObject<number>; strip: RefObject<THREE.Group | null>;
  points: number[][]; nodes: Nodes; overlay: MutableRefObject<Overlay>;
}) {
  const night = useMemo(() => new THREE.Color("#060a15"), []), black = useMemo(() => new THREE.Color("#000000"), []);
  const t = useMemo(() => ({ v: new THREE.Vector3(), dir: new THREE.Vector3(), g: new THREE.Vector3(), h: new THREE.Vector3(), p: new THREE.Vector3() }), []);
  useFrame(({ camera, pointer, clock, size, scene }, dt) => {
    const cam = camera as THREE.PerspectiveCamera, g = car.current;
    if (!g) return;
    const aspect = size.width / size.height, phone = aspect < 0.9, still = reducedMotion();
    const fov = phone ? 40 : 26;
    if (cam.fov !== fov) { cam.fov = fov; cam.updateProjectionMatrix(); }
    const tanH = Math.tan(THREE.MathUtils.degToRad(fov / 2));
    const dist = Math.max(7.5, (phone ? 3.3 : 4.6) / (tanH * aspect));

    // scroll progress: 0 with the hero in view, 1 once most of it has scrolled away
    const hr = hero.current?.getBoundingClientRect(), sr = slot.current?.getBoundingClientRect();
    const raw = hr && sr ? Math.min(1, Math.max(0, -hr.top / (hr.height * 0.8))) : 0;
    const e = still ? (raw > 0.5 ? 1 : 0) : smooth(raw);
    const d = Math.max(0, 1 - raw * 1.5);
    dim.current = d;

    // camera: hero framing with a slow drift and pointer parallax that die away as the car leaves
    const sway = still ? 0 : 1 - e, k = 1 - Math.pow(0.02, Math.min(dt, 0.05));
    const tx = 0.3 * (1 - e) + sway * (Math.sin(clock.elapsedTime * 0.12) * 0.5 + pointer.x * 0.35);
    const ty = 1.05 + (phone ? 0 : 0.15) + sway * pointer.y * 0.12;
    cam.position.x += (tx - cam.position.x) * k;
    cam.position.y += (ty - cam.position.y) * k;
    cam.position.z = dist;
    cam.lookAt(cam.position.x * 0.15, phone ? 0.5 - dist * 0.165 : 0.78, 0);
    cam.updateMatrixWorld();
    const fog = scene.fog as THREE.Fog | null;
    if (fog) { fog.near = dist + 3.5; fog.far = dist + 8 + 40 * d; fog.color.lerpColors(black, night, d); }
    if (scene.background instanceof THREE.Color) scene.background.lerpColors(black, night, d);

    // garage pose: cast a ray through the slot's centre onto the z = 0 plane and size the car to the slot
    let scale = 1;
    t.h.set(0, 0, 0);
    if (sr) {
      const nx = ((sr.left + sr.width / 2) / size.width) * 2 - 1, ny = -(((sr.top + sr.height * 0.52) / size.height) * 2 - 1);
      t.v.set(nx, ny, 0.5).unproject(cam);
      t.dir.copy(t.v).sub(cam.position).normalize();
      const along = -cam.position.z / t.dir.z;
      t.g.copy(cam.position).addScaledVector(t.dir, along);
      const perPx = (2 * along * tanH) / size.height;
      scale = (Math.min(sr.width * 0.8, sr.height * 1.9) * perPx) / CAR_LEN;
      t.g.y -= 0.5 * scale;
    } else t.g.set(0, 0, 0);
    g.position.lerpVectors(t.h, t.g, e);
    g.scale.setScalar(1 + (scale - 1) * e);
    g.rotation.set(0.12 * e, TURN * e, 0);
    if (strip.current) strip.current.visible = d > 0.02;
    // the room sinks with the car so the floor never cuts through it mid-flight (it is fading out by then)
    if (room.current) { room.current.position.y = Math.min(0, g.position.y); room.current.visible = d > 0.01; }
    // the key light stays aimed at the car wherever it flies
    if (keyLight.current && keyLight.current.target !== g) keyLight.current.target = g;

    // spec hotspots inside the garage panel, once the car has landed
    const landed = e > 0.97 && sr;
    points.forEach((p, i) => {
      const el = nodes.current[i];
      if (!el) return;
      g.localToWorld(t.p.set(p[0], p[1], p[2]));
      t.p.project(cam);
      el.style.visibility = !landed || t.p.z > 1 ? "hidden" : "visible";
      if (landed) el.style.transform = `translate3d(${((t.p.x + 1) / 2) * size.width - sr!.left}px, ${((1 - t.p.y) / 2) * size.height - sr!.top}px, 0)`;
    });

    // hero callouts: fade out in the first part of the scroll; desktop only
    const o = overlay.current, show = !phone && size.width >= 900 && raw < 0.35;
    if (o.wrap) o.wrap.style.opacity = show ? String(1 - raw / 0.35) : "0";
    if (!show) return;
    CALLOUTS.forEach((c, i) => {
      const line = o.lines[i], dot = o.dots[i], label = o.labels[i];
      if (!line || !dot || !label) return;
      g.localToWorld(t.p.set(c.at[0], c.at[1], c.at[2]));
      t.p.project(cam);
      const ax = ((t.p.x + 1) / 2) * size.width, ay = ((1 - t.p.y) / 2) * size.height;
      const lx = c.x * size.width, ly = c.y * size.height;
      line.setAttribute("points", `${lx},${ly} ${ax},${ly} ${ax},${ay}`);
      dot.setAttribute("cx", String(ax)); dot.setAttribute("cy", String(ay));
      label.style.transform = `translate3d(${lx}px, ${ly}px, 0)`;
    });
  });
  return null;
}

/* Red strip on the floor under the hero car, with a soft additive glow. */
function LightStrip() {
  const tex = useMemo(() => {
    const c = document.createElement("canvas");
    c.width = c.height = 256;
    const x = c.getContext("2d")!, grd = x.createRadialGradient(128, 128, 0, 128, 128, 128);
    grd.addColorStop(0, "rgba(255,42,31,1)"); grd.addColorStop(0.3, "rgba(255,42,31,.35)"); grd.addColorStop(1, "rgba(255,42,31,0)");
    x.fillStyle = grd; x.fillRect(0, 0, 256, 256);
    return new THREE.CanvasTexture(c);
  }, []);
  useEffect(() => () => tex.dispose(), [tex]);
  return (<>
    <mesh rotation-x={-Math.PI / 2} position={[0, 0.01, 0]}><planeGeometry args={[5, 0.18]} />
      <meshBasicMaterial color="#ff2a1f" toneMapped={false} transparent depthWrite={false} /></mesh>
    <mesh rotation-x={-Math.PI / 2} position={[0, 0.012, 0]}><planeGeometry args={[7, 1.6]} />
      <meshBasicMaterial map={tex} transparent opacity={0.55} blending={THREE.AdditiveBlending} depthWrite={false} toneMapped={false} /></mesh>
  </>);
}

export default function PitStage({ hero, slot, compound, spin, points, nodes }: Props) {
  const keyRef = useRef<THREE.SpotLight>(null), car = useRef<THREE.Group>(null), room = useRef<THREE.Group>(null), strip = useRef<THREE.Group>(null), dim = useRef(1);
  const overlay = useRef<Overlay>({ lines: [], dots: [], labels: [], wrap: null });
  // render only while the hero or the garage panel is on screen; otherwise the last frame stays
  const [live, setLive] = useState(true);
  useEffect(() => {
    const check = () => {
      const on = (el: HTMLElement | null | undefined) => { const r = el?.getBoundingClientRect(); return !!r && r.bottom > -40 && r.top < innerHeight + 40; };
      setLive(on(hero.current) || on(slot.current));
      // the race-engineer launcher would sit on the hero card: tuck it away until the hero has scrolled off
      const hr = hero.current?.getBoundingClientRect();
      document.body.classList.toggle("at-hero", !!hr && hr.bottom > innerHeight * 0.6);
    };
    check();
    addEventListener("scroll", check, { passive: true }); addEventListener("resize", check);
    return () => { removeEventListener("scroll", check); removeEventListener("resize", check); document.body.classList.remove("at-hero"); };
  }, [hero, slot]);

  return createPortal(
    <div className="pit-stage" aria-hidden="true">
      <Safe3D label="Garage">{(key, onLost) => (
        <Canvas key={key} dpr={DPR} frameloop={live ? "always" : "never"} camera={{ position: [0.3, 1.2, 12], fov: 26 }}
          onCreated={({ gl }) => { gl.localClippingEnabled = true; onLost(gl); }}>
          {/* one light: the key spot from the top-right corner lamp. The soft environment only gives the paint reflections. */}
          <ambientLight intensity={0.05} color="#9fb4dd" />
          <spotLight ref={keyRef} position={KEY_LAMP} angle={0.42} penumbra={0.65} intensity={320} decay={1.4} distance={60} color="#eef3ff" />
          <Environment resolution={128} frames={1}>
            <Lightformer form="rect" intensity={1.8} color="#cfdcff" position={[6, 6, 4]} rotation={[-0.6, 0.7, 0]} scale={[6, 1.4, 1]} />
            <Lightformer form="rect" intensity={0.35} color="#6f86b3" position={[0, 5, -6]} rotation-x={Math.PI / 2.4} scale={[12, 1, 1]} />
          </Environment>
          <color attach="background" args={["#060a15"]} />
          <fog attach="fog" args={["#060a15", 14, 60]} />
          <group ref={room}><Warehouse dim={dim} /></group>
          <group ref={car}>
            {hasCar() ? <CarModel compound={compound} spin={spin} /> : <Car compound={compound} spin={spin} />}
            <group ref={strip}><LightStrip /></group>
            <ContactShadows position={[0, 0.005, 0]} opacity={0.75} scale={9} blur={2.4} far={2} frames={1} />
          </group>
          <Rig keyLight={keyRef} room={room} hero={hero} slot={slot} car={car} dim={dim} strip={strip} points={points} nodes={nodes} overlay={overlay} />
        </Canvas>)}
      </Safe3D>
      <div ref={(el) => { overlay.current.wrap = el; }} style={{ position: "absolute", inset: 0 }}>
        <svg style={{ position: "absolute", inset: 0, width: "100%", height: "100%", overflow: "visible" }}>
          {CALLOUTS.map((_, i) => (<g key={i}>
            <polyline ref={(el) => { overlay.current.lines[i] = el; }} fill="none" stroke="rgba(255,255,255,.55)" strokeWidth={1} />
            <circle ref={(el) => { overlay.current.dots[i] = el; }} r={3} fill="#fff" />
          </g>))}
        </svg>
        {CALLOUTS.map((c, i) => (
          <div key={i} ref={(el) => { overlay.current.labels[i] = el; }} style={{ position: "absolute", left: 0, top: 0 }}>
            <span style={{ position: "absolute", left: 0, bottom: 6, whiteSpace: "nowrap", transform: c.right ? "translateX(-100%)" : undefined,
              font: "600 11px var(--ui)", letterSpacing: ".14em", textTransform: "uppercase", color: "rgba(255,255,255,.85)" }}>{c.text}</span>
          </div>))}
      </div>
    </div>,
    document.body,
  );
}
