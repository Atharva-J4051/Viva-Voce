"use client";
import { useEffect, useRef } from "react";
import * as THREE from "three";

// Sample code drawn onto the floating orbital sheets. Decorative only.
const SHEETS = [
  [
    "def verify_token(token: str):",
    "    if not token.strip():",
    "        raise ValueError('Empty')",
    "    return decode_claims(token)",
    "    # validated line range",
  ],
  [
    "export async function login(req) {",
    "  const user = await find(req.email);",
    "  if (!user) return deny();",
    "  return signSession(user.id);",
    "}",
  ],
  [
    "def get_db():",
    "    db = SessionLocal()",
    "    try:",
    "        yield db",
    "    finally:",
    "        db.close()",
  ],
  [
    "def parse_limit(raw: str) -> int:",
    "    qty = int(raw)",
    "    if qty < 1 or qty > 50:",
    "        raise ValueError('Bounds')",
    "    return qty",
  ],
];
const W = 1024, H = 640, TOP = 112, STEP = 78;

function drawSheet(ctx: CanvasRenderingContext2D, lines: string[], lit: number, sweep: number) {
  const grad = ctx.createLinearGradient(0, 0, W, H);
  grad.addColorStop(0, "#101635");
  grad.addColorStop(1, "#090d22");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, W, H);

  // Subtle champagne-gold hairline frame
  ctx.strokeStyle = "rgba(230, 193, 90, 0.45)";
  ctx.lineWidth = 4;
  ctx.strokeRect(8, 8, W - 16, H - 16);

  // Window header dots
  ctx.fillStyle = "rgba(230, 193, 90, 0.72)";
  ctx.beginPath();
  ctx.arc(44, 42, 7, 0, Math.PI * 2);
  ctx.arc(70, 42, 7, 0, Math.PI * 2);
  ctx.arc(96, 42, 7, 0, Math.PI * 2);
  ctx.fill();

  // Animated champagne-gold line spotlight
  const barWidth = (W - 64) * sweep;
  if (barWidth > 1) {
    ctx.fillStyle = "rgba(230, 193, 90, 0.20)";
    ctx.fillRect(32, TOP + lit * STEP - 46, barWidth, 66);
    ctx.fillStyle = "#e6c15a";
    ctx.fillRect(32, TOP + lit * STEP - 46, 6, 66);
  }

  ctx.font = '36px "JetBrains Mono Variable", monospace';
  lines.forEach((line, i) => {
    ctx.fillStyle = i === lit ? "#f7df94" : "#dcd8ec";
    ctx.fillText(line, 56, TOP + i * STEP);
  });
}

