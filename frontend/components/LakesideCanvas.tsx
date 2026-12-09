"use client";

import { useEffect, useRef, useState } from "react";

type RGB = [number, number, number];

type SeasonPalette = {
  skyA: RGB;
  skyB: RGB;
  hillA: RGB;
  hillB: RGB;
  shoreA: RGB;
  shoreB: RGB;
  canopyA: RGB;
  canopyB: RGB;
  waterA: RGB;
  waterB: RGB;
  glow: RGB;
  sparkle: RGB;
  particle: RGB;
  trunkA: RGB;
  trunkB: RGB;
};

// Summer (lakeside.py original) -> Autumn -> Winter -> Spring
const SEASONS: SeasonPalette[] = [
  {
    // Summer
    skyA: [34, 75, 72],
    skyB: [168, 215, 191],
    hillA: [18, 55, 45],
    hillB: [72, 112, 88],
    shoreA: [28, 62, 13],
    shoreB: [190, 225, 73],
    canopyA: [8, 34, 10],
    canopyB: [186, 226, 73],
    waterA: [12, 70, 77],
    waterB: [79, 169, 162],
    glow: [120, 130, 100],
    sparkle: [224, 251, 220],
    particle: [153, 191, 57],
    trunkA: [19, 19, 12],
    trunkB: [89, 65, 36],
  },
  {
    // Autumn
    skyA: [94, 58, 44],
    skyB: [236, 194, 138],
    hillA: [64, 42, 32],
    hillB: [144, 96, 62],
    shoreA: [72, 54, 20],
    shoreB: [206, 162, 66],
    canopyA: [68, 22, 10],
    canopyB: [230, 138, 42],
    waterA: [32, 62, 76],
    waterB: [136, 156, 148],
    glow: [155, 112, 62],
    sparkle: [255, 232, 190],
    particle: [224, 118, 44],
    trunkA: [24, 18, 14],
    trunkB: [96, 66, 38],
  },
  {
    // Winter
    skyA: [46, 64, 82],
    skyB: [196, 214, 228],
    hillA: [40, 56, 70],
    hillB: [146, 168, 184],
    shoreA: [116, 134, 146],
    shoreB: [234, 244, 248],
    canopyA: [36, 50, 58],
    canopyB: [204, 222, 232],
    waterA: [22, 50, 72],
    waterB: [116, 160, 188],
    glow: [112, 136, 156],
    sparkle: [240, 248, 255],
    particle: [236, 246, 255],
    trunkA: [22, 24, 26],
    trunkB: [86, 84, 82],
  },
  {
    // Spring
    skyA: [50, 90, 96],
    skyB: [208, 232, 226],
    hillA: [26, 70, 56],
    hillB: [104, 156, 116],
    shoreA: [42, 94, 32],
    shoreB: [176, 224, 116],
    canopyA: [32, 66, 42],
    canopyB: [236, 182, 198],
    waterA: [20, 86, 94],
    waterB: [112, 194, 186],
    glow: [135, 125, 115],
    sparkle: [255, 238, 244],
    particle: [246, 188, 204],
    trunkA: [22, 20, 14],
    trunkB: [92, 68, 40],
  },
];

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

function lerpRGB(a: RGB, b: RGB, t: number): RGB {
  return [lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t)];
}

