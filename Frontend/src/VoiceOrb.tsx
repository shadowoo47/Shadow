import { memo, useEffect, useRef } from "react";

export type OrbMode = "idle" | "listening" | "thinking" | "speaking";

export interface VoiceOrbProps {
  amplitude: number;
  mode: OrbMode;
  isVoxMode?: boolean;
  extraGlow?: boolean;
}

function VoiceOrbComponent({
  amplitude,
  mode,
  isVoxMode = false,
  extraGlow = false,
}: VoiceOrbProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const ampRef = useRef(amplitude);
  const modeRef = useRef<OrbMode>(mode);
  const voxRef = useRef<boolean>(isVoxMode);
  const extraGlowRef = useRef<boolean>(extraGlow);
  const smoothAmpRef = useRef(0);

  ampRef.current = amplitude;
  modeRef.current = mode;
  voxRef.current = isVoxMode;
  extraGlowRef.current = extraGlow;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const SIZE = 460;
    let scale = 1;
    let lastSide = 0;

    const fit = () => {
      const rect = canvas.getBoundingClientRect();
      const side = Math.min(rect.width, rect.height);
      if (!(side > 1) || Math.abs(side - lastSide) < 0.5) return;
      lastSide = side;
      scale = side / SIZE;
      canvas.width = Math.round(side * dpr);
      canvas.height = Math.round(side * dpr);
      ctx.setTransform(dpr * scale, 0, 0, dpr * scale, 0, 0);
    };

    fit();
    const observer = new ResizeObserver(fit);
    observer.observe(canvas);

    const reduceMotion =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const cx = SIZE / 2;
    const cy = SIZE / 2;
    const R = 150;
    let raf = 0;
    let t = 0;

    const haloArcs = Array.from({ length: 7 }, (_, i) => ({
      base: (i / 7) * Math.PI * 2 + i * 0.3,
      span: 0.18 + (i % 3) * 0.12,
      radius: 0.86 + (i % 4) * 0.04,
      speed: (i % 2 ? 1 : -1) * (0.0008 + (i % 3) * 0.0004),
    }));

    const segments = 48;

    // Base inner/mid particles: delicate starlight dots
    const baseParticles = Array.from({ length: 32 }, (_, i) => ({
      angle: (i / 32) * Math.PI * 2,
      dist: 0.42 + Math.random() * 0.36,
      speed: 0.001 + Math.random() * 0.0022,
      size: 0.6 + Math.random() * 0.8,
      phase: Math.random() * Math.PI * 2,
    }));

    // Outer layer crust particles (small delicate particles clustered along outer rim)
    const crustParticles = Array.from({ length: 26 }, (_, i) => ({
      angle: (i / 26) * Math.PI * 2 + Math.random() * 0.25,
      dist: 0.82 + Math.random() * 0.14,
      speed: 0.0006 + Math.random() * 0.0016,
      size: 0.6 + Math.random() * 0.7,
      phase: Math.random() * Math.PI * 2,
    }));

    const particles = [...baseParticles, ...crustParticles];

    const nodes = Array.from({ length: 9 }, (_, i) => ({
      angle: (i / 9) * Math.PI * 2 + (i % 2) * 0.4,
      dist: 0.5 + (i % 3) * 0.14,
      phase: Math.random() * Math.PI * 2,
    }));

    // ---- Personality: organic noise, glances, pointer lean ----------
    // Smooth 1D value noise (seeded per orb, so every orb moves differently).
    const seed = Math.random() * 1000;
    const hash = (n: number) => {
      const x = Math.sin(n * 127.1 + seed * 311.7) * 43758.5453;
      return x - Math.floor(x);
    };
    const noise = (x: number) => {
      const i = Math.floor(x);
      const f = x - i;
      const u = f * f * (3 - 2 * f);
      return hash(i) * (1 - u) + hash(i + 1) * u; // 0..1
    };
    const fbm = (x: number) => noise(x) * 0.6 + noise(x * 2.3 + 17) * 0.3 + noise(x * 5.1 + 41) * 0.1;

    let gazeX = 0;
    let gazeY = 0;
    let glanceX = 0;
    let glanceY = 0;
    let nextGlanceAt = 120 + Math.random() * 240;
    let glanceUntil = 0;
    let leanX = 0;
    let leanY = 0;
    let pointerX = 0;
    let pointerY = 0;
    let pointerNear = false;
    let swirl = 0;

    const onPointer = (e: PointerEvent) => {
      const rect = canvas.getBoundingClientRect();
      const side = Math.min(rect.width, rect.height) || 1;
      const nx = (e.clientX - (rect.left + rect.width / 2)) / (side / 2);
      const ny = (e.clientY - (rect.top + rect.height / 2)) / (side / 2);
      const d = Math.hypot(nx, ny);
      pointerNear = d < 1.8;
      const k = Math.min(1, d) / (d || 1);
      pointerX = nx * k;
      pointerY = ny * k;
    };
    const onLeave = () => (pointerNear = false);
    if (!reduceMotion) {
      window.addEventListener("pointermove", onPointer, { passive: true });
      document.addEventListener("pointerleave", onLeave);
    }

    const mix = (a: number[], b: number[], f: number) => [
      Math.round(a[0] + (b[0] - a[0]) * f),
      Math.round(a[1] + (b[1] - a[1]) * f),
      Math.round(a[2] + (b[2] - a[2]) * f),
    ];
    const CYAN = [56, 225, 255];
    const ICE = [175, 248, 255];
    const VIOLET = [165, 135, 255];

    const draw = () => {
      t += reduceMotion ? 0.15 : 1;
      const m = modeRef.current;
      const inVox = voxRef.current;
      // In VOX mode: decrease global background glow so everything looks like background,
      // while increasing individual glow on every component so elements look alive!
      const hasExtraGlow = extraGlowRef.current && !inVox;

      const rawTarget = Math.min(1, Math.max(0, ampRef.current));
      const idleTarget = m === "idle" ? 0 : rawTarget;
      const damp = m === "listening" ? 0.18 : m === "speaking" ? 0.22 : 0.08;
      smoothAmpRef.current += (idleTarget - smoothAmpRef.current) * damp;
      const amp = reduceMotion ? Math.min(0.25, smoothAmpRef.current) : smoothAmpRef.current;

      // Organic breathing: layered noise instead of a fixed sine.
      const breathe = reduceMotion
        ? Math.sin(t * 0.006) * 0.5 + 0.5
        : Math.min(1, Math.max(0, fbm(t * 0.0045) * 1.25 - 0.1));

      // Glances: every few seconds the core darts somewhere and settles back.
      if (!reduceMotion && t >= nextGlanceAt) {
        const ang = Math.random() * Math.PI * 2;
        const mag = m === "listening" ? 0.5 + Math.random() * 0.5 : 0.25 + Math.random() * 0.6;
        glanceX = Math.cos(ang) * mag;
        glanceY = Math.sin(ang) * mag * 0.7;
        glanceUntil = t + 30 + Math.random() * 70;
        nextGlanceAt = t + (m === "listening" ? 90 : 160) + Math.random() * 320;
      }
      if (t > glanceUntil) {
        glanceX *= 0.9;
        glanceY *= 0.9;
      }
      // Phase personality: curious drift (listening), swirl (thinking).
      let driftX = 0;
      let driftY = 0;
      if (!reduceMotion) {
        if (m === "listening") {
          driftX = (fbm(t * 0.008 + 3) - 0.5) * 1.2;
          driftY = (fbm(t * 0.008 + 77) - 0.5) * 0.9;
        } else if (m === "thinking") {
          driftX = Math.cos(t * 0.035) * 0.35;
          driftY = Math.sin(t * 0.035) * 0.35;
        } else {
          driftX = (fbm(t * 0.003 + 9) - 0.5) * 0.4;
          driftY = (fbm(t * 0.003 + 51) - 0.5) * 0.4;
        }
      }
      swirl += ((m === "thinking" ? 1 : 0) - swirl) * 0.03;
      const tgtLeanX = pointerNear ? pointerX : 0;
      const tgtLeanY = pointerNear ? pointerY : 0;
      leanX += (tgtLeanX - leanX) * 0.04;
      leanY += (tgtLeanY - leanY) * 0.04;
      const gTx = glanceX + driftX + leanX * 0.9;
      const gTy = glanceY + driftY + leanY * 0.9;
      const gk = t <= glanceUntil ? 0.16 : 0.05; // glances are quick, settling is slow
      gazeX += (gTx - gazeX) * gk;
      gazeY += (gTy - gazeY) * gk;

      let energy: number;
      let accent: number[];
      let rotSpeed: number;
      if (m === "idle") {
        energy = 0.14 + breathe * 0.08;
        accent = CYAN;
        rotSpeed = 0.0006;
      } else if (m === "listening") {
        energy = 0.22 + amp * 0.95;
        accent = mix(CYAN, ICE, Math.min(1, amp * 1.2));
        rotSpeed = 0.001 + amp * 0.004;
      } else if (m === "thinking") {
        const pulse = Math.sin(t * 0.05) * 0.5 + 0.5;
        energy = 0.32 + pulse * 0.22;
        accent = mix(CYAN, VIOLET, 0.35 + Math.sin(t * 0.02) * 0.15);
        rotSpeed = 0.006;
      } else {
        // Speaking: amplitude-reactive pulses with a little noisy punch.
        energy = 0.26 + amp * 0.9 + (reduceMotion ? 0 : (noise(t * 0.12) - 0.5) * amp * 0.25);
        accent = mix(CYAN, ICE, 0.3 + amp * 0.3);
        rotSpeed = 0.0016 + amp * 0.004;
      }

      const rgb = `${accent[0]}, ${accent[1]}, ${accent[2]}`;

      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.setTransform(dpr * scale, 0, 0, dpr * scale, 0, 0);
      ctx.save();
      // The whole body leans a little toward the cursor.
      ctx.translate(cx + leanX * 7, cy + leanY * 7);

      // Global background glow:
      // In VOX mode: disabled so background stays pitch-black and clean
      // In message mode background orb: active for backdrop ambiance
      if (hasExtraGlow) {
        const glowRadius = R * (1.18 + energy * 0.32);
        const ambGlow = ctx.createRadialGradient(0, 0, R * 0.12, 0, 0, glowRadius);
        ambGlow.addColorStop(0, `rgba(${rgb}, ${0.24 + energy * 0.12})`);
        ambGlow.addColorStop(0.32, `rgba(${rgb}, ${0.12 + energy * 0.08})`);
        ambGlow.addColorStop(0.68, `rgba(${ICE[0]}, ${ICE[1]}, ${ICE[2]}, 0.04)`);
        ambGlow.addColorStop(1, `rgba(${rgb}, 0)`);
        ctx.save();
        ctx.fillStyle = ambGlow;
        ctx.beginPath();
        ctx.arc(0, 0, glowRadius, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      // Individual glow settings: VOX mode gets enhanced individual element glow
      const waveGlowBlur = inVox ? 16 : hasExtraGlow ? 12 : 3;
      const ringGlowBlur = inVox ? 14 : hasExtraGlow ? 10 : 2;
      const segGlowBlur = inVox ? 15 : hasExtraGlow ? 12 : 3;
      const arcGlowBlur = inVox ? 17 : hasExtraGlow ? 14 : 3;
      const particleGlowBlur = inVox ? 7 : hasExtraGlow ? 5 : 2;
      const nucleusGlowBlur = inVox ? 26 : hasExtraGlow ? 18 : 4;

      // 1. Radial equalizer wave bars (vibrant individual glow)
      const waveBars = 96;
      const waveBase = R * 0.66;
      const waveGain =
        m === "listening"
          ? 28 + amp * 56
          : m === "speaking"
          ? 22 + amp * 48
          : m === "thinking"
          ? 10
          : 5;

      ctx.save();
      ctx.shadowColor = inVox
        ? `rgba(${rgb}, 1.0)`
        : `rgba(${rgb}, ${hasExtraGlow ? 0.95 : 0.75})`;
      ctx.shadowBlur = waveGlowBlur;
      ctx.lineWidth = inVox ? 1.7 : hasExtraGlow ? 1.6 : 1.4;
      ctx.strokeStyle = inVox
        ? `rgba(${ICE[0]}, ${ICE[1]}, ${ICE[2]}, 0.96)`
        : `rgba(${rgb}, 0.85)`;
      ctx.beginPath();
      for (let i = 0; i <= waveBars; i++) {
        const a = (i / waveBars) * Math.PI * 2;
        const osc =
          Math.sin(a * 6 + t * 0.06) * 0.5 +
          Math.sin(a * 11 - t * 0.03) * 0.3 +
          Math.sin(a * 3 + t * 0.02) * 0.2;
        const r = waveBase + osc * waveGain * (0.5 + energy);
        const x = Math.cos(a) * r;
        const y = Math.sin(a) * r;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.stroke();
      ctx.restore();

      // 2. Concentric geometric rings (crisp, electric line glow)
      const drawRing = (
        radius: number,
        alpha: number,
        width: number,
        dash?: number[],
        offset = 0,
        blur = ringGlowBlur,
      ) => {
        ctx.save();
        ctx.shadowColor = inVox
          ? `rgba(${rgb}, 1.0)`
          : `rgba(${rgb}, ${Math.min(0.9, alpha + 0.2)})`;
        ctx.shadowBlur = blur;
        ctx.beginPath();
        ctx.lineWidth = inVox ? width * 1.2 : width;
        ctx.strokeStyle = inVox
          ? `rgba(${ICE[0]}, ${ICE[1]}, ${ICE[2]}, ${Math.min(1, alpha + 0.28)})`
          : `rgba(${rgb}, ${alpha})`;
        if (dash) {
          ctx.setLineDash(dash);
          ctx.lineDashOffset = offset;
        }
        ctx.arc(0, 0, radius, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      };

      drawRing(R * 0.72, 0.42 + energy * 0.2, 1.1, undefined, 0, ringGlowBlur);
      drawRing(
        R * 0.92,
        0.28 + energy * 0.18,
        0.95,
        [2, 10],
        t * (m === "thinking" ? 1.4 : 0.4),
        ringGlowBlur,
      );
      drawRing(
        R * 0.56,
        0.28 + energy * 0.18,
        0.95,
        [1, 6],
        -t * (m === "thinking" ? 1.1 : 0.3),
        ringGlowBlur,
      );

      // 3. Segmented rotating ring (high contrast glowing segments)
      const segAlpha = m === "thinking" ? 0.78 : 0.35 + energy * 0.24;
      const segLen = m === "thinking" ? 0.06 : 0.03;
      ctx.save();
      ctx.shadowColor = inVox ? `rgba(${rgb}, 1.0)` : `rgba(${rgb}, 0.8)`;
      ctx.shadowBlur = segGlowBlur;
      ctx.rotate(t * rotSpeed * 6);
      for (let i = 0; i < segments; i++) {
        const a = (i / segments) * Math.PI * 2;
        const lit = m === "thinking" ? (Math.sin(a * 3 - t * 0.06) > 0.2 ? 1 : 0.25) : 1;
        ctx.beginPath();
        ctx.strokeStyle = inVox
          ? `rgba(${ICE[0]}, ${ICE[1]}, ${ICE[2]}, ${Math.min(1, segAlpha * lit + 0.25)})`
          : `rgba(${rgb}, ${Math.min(1, segAlpha * lit)})`;
        ctx.lineWidth = inVox ? 2.0 : hasExtraGlow ? 1.8 : 1.6;
        const rr = R * 0.82;
        ctx.arc(0, 0, rr, a - segLen, a + segLen);
        ctx.stroke();
      }
      ctx.restore();

      // 4. Fragmented halo arcs (sharp neon arcs)
      haloArcs.forEach((arc) => {
        const a0 = arc.base + t * (arc.speed + rotSpeed * 0.4);
        const rr = R * arc.radius;
        const flick = 0.6 + Math.sin(t * 0.04 + arc.base) * 0.4;
        const arcAlpha = Math.min(0.98, (0.28 + energy * 0.36) * flick);
        ctx.save();
        ctx.shadowColor = inVox ? `rgba(${rgb}, 1.0)` : `rgba(${rgb}, 0.8)`;
        ctx.shadowBlur = arcGlowBlur;
        ctx.beginPath();
        ctx.lineWidth = inVox ? 2.4 : hasExtraGlow ? 2.1 : 1.8;
        ctx.strokeStyle = inVox
          ? `rgba(${ICE[0]}, ${ICE[1]}, ${ICE[2]}, ${Math.min(1, arcAlpha + 0.2)})`
          : `rgba(${rgb}, ${arcAlpha})`;
        ctx.arc(0, 0, rr, a0, a0 + arc.span);
        ctx.stroke();
        ctx.restore();
      });

      // 5. Thinking filaments
      if (m === "thinking") {
        for (let i = 0; i < nodes.length; i++) {
          const n = nodes[i];
          const na = n.angle + t * 0.004;
          const nx = Math.cos(na) * R * n.dist;
          const ny = Math.sin(na) * R * n.dist;
          const link = Math.sin(t * 0.03 + n.phase);
          if (link > 0.45) {
            const nb = nodes[(i + 2) % nodes.length];
            const ba = nb.angle + t * 0.004;
            const bx = Math.cos(ba) * R * nb.dist;
            const by = Math.sin(ba) * R * nb.dist;
            const g = ctx.createLinearGradient(nx, ny, bx, by);
            g.addColorStop(0, `rgba(${rgb}, ${(link - 0.45) * 0.7})`);
            g.addColorStop(1, "rgba(150,120,245,0)");
            ctx.save();
            ctx.shadowColor = `rgba(${VIOLET[0]},${VIOLET[1]},${VIOLET[2]}, ${inVox ? 1.0 : 0.7})`;
            ctx.shadowBlur = inVox ? 10 : 2;
            ctx.strokeStyle = g;
            ctx.lineWidth = 1.1;
            ctx.beginPath();
            ctx.moveTo(nx, ny);
            ctx.lineTo(bx, by);
            ctx.stroke();
            ctx.restore();
          }
          ctx.save();
          ctx.shadowColor = inVox ? `rgba(${rgb}, 1.0)` : `rgba(${rgb}, 0.85)`;
          ctx.shadowBlur = inVox ? 12 : 3;
          ctx.beginPath();
          ctx.fillStyle = `rgba(${rgb}, ${0.75 + link * 0.25})`;
          ctx.arc(nx, ny, 1.8, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }

        const scan = t * 0.08;
        ctx.save();
        ctx.shadowColor = inVox ? `rgba(${rgb}, 1.0)` : `rgba(${ICE[0]},${ICE[1]},${ICE[2]}, 0.8)`;
        ctx.shadowBlur = inVox ? 14 : 3;
        ctx.beginPath();
        ctx.lineWidth = 1.9;
        ctx.strokeStyle = `rgba(${ICE[0]},${ICE[1]},${ICE[2]}, 0.7)`;
        ctx.arc(0, 0, R * 0.82, scan, scan + 0.5);
        ctx.stroke();
        ctx.restore();

        for (let k = 0; k < 3; k++) {
          const prog = ((t * 0.01 + k / 3) % 1);
          const pr = R * (0.9 - prog * 0.55);
          drawRing(pr, (1 - prog) * 0.35, 0.95, undefined, 0, inVox ? 10 : 2);
        }
      }

      // 6. Audio ripples (crisp individual ripple lines)
      if (m === "listening" || m === "speaking") {
        const rippleCount = 3;
        const coreBase = R * 0.35;
        for (let k = 0; k < rippleCount; k++) {
          const prog = ((t * 0.012 + k / rippleCount) % 1);
          const rr = coreBase + prog * (R * 0.65);
          const a = (1 - prog) * (0.2 + amp * 0.5);
          drawRing(rr, a, 1 + (m === "speaking" ? amp : 0), undefined, 0, inVox ? 12 : 2);
        }
      }

      // 7. Individual Particles (Inner starlight + delicate outer crust particles)
      const particleEnergy = m === "idle" ? 0.22 : energy;
      particles.forEach((p) => {
        p.angle += p.speed * (1 + particleEnergy * 1.8 + swirl * 3) * (reduceMotion ? 0.2 : 1);
        const wob = Math.sin(t * 0.03 + p.phase) * 5;
        const r = R * 0.5 * p.dist * (1 + particleEnergy * 0.3) + wob;
        // Inner particles follow the gaze a bit (parallax), outer crust less.
        const follow = (1 - p.dist) * 10;
        const x = Math.cos(p.angle) * r + gazeX * follow;
        const y = Math.sin(p.angle) * r + gazeY * follow;
        const pa = Math.min(
          1.0,
          0.3 + particleEnergy * 0.45 + Math.sin(t * 0.05 + p.phase) * 0.25,
        );

        ctx.save();
        ctx.shadowColor = inVox ? `rgba(${rgb}, 1.0)` : `rgba(${ICE[0]}, ${ICE[1]}, ${ICE[2]}, 0.8)`;
        ctx.shadowBlur = particleGlowBlur;
        ctx.fillStyle = inVox
          ? `rgba(255, 255, 255, ${pa})`
          : `rgba(230, 252, 255, ${pa * 0.9})`;
        ctx.beginPath();
        ctx.arc(
          x,
          y,
          (inVox ? p.size * 1.15 : p.size) * (1 + particleEnergy * 0.25),
          0,
          Math.PI * 2,
        );
        ctx.fill();
        ctx.restore();
      });

      // 8. Central Nucleus (blazing, vivid core star)
      const nucR = R * (0.15 + energy * 0.04);
      ctx.save();
      ctx.translate(gazeX * R * 0.09, gazeY * R * 0.09);
      const nucleus = ctx.createRadialGradient(0, 0, 0, 0, 0, nucR);
      nucleus.addColorStop(0, "rgba(255, 255, 255, 1.0)");
      nucleus.addColorStop(0.35, `rgba(${ICE[0]}, ${ICE[1]}, ${ICE[2]}, ${inVox ? 0.95 : 0.8})`);
      nucleus.addColorStop(0.72, `rgba(${rgb}, ${inVox ? 0.65 : 0.45})`);
      nucleus.addColorStop(1, `rgba(${rgb}, 0)`);

      ctx.save();
      ctx.shadowColor = inVox ? `rgba(${rgb}, 1.0)` : `rgba(${rgb}, 0.8)`;
      ctx.shadowBlur = nucleusGlowBlur;
      ctx.fillStyle = nucleus;
      ctx.beginPath();
      ctx.arc(0, 0, nucR, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      ctx.restore();

      ctx.restore();

      raf = requestAnimationFrame(draw);
    };

    draw();
    return () => {
      cancelAnimationFrame(raf);
      observer.disconnect();
      window.removeEventListener("pointermove", onPointer);
      document.removeEventListener("pointerleave", onLeave);
    };
  }, []);

  const canvasEl = <canvas ref={canvasRef} className="size-full pointer-events-none" aria-hidden="true" />;
  // The wrapper div is ALWAYS rendered. The animation effect is mount-only
  // and draws to the canvas element captured at mount; a stable element
  // tree keeps the loop alive across every mode switch (re-parenting the
  // canvas would leave the new one permanently blank).
  return (
    <div className="size-full cursor-default">
      {canvasEl}
    </div>
  );
}

const VoiceOrb = memo(VoiceOrbComponent);
export default VoiceOrb;