function createParticleTexture(): THREE.CanvasTexture {
  const canvas = document.createElement("canvas");
  canvas.width = 64;
  canvas.height = 64;
  const ctx = canvas.getContext("2d")!;
  const grad = ctx.createRadialGradient(32, 32, 0, 32, 32, 32);
  grad.addColorStop(0, "rgba(247, 223, 148, 1)");
  grad.addColorStop(0.35, "rgba(230, 193, 90, 0.55)");
  grad.addColorStop(1, "rgba(230, 193, 90, 0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 64, 64);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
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
    scene.fog = new THREE.Fog(0x080b18, 10, 26);
    const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 60);
    camera.position.z = 11.2;

    // Symmetrical orbital rig framing the centered Analyze dock
    const rig = new THREE.Group();
    scene.add(rig);

    const ringGeoOuter = new THREE.TorusGeometry(4.85, 0.016, 12, 110);
    const ringGeoInner = new THREE.TorusGeometry(3.85, 0.012, 12, 96);
    const ringMatGold = new THREE.MeshBasicMaterial({
      color: 0xe6c15a,
      transparent: true,
      opacity: 0.34,
    });
    const ringMatSapphire = new THREE.MeshBasicMaterial({
      color: 0x6272e8,
      transparent: true,
      opacity: 0.28,
    });
    const outerRing = new THREE.Mesh(ringGeoOuter, ringMatGold);
    outerRing.rotation.set(1.18, 0.28, 0);
    outerRing.position.z = -1.6;
    const innerRing = new THREE.Mesh(ringGeoInner, ringMatSapphire);
    innerRing.rotation.set(-1.12, -0.34, 0.2);
    innerRing.position.z = -1.8;
    rig.add(outerRing, innerRing);

    const gemGeo = new THREE.OctahedronGeometry(0.32, 0);
    const gemMat = new THREE.MeshBasicMaterial({
      color: 0xf7df94,
      wireframe: true,
      transparent: true,
      opacity: 0.36,
    });
    const gemSpots: [number, number, number][] = [
      [-5.1, 0.15, -0.8],
      [5.1, -0.1, -0.8],
      [0, 3.6, -2.5],
      [-2.8, -3.1, -2.0],
      [2.9, 3.1, -2.2],
    ];
    const gems = gemSpots.map(([x, y, z]) => {
      const m = new THREE.Mesh(gemGeo, gemMat);
      m.position.set(x, y, z);
      rig.add(m);
      return { mesh: m, x, y, z };
    });

    const geometry = new THREE.PlaneGeometry(4.0, 2.5);
    const shadow = new THREE.MeshBasicMaterial({ color: 0x03050d, transparent: true, opacity: 0.65 });
    const glowFrameGeo = new THREE.PlaneGeometry(4.08, 2.58);
    const glowFrameMat = new THREE.MeshBasicMaterial({
      color: 0xe6c15a,
      transparent: true,
      opacity: 0.16,
    });

    // Positioned symmetrically around the centered Analyze card
    const spots: [number, number, number, number, number][] = [
      [-4.65, 1.85, -1.2, 0.34, 0.08],
      [4.65, 1.7, -1.3, -0.34, 0.08],
      [-4.25, -2.1, -2.6, 0.26, -0.07],
      [4.3, -2.0, -2.7, -0.26, -0.07],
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
      back.position.set(0.18, -0.2, -0.14);
      const aura = new THREE.Mesh(glowFrameGeo, glowFrameMat);
      aura.position.z = -0.03;
      group.add(back, aura, new THREE.Mesh(geometry, material));
      const [x, y, z, turnY, turnX] = spots[i];
      group.position.set(x, y, z);
      group.rotation.set(turnX, turnY, 0);
      scene.add(group);
      return { group, ctx, texture, material, lines, x, y, z, turnY, turnX, lit: -1, sweep: -1 };
    });

    // Shimmering champagne-gold dust orbiting around the center
    const particleCount = 140;
    const positions = new Float32Array(particleCount * 3);
    for (let i = 0; i < particleCount; i++) {
      const r = (n: number) => Math.abs((Math.sin(i * 127.1 + n * 311.7) * 43758.5453) % 1);
      const angle = r(1) * Math.PI * 2;
      const radius = 2.6 + r(2) * 5.8;
      positions[i * 3] = Math.cos(angle) * radius;
      positions[i * 3 + 1] = Math.sin(angle) * radius * 0.65;
      positions[i * 3 + 2] = -0.5 - r(3) * 8.5;
    }
    const particleGeo = new THREE.BufferGeometry();
    particleGeo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    const particleTexture = createParticleTexture();
    const particleMat = new THREE.PointsMaterial({
      size: 0.19,
      map: particleTexture,
      transparent: true,
      opacity: 0.85,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const particles = new THREE.Points(particleGeo, particleMat);
    rig.add(particles);

    const pointer = { x: 0, y: 0 };
    const smoothPointer = { x: 0, y: 0 };
    const move = (e: PointerEvent) => {
      pointer.x = e.clientX / (window.innerWidth || 1) - 0.5;
      pointer.y = e.clientY / (window.innerHeight || 1) - 0.5;
    };
    window.addEventListener("pointermove", move, { passive: true });

    const resize = () => {
      const { clientWidth: w, clientHeight: h } = el;
      if (!w || !h) return;
      renderer.setSize(w, h);
      camera.aspect = w / h;
      const fit = Math.min(1, camera.aspect / 1.8);
      sheets.forEach((s) => {
        s.group.position.x = s.x * fit;
        s.group.scale.setScalar(0.86 * fit + 0.14);
      });
      rig.scale.setScalar(0.82 * fit + 0.18);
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

      smoothPointer.x += (pointer.x - smoothPointer.x) * 0.06;
      smoothPointer.y += (pointer.y - smoothPointer.y) * 0.06;

      sheets.forEach((s, i) => {
        s.group.position.y = s.y + Math.sin(time * 0.65 + i * 1.6) * 0.16;
        s.group.rotation.y = s.turnY + Math.sin(time * 0.35 + i) * 0.06 + smoothPointer.x * 0.24;
        s.group.rotation.x = s.turnX - smoothPointer.y * 0.18;
        const beat = time / 2.4 + i * 0.45;
        const lit = Math.floor(beat) % s.lines.length;
        const sweep = Math.round(Math.min(1, (beat % 1) * 3) * 20) / 20;
        if (lit !== s.lit || sweep !== s.sweep) {
          drawSheet(s.ctx, s.lines, (s.lit = lit), (s.sweep = sweep));
          s.texture.needsUpdate = true;
        }
      });

      outerRing.rotation.z = time * 0.08 + smoothPointer.x * 0.35;
      outerRing.rotation.x = 1.18 + smoothPointer.y * 0.25;
      innerRing.rotation.z = -time * 0.11 - smoothPointer.x * 0.3;
      innerRing.rotation.y = -0.34 + smoothPointer.x * 0.22;

      gems.forEach((g, i) => {
        g.mesh.rotation.x += dt * (0.28 + i * 0.04);
        g.mesh.rotation.y += dt * (0.34 + i * 0.03);
        g.mesh.position.y = g.y + Math.sin(time * 0.8 + i) * 0.14;
      });

      particles.rotation.z = time * 0.025 + smoothPointer.x * 0.12;
      particles.rotation.x = smoothPointer.y * 0.12;

      camera.position.x += (smoothPointer.x * 2.1 - camera.position.x) * 0.05;
      camera.position.y += (-smoothPointer.y * 1.35 - camera.position.y) * 0.05;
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
      glowFrameGeo.dispose();
      glowFrameMat.dispose();
      shadow.dispose();
      ringGeoOuter.dispose();
      ringGeoInner.dispose();
      ringMatGold.dispose();
      ringMatSapphire.dispose();
      gemGeo.dispose();
      gemMat.dispose();
      particleGeo.dispose();
      particleTexture.dispose();
      particleMat.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, [allowFallback]);

  return <div className="scene" ref={host} aria-hidden="true" />;
}