function interpolateSeason(timeSec: number): SeasonPalette {
  const seasonDuration = 11; // seconds per season (44s full 4-season cycle)
  const total = SEASONS.length;
  const pos = (timeSec / seasonDuration) % total;
  const idxA = Math.floor(pos);
  const idxB = (idxA + 1) % total;
  const frac = pos - idxA;
  // Smooth transition in the last 40% of each season
  const blend = frac < 0.6 ? 0 : (frac - 0.6) / 0.4;
  const smooth = blend * blend * (3 - 2 * blend);

  const A = SEASONS[idxA];
  const B = SEASONS[idxB];
  return {
    skyA: lerpRGB(A.skyA, B.skyA, smooth),
    skyB: lerpRGB(A.skyB, B.skyB, smooth),
    hillA: lerpRGB(A.hillA, B.hillA, smooth),
    hillB: lerpRGB(A.hillB, B.hillB, smooth),
    shoreA: lerpRGB(A.shoreA, B.shoreA, smooth),
    shoreB: lerpRGB(A.shoreB, B.shoreB, smooth),
    canopyA: lerpRGB(A.canopyA, B.canopyA, smooth),
    canopyB: lerpRGB(A.canopyB, B.canopyB, smooth),
    waterA: lerpRGB(A.waterA, B.waterA, smooth),
    waterB: lerpRGB(A.waterB, B.waterB, smooth),
    glow: lerpRGB(A.glow, B.glow, smooth),
    sparkle: lerpRGB(A.sparkle, B.sparkle, smooth),
    particle: lerpRGB(A.particle, B.particle, smooth),
    trunkA: lerpRGB(A.trunkA, B.trunkA, smooth),
    trunkB: lerpRGB(A.trunkB, B.trunkB, smooth),
  };
}

