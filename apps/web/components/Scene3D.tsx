"use client";
import { useEffect, useRef } from "react";
import * as THREE from "three";

// Sample code drawn onto the floating sheets. Decorative only.
const SHEETS = [
  ["def withdraw(account, amount):", "    if amount > account.balance:", "        raise InsufficientFunds()",
    "    account.balance -= amount", "    account.save()"],
  ["export async function login(req) {", "  const user = await find(req.email);", "  if (!user) return deny();",
    "  return sign(user.id);", "}"],
  ["def get_db():", "    db = SessionLocal()", "    try:", "        yield db", "    finally:", "        db.close()"],
];
const W = 1024, H = 640, TOP = 110, STEP = 76;

function drawSheet(ctx: CanvasRenderingContext2D, lines: string[], lit: number, sweep: number) {
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = "#ffe14d";
  ctx.fillRect(32, TOP + lit * STEP - 46, (W - 64) * sweep, 66);
  ctx.fillStyle = "#171a33";
  ctx.font = '38px "JetBrains Mono Variable", monospace';
  lines.forEach((line, i) => ctx.fillText(line, 56, TOP + i * STEP));
}

interface Props { onSlow: () => void; allowFallback: boolean }

export default function Scene3D({ onSlow, allowFallback }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const slow = useRef(onSlow);
  slow.current = onSlow;

  useEffect(() => {
    const el = host.current!;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true, powerPreference: "low-power" });
    } catch {
      slow.current();
      return;
    }
    let ratio = Math.min(window.devicePixelRatio, 1.5);
    renderer.setPixelRatio(ratio);
    el.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.fog = new THREE.Fog(0x1d2475, 9, 22);
    const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 50);
    camera.position.z = 10;

    const geometry = new THREE.PlaneGeometry(4.6, 2.875);
    const shadow = new THREE.MeshBasicMaterial({ color: 0x0c1045, transparent: true, opacity: 0.55 });
    const spots: [number, number, number, number][] = [
      [2.9, 0, 1, -0.28], [5.6, 3, -4, -0.5], [4.9, -3.4, -5, -0.2],
    ];
    const sheets = SHEETS.map((lines, i) => {
      const canvas = document.createElement("canvas");
      canvas.width = W;
      canvas.height = H;
      const ctx = canvas.getContext("2d")!;
      const texture = new THREE.CanvasTexture(canvas);
      texture.colorSpace = THREE.SRGBColorSpace;
      texture.anisotropy = 4;
      const material = new THREE.MeshBasicMaterial({ map: texture });
      const group = new THREE.Group();
      const back = new THREE.Mesh(geometry, shadow);
      back.position.set(0.22, -0.22, -0.12);
      group.add(back, new THREE.Mesh(geometry, material));
      const [x, y, z, turn] = spots[i];
      group.position.set(x, y, z);
      group.rotation.y = turn;
      scene.add(group);
      return { group, ctx, texture, material, lines, x, y, turn, lit: -1, sweep: -1 };
    });

    // Loose highlighter strokes give the depth something to move against.
    const stroke = new THREE.PlaneGeometry(0.7, 0.09);
    const yellow = new THREE.MeshBasicMaterial({ color: 0xffe14d, side: THREE.DoubleSide });
    const strokes = Array.from({ length: 36 }, (_, i) => {
      const m = new THREE.Mesh(stroke, yellow);
      const r = (n: number) => (Math.sin(i * 127.1 + n * 311.7) * 43758.5453) % 1; // stable layout
      m.position.set(1 + Math.abs(r(1)) * 9, r(2) * 5, -3 - Math.abs(r(3)) * 9);
      m.rotation.z = r(4);
      scene.add(m);
      return m;
    });

    const pointer = { x: 0, y: 0 };
    const move = (e: PointerEvent) => {
      pointer.x = e.clientX / window.innerWidth - 0.5;
      pointer.y = e.clientY / window.innerHeight - 0.5;
    };
    window.addEventListener("pointermove", move, { passive: true });

    const resize = () => {
      const { clientWidth: w, clientHeight: h } = el;
      if (!w || !h) return;
      renderer.setSize(w, h);
      camera.aspect = w / h;
      // Shrink toward the right on narrower windows so the sheets stay clear of the text.
      const fit = Math.min(1, camera.aspect / 1.95);
      sheets.forEach((s) => {
        s.group.position.x = s.x * fit;
        s.group.scale.setScalar(fit);
      });
      camera.updateProjectionMatrix();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(el);
    resize();

    let frame = 0, last = 0, time = 0, frames = 0, spent = 0;
    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      const delta = last ? (now - last) / 1000 : 0;
      last = now;
      const dt = Math.min(delta, 0.05);
      time += dt;

      sheets.forEach((s, i) => {
        s.group.position.y = s.y + Math.sin(time * 0.6 + i * 2) * 0.14;
        s.group.rotation.y = s.turn + Math.sin(time * 0.35 + i) * 0.07;
        const beat = time / 2.6 + i * 0.4;
        const lit = Math.floor(beat) % s.lines.length;
        const sweep = Math.round(Math.min(1, (beat % 1) * 3) * 20) / 20;
        // Redraw the texture only when the highlight visibly changes.
        if (lit !== s.lit || sweep !== s.sweep) {
          drawSheet(s.ctx, s.lines, (s.lit = lit), (s.sweep = sweep));
          s.texture.needsUpdate = true;
        }
      });
      strokes.forEach((m, i) => { m.rotation.z += dt * (i % 2 ? 0.15 : -0.15); });
      camera.position.x += (pointer.x * 1.4 - camera.position.x) * 0.04;
      camera.position.y += (-pointer.y * 0.9 - camera.position.y) * 0.04;
      camera.lookAt(0, 0, 0);
      renderer.render(scene, camera);

      // Frame-rate guard: lower the resolution first, then give up on 3D.
      frames += 1;
      spent += delta;
      if (spent >= 3) {
        const fps = frames / spent;
        el.dataset.fps = String(Math.round(fps));
        if (fps < 40 && ratio > 1) {
          renderer.setPixelRatio((ratio = 1));
          resize();
        } else if (fps < 28 && allowFallback) {
          slow.current();
        }
        frames = spent = 0;
      }
    };
    const play = () => {
      cancelAnimationFrame(frame);
      last = frames = spent = 0;
      if (!document.hidden) frame = requestAnimationFrame(tick);
    };
    document.addEventListener("visibilitychange", play);
    play();

    return () => {
      cancelAnimationFrame(frame);
      document.removeEventListener("visibilitychange", play);
      window.removeEventListener("pointermove", move);
      observer.disconnect();
      sheets.forEach((s) => { s.texture.dispose(); s.material.dispose(); });
      geometry.dispose();
      stroke.dispose();
      shadow.dispose();
      yellow.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, [allowFallback]);

  return <div className="scene" ref={host} aria-hidden="true" />;
}