function mulberry32(seed: number) {
  let a = seed >>> 0;
  return function rand() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function clamp01(v: number): number {
  return v < 0 ? 0 : v > 1 ? 1 : v;
}

function clampByte(v: number): number {
  return v < 0 ? 0 : v > 255 ? 255 : v | 0;
}

function ellipseVal(x: number, y: number, cx: number, cy: number, rx: number, ry: number): number {
  const dx = (x - cx) / rx;
  const dy = (y - cy) / ry;
  return dx * dx + dy * dy;
}

// Region codes for dynamic 4-season recoloring
const REG_SKY = 0;
const REG_HILL = 1;
const REG_SHORE = 2;
const REG_CANOPY = 3;
const REG_WILLOW = 4;
const REG_TRUNK = 5;
const REG_WATER = 6;

type SceneData = {
  w: number;
  h: number;
  s: number;
  region: Uint8Array;
  tone: Float32Array;
  shade: Float32Array;
  noiseGrid: Float32Array;
  swingX1: number;
  swingX2: number;
  swingY: number;
  ropeLen: number;
  glowCx: number;
  glowCy: number;
  leaves: { x: number; y: number; speed: number; phase: number }[];
};

function buildScene(isHero: boolean): SceneData {
  const w = isHero ? 260 : 144;
  const h = isHero ? 148 : 172;
  const s = 4;
  const rand = mulberry32(19);
  const total = w * h;
  const noiseGrid = new Float32Array(total);

  const addNoise = (scale: number, weight: number) => {
    const gw = Math.max(2, Math.floor(w / scale) + 2);
    const gh = Math.max(2, Math.floor(h / scale) + 2);
    const grid = new Float32Array(gw * gh);
    for (let i = 0; i < grid.length; i += 1) grid[i] = rand();

    for (let y = 0; y < h; y += 1) {
      const yy = y / scale;
      const j = yy | 0;
      let v = yy - j;
      v = v * v * (3 - 2 * v);
      for (let x = 0; x < w; x += 1) {
        const xx = x / scale;
        const i = xx | 0;
        let u = xx - i;
        u = u * u * (3 - 2 * u);
        const row0 = grid[j * gw + i] * (1 - u) + grid[j * gw + i + 1] * u;
        const row1 = grid[(j + 1) * gw + i] * (1 - u) + grid[(j + 1) * gw + i + 1] * u;
        noiseGrid[y * w + x] += weight * (row0 * (1 - v) + row1 * v);
      }
    }
  };

  addNoise(22, 0.48);
  addNoise(8, 0.30);
  addNoise(3, 0.15);
  addNoise(1, 0.07);

  const region = new Uint8Array(total);
  const tone = new Float32Array(total);
  const shade = new Float32Array(total);
  shade.fill(1);

  const crowns: [number, number, number, number][] = isHero
    ? [
        [0, 8, 46, 34],
        [44, 4, 44, 28],
        [88, 4, 42, 22],
        [135, 6, 46, 26],
        [185, 8, 50, 30],
        [238, 12, 42, 38],
        [22, 30, 36, 20],
        [198, 26, 34, 18],
      ]
    : [
        [0, 9, 38, 38],
        [35, 3, 35, 32],
        [65, 4, 34, 24],
        [100, 8, 42, 32],
        [137, 13, 32, 44],
        [13, 35, 30, 22],
        [42, 22, 24, 19],
        [112, 29, 27, 19],
      ];

  const hillBase = isHero ? 60 : 73;
  const hillEnd = isHero ? 78 : 92;
  const lakeStart = isHero ? 72 : 86;
  const shoreBase = isHero ? 112 : 126;

  for (let y = 0; y < h; y += 1) {
    for (let x = 0; x < w; x += 1) {
      const idx = y * w + x;
      const n = noiseGrid[idx];

      region[idx] = REG_SKY;
      tone[idx] = clamp01(n);

      const hill =
        hillBase +
        (isHero ? 6 : 8) * Math.sin(x / (isHero ? 26 : 19)) +
        (isHero ? 5 : 7) * Math.sin(x / (isHero ? 12 : 9)) +
        12 * (n - 0.5);
      if (y > hill && y < hillEnd) {
        region[idx] = REG_HILL;
        tone[idx] = clamp01(n);
      }

      const shoreLine = shoreBase + 3 * Math.sin(x / (isHero ? 24 : 18));
      if (y >= lakeStart && y < shoreLine) {
        region[idx] = REG_WATER;
        tone[idx] = clamp01(n);
      } else if (y >= shoreLine) {
        region[idx] = REG_SHORE;
        tone[idx] = clamp01(n * 1.6);
        const shadowHit = isHero
          ? ellipseVal(x, y, 185, 134, 88, 16) < 1 + 0.5 * (n - 0.5)
          : ellipseVal(x, y, 98, 150, 65, 19) < 1 + 0.5 * (n - 0.5);
        if (shadowHit) shade[idx] = 0.37;
      }

      let minCrown = Infinity;
      for (let c = 0; c < crowns.length; c += 1) {
        const [cx, cy, rx, ry] = crowns[c];
        const ev = ellipseVal(x, y, cx, cy, rx, ry);
        if (ev < minCrown) minCrown = ev;
      }
      if (minCrown < 1 + 1.6 * (n - 0.5)) {
        region[idx] = REG_CANOPY;
        tone[idx] = clamp01((n - 0.28) * 2.4);
        shade[idx] = 1;
      }
    }
  }

  // Hanging willow strands
  const strandCount = isHero ? 115 : 85;
  const maxWillowX = isHero ? 82 : 53;
  for (let k = 0; k < strandCount; k += 1) {
    const a = Math.floor(rand() * maxWillowX);
    const start = (isHero ? 22 : 30) + Math.floor(rand() * 26);
    const length = 5 + Math.floor(rand() * (isHero ? 36 : 38));
    for (let j = 0; j < length; j += 1) {
      const yy = start + j;
      const xx = Math.floor(a + 2 * Math.sin(j / 8 + k));
      if (xx >= 0 && xx < w && yy < h && rand() > 0.25) {
        const idx = yy * w + xx;
        region[idx] = REG_WILLOW;
        tone[idx] = 0.25 + rand() * 0.7;
        shade[idx] = 1;
      }
    }
  }

  // Trunk & branching limb on right side
  for (let y = 0; y < h; y += 1) {
    for (let x = 0; x < w; x += 1) {
      const idx = y * w + x;
      const n = noiseGrid[idx];
      const isTrunk = isHero
        ? x > 236 - 0.0009 * (y - 65) ** 2 + 3 * Math.sin(y / 20) && y < 122 + 3 * Math.sin(x)
        : x > 128 - 0.0009 * (y - 75) ** 2 + 3 * Math.sin(y / 20) && y < 137 + 3 * Math.sin(x);
      const isBranch = isHero
        ? Math.abs(y - (24 + 0.32 * (x - 132))) < 3 + Math.max(x - 132, 0) * 0.06 &&
          x > 122 &&
          x < 252
        : Math.abs(y - (30 + 0.36 * (x - 80))) < 3 + Math.max(x - 80, 0) * 0.07 &&
          x > 65 &&
          x < 139;

      if (isTrunk || isBranch) {
        region[idx] = REG_TRUNK;
        tone[idx] = clamp01(n * 0.8 + 0.12 * Math.sin(x * 2.3));
        shade[idx] = 1;
      }
    }
  }

  const leaves = Array.from({ length: isHero ? 32 : 24 }, () => ({
    x: rand() * w,
    y: rand() * h,
    speed: 3 + rand() * 6,
    phase: rand() * 6,
  }));

  return {
    w,
    h,
    s,
    region,
    tone,
    shade,
    noiseGrid,
    swingX1: isHero ? 154 : 78,
    swingX2: isHero ? 178 : 101,
    swingY: isHero ? 34 : 40,
    ropeLen: isHero ? 60 : 79,
    glowCx: isHero ? 88 : 44,
    glowCy: isHero ? 92 : 109,
    leaves,
  };
}

type LakesideCanvasProps = {
  variant?: "card" | "hero";
};

export default function LakesideCanvas({ variant = "card" }: LakesideCanvasProps) {
  const isHero = variant === "hero";
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const [paused, setPaused] = useState(false);
  const pausedRef = useRef(false);

  useEffect(() => {
    pausedRef.current = paused;
  }, [paused]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) return;

    const scene = buildScene(isHero);
    const { w: W, h: H, s: S } = scene;
    canvas.width = W * S;
    canvas.height = H * S;

    const imgData = ctx.createImageData(W * S, H * S);
    const pixels = imgData.data;
    const stride = W * S * 4;

    const reducedMotion =
      typeof window !== "undefined" &&
      window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let inView = true;
    const observer =
      typeof IntersectionObserver !== "undefined" && wrapRef.current
        ? new IntersectionObserver(
            (entries) => {
              inView = entries[0]?.isIntersecting ?? true;
            },
            { threshold: 0.05 },
          )
        : null;
    if (observer && wrapRef.current) observer.observe(wrapRef.current);

    let t = 0;
    let lastTime = performance.now();
    let frameAcc = 0;
    let rafId = 0;

    const renderFrame = (timeSec: number) => {
      const pal = interpolateSeason(timeSec);
      const glowCenterX = scene.glowCx + 4 * Math.sin(timeSec * 0.3);

      for (let y = 0; y < H; y += 1) {
        const py0 = y * S;
        for (let x = 0; x < W; x += 1) {
          const idx = y * W + x;
          const reg = scene.region[idx];
          const tn = scene.tone[idx];
          const sh = scene.shade[idx];

          let r = 0;
          let g = 0;
          let b = 0;

          if (reg === REG_SKY) {
            r = pal.skyA[0] + (pal.skyB[0] - pal.skyA[0]) * tn;
            g = pal.skyA[1] + (pal.skyB[1] - pal.skyA[1]) * tn;
            b = pal.skyA[2] + (pal.skyB[2] - pal.skyA[2]) * tn;
          } else if (reg === REG_HILL) {
            r = pal.hillA[0] + (pal.hillB[0] - pal.hillA[0]) * tn;
            g = pal.hillA[1] + (pal.hillB[1] - pal.hillA[1]) * tn;
            b = pal.hillA[2] + (pal.hillB[2] - pal.hillA[2]) * tn;
          } else if (reg === REG_SHORE) {
            r = (pal.shoreA[0] + (pal.shoreB[0] - pal.shoreA[0]) * tn) * sh;
            g = (pal.shoreA[1] + (pal.shoreB[1] - pal.shoreA[1]) * tn) * sh;
            b = (pal.shoreA[2] + (pal.shoreB[2] - pal.shoreA[2]) * tn) * sh;
          } else if (reg === REG_CANOPY || reg === REG_WILLOW) {
            const sway = 0.95 + 0.05 * Math.sin(x * 0.3 + y * 0.1 + timeSec);
            r = (pal.canopyA[0] + (pal.canopyB[0] - pal.canopyA[0]) * tn) * sway;
            g = (pal.canopyA[1] + (pal.canopyB[1] - pal.canopyA[1]) * tn) * sway;
            b = (pal.canopyA[2] + (pal.canopyB[2] - pal.canopyA[2]) * tn) * sway;
          } else if (reg === REG_TRUNK) {
            r = pal.trunkA[0] + (pal.trunkB[0] - pal.trunkA[0]) * tn;
            g = pal.trunkA[1] + (pal.trunkB[1] - pal.trunkA[1]) * tn;
            b = pal.trunkA[2] + (pal.trunkB[2] - pal.trunkA[2]) * tn;
          } else {
            // Water
            const wave =
              0.5 +
              0.22 * Math.sin(y * 1.9 + x * 0.14 + timeSec * 2) +
              0.15 * Math.sin(x * 0.37 - y * 0.8 - timeSec * 1.5) +
              0.13 * Math.sin(y * 3.2 + x * 0.08 + timeSec);
            const wt = clamp01(wave);
            r = pal.waterA[0] + (pal.waterB[0] - pal.waterA[0]) * wt;
            g = pal.waterA[1] + (pal.waterB[1] - pal.waterA[1]) * wt;
            b = pal.waterA[2] + (pal.waterB[2] - pal.waterA[2]) * wt;

            const dx = (x - glowCenterX) / 24;
            const dy = (y - scene.glowCy) / 12;
            const glow = Math.exp(-(dx * dx + dy * dy));
            const glowScale = glow * clamp01(wave * 1.5);
            r += glowScale * pal.glow[0];
            g += glowScale * pal.glow[1];
            b += glowScale * pal.glow[2];

            if (glow > 0.15 && wave > 0.45 && Math.sin(x * 12.989 + y * 78.233 + timeSec * 2.4) > 0.96) {
              r = pal.sparkle[0];
              g = pal.sparkle[1];
              b = pal.sparkle[2];
            }
          }

          const qr = (clampByte(r) >> 4) << 4;
          const qg = (clampByte(g) >> 4) << 4;
          const qb = (clampByte(b) >> 4) << 4;

          const dr = (qr * 0.48) | 0;
          const dg = (qg * 0.48) | 0;
          const db = (qb * 0.48) | 0;

          const level = (scene.noiseGrid[idx] * 4) | 0;
          const hr = level > 1 ? Math.min(255, (qr * 1.18) | 0) : qr;
          const hg = level > 1 ? Math.min(255, (qg * 1.18) | 0) : qg;
          const hb = level > 1 ? Math.min(255, (qb * 1.18) | 0) : qb;

          const px0 = x * S * 4;
          for (let sy = 0; sy < S; sy += 1) {
            const rowOffset = (py0 + sy) * stride + px0;
            const isBorderY = sy === 0 || sy === S - 1;
            for (let sx = 0; sx < S; sx += 1) {
              const off = rowOffset + sx * 4;
              if (isBorderY || sx === 0 || sx === S - 1) {
                pixels[off] = dr;
                pixels[off + 1] = dg;
                pixels[off + 2] = db;
              } else if (level > 1 && sx === 1 && (sy === 1 || sy === 2)) {
                pixels[off] = hr;
                pixels[off + 1] = hg;
                pixels[off + 2] = hb;
              } else {
                pixels[off] = qr;
                pixels[off + 1] = qg;
                pixels[off + 2] = qb;
              }
              pixels[off + 3] = 255;
            }
          }
        }
      }

      ctx.putImageData(imgData, 0, 0);

      // Wooden swing pendulum
      const angle = 0.075 * Math.sin(timeSec * 1.15);
      const shift = Math.sin(angle) * scene.ropeLen * S;
      const drop = Math.cos(angle) * scene.ropeLen * S;

      for (const ax of [scene.swingX1 * S, scene.swingX2 * S]) {
        const ay = scene.swingY * S;
        const bx = ax + shift;
        const by = ay + drop;
        ctx.strokeStyle = "rgb(157, 137, 91)";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(bx, by);
        ctx.stroke();

        ctx.strokeStyle = "rgb(212, 189, 133)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(ax + 1, ay);
        ctx.lineTo(bx + 1, by);
        ctx.stroke();
      }

      const seatSpan = (scene.swingX2 - scene.swingX1) * S;
      const seatX = scene.swingX1 * S + shift;
      const seatY = scene.swingY * S + drop;
      ctx.fillStyle = "rgb(94, 63, 36)";
      ctx.beginPath();
      ctx.moveTo(seatX - 8, seatY - 2);
      ctx.lineTo(seatX + seatSpan + 8, seatY - 2);
      ctx.lineTo(seatX + seatSpan + 5, seatY + 7);
      ctx.lineTo(seatX - 5, seatY + 7);
      ctx.closePath();
      ctx.fill();

      ctx.strokeStyle = "rgb(191, 153, 91)";
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.moveTo(seatX - 8, seatY - 2);
      ctx.lineTo(seatX + seatSpan + 8, seatY - 2);
      ctx.stroke();

      // Drifting seasonal leaves / petals / snow
      ctx.fillStyle = `rgb(${pal.particle[0] | 0}, ${pal.particle[1] | 0}, ${pal.particle[2] | 0})`;
      for (const leaf of scene.leaves) {
        const yy = (leaf.y + timeSec * leaf.speed) % H;
        const xx = (leaf.x + timeSec * 2 + 4 * Math.sin(timeSec + leaf.phase)) % W;
        if (yy > 28) {
          ctx.beginPath();
          ctx.ellipse(xx * S, yy * S, 2.2, 1.2, 0.2, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    };

    renderFrame(0);
    if (reducedMotion) {
      return () => {
        observer?.disconnect();
      };
    }

    const tick = (now: number) => {
      const dt = Math.min((now - lastTime) / 1000, 0.1);
      lastTime = now;

      if (inView && !pausedRef.current) {
        t += dt;
        frameAcc += dt;
        if (frameAcc >= 1 / 30) {
          frameAcc = 0;
          renderFrame(t);
        }
      }
      rafId = requestAnimationFrame(tick);
    };

    rafId = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(rafId);
      observer?.disconnect();
    };
  }, [isHero]);

  if (isHero) {
    return (
      <div ref={wrapRef} className="lakeside-hero-bg">
        <canvas
          ref={canvasRef}
          className="lakeside-hero-canvas"
          aria-hidden="true"
        />
        <div className="lakeside-hero-scrim" aria-hidden="true" />
      </div>
    );
  }

  return (
    <div ref={wrapRef} className="lakeside-frame">
      <canvas
        ref={canvasRef}
        className="lakeside-canvas"
        aria-label="Minh họa động góc đọc ven hồ"
      />
      <div className="lakeside-bar">
        <span>Góc đọc ven hồ · Không gian tĩnh tâm</span>
        <button
          type="button"
          className="lakeside-toggle"
          onClick={() => setPaused((prev) => !prev)}
        >
          {paused ? "Tiếp tục" : "Tạm dừng"}
        </button>
      </div>
    </div>
  );
}
