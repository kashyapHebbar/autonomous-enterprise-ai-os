import { memo, useEffect, useRef } from 'react';

// Original, stylized land silhouettes in longitude / latitude. This is
// illustration only, independent of the location or origin of workspace data.
const land = [
  'M-17 15L-12 27 -5 36 12 37 21 32 33 31 44 12 51 12 41 -3 39 -16 32 -25 25 -34 17 -34 12 -18 9 -6 10 4 1 6 -9 4Z',
  'M-10 36L-9 44 0 44 -5 49 5 51 8 55 18 54 23 59 11 55 5 58 15 67 26 71 38 68 35 62 46 66 54 69 66 69 73 73 83 72 97 77 112 74 115 71 135 72 147 69 161 70 174 65 165 60 150 59 160 50 141 54 140 43 130 42 127 35 120 39 122 29 112 22 105 21 110 11 105 8 99 15 104 1 96 9 92 22 88 21 81 15 77 7 70 19 67 24 56 25 52 28 49 30 55 23 60 22 55 17 44 12 35 29 34 36 26 36 26 42 34 45 26 46 19 40 14 44 17 37 9 44 7 43 1 42 -1 37Z',
  'M-6 50L-3 54 -6 58 -2 59 1 52Z M-11 51L-10 55 -6 56 -6 52Z M-25 64L-18 67 -13 65 -19 63Z',
  'M-73 77L-58 82 -25 83 -14 77 -24 68 -44 59 -52 66 -53 72Z M-81 10L-73 12 -56 5 -50 0 -36 -6 -42 -22 -52 -28 -65 -55 -72 -52 -75 -21Z',
  'M-125 75L-90 80 -77 74 -60 56 -55 50 -68 45 -78 34 -81 24 -84 30 -97 28 -88 15 -105 19 -118 31Z M48 -13L50 -17 45 -25 43 -21Z',
].map((path) => new Path2D(path));

function paint(canvas: HTMLCanvasElement) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const c = ctx,
    rad = Math.PI / 180,
    r = 171;
  c.scale(2, 2);
  c.translate(344, 199);
  const sphere = new Path2D();
  sphere.arc(0, 0, r, 0, Math.PI * 2);
  const glow = c.createRadialGradient(0, 0, r - 4, 0, 0, r + 68);
  glow.addColorStop(0, '#20f6db66');
  glow.addColorStop(0.25, '#15888842');
  glow.addColorStop(1, '#135a8500');
  c.fillStyle = glow;
  c.fillRect(-275, -250, 550, 450);
  const ocean = c.createRadialGradient(18, 30, 14, 0, 0, r);
  ocean.addColorStop(0, '#061725');
  ocean.addColorStop(0.73, '#08283a');
  ocean.addColorStop(0.96, '#10455c');
  ocean.addColorStop(1, '#39adb4');
  c.fillStyle = ocean;
  c.fill(sphere);
  c.strokeStyle = '#82fff4';
  c.lineWidth = 1;
  c.stroke(sphere);
  let seed = 17;
  function random() {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  }
  // Orthographic projection, centered over the eastern Mediterranean.
  function project(lon: number, lat: number) {
    const a = (lon - 32) * rad,
      b = lat * rad,
      t = 30 * rad;
    const x = Math.cos(b) * Math.sin(a),
      y = Math.sin(b) * Math.cos(t) - Math.cos(b) * Math.cos(a) * Math.sin(t);
    const z = Math.sin(b) * Math.sin(t) + Math.cos(b) * Math.cos(a) * Math.cos(t);
    return { x: r * (0.96 * x - 0.28 * y), y: r * (-0.28 * x - 0.96 * y), z };
  }
  c.save();
  c.clip(sphere);
  for (let lat = -86; lat < 90; lat += 1.05) {
    const step = 1.05 / Math.cos(lat * rad);
    for (let lon = -180; lon < 180; lon += step) {
      const { x, y, z } = project(lon, lat);
      if (z <= 0) continue;
      // isPointInPath takes canvas coordinates, so test the unprojected map
      // using the canvas transform before drawing the visible dot.
      const onLand = land.some((path) => c.isPointInPath(path, (lon + 344) * 2, (199 + lat) * 2));
      const bright = random();
      c.globalAlpha = onLand ? 0.45 + bright * 0.48 : 0.08 + bright * 0.13;
      c.fillStyle = onLand ? (x > 60 ? '#61bfff' : '#5af7d4') : '#58d2ef';
      c.beginPath();
      c.arc(x, y, (onLand ? 1 : 0.59) * (0.58 + 0.42 * z), 0, Math.PI * 2);
      c.fill();
    }
  }
  c.globalAlpha = 1;
  for (let i = 0; i < 10; i++) {
    c.beginPath();
    c.strokeStyle = '#6fe1ff20';
    c.lineWidth = 0.65;
    c.ellipse(0, 0, r * Math.sin((i + 1) * 0.15), r, -0.29, 0, 2 * Math.PI);
    c.stroke();
  }
  c.restore();
  for (let i = 0; i < 290; i++) {
    const x = random() * 615 - 344,
      y = random() * 300 - 199;
    if (Math.hypot(x, y) < r) continue;
    c.fillStyle = 'rgba(137,229,255,' + (random() * 0.7 + 0.12) + ')';
    c.beginPath();
    c.arc(x, y, 0.3 + random() * 0.8, 0, Math.PI * 2);
    c.fill();
  }
}

const arcs = [
  'M206 168 Q245 26 319 99',
  'M319 99 Q406 -8 453 139',
  'M319 99 Q367 81 391 182',
  'M391 182 Q462 64 497 158',
  'M206 168 Q270 112 326 218',
  'M326 218 Q347 139 391 182',
  'M319 99 Q274 128 326 218',
  'M453 139 Q448 170 391 182',
];
const nodes = [
  [206, 168],
  [319, 99],
  [453, 139],
  [391, 182],
  [497, 158],
  [326, 218],
];
export default memo(function SignalGlobe() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    if (ref.current) {
      ref.current.width = 1200;
      paint(ref.current);
    }
  }, []);
  return (
    <div className="signal-globe" aria-hidden="true">
      <canvas ref={ref} width="1200" height="600" />
      <svg viewBox="0 0 600 300" fill="none">
        <defs>
          <radialGradient id="pin-glow">
            <stop stopColor="#dfffff" />
            <stop offset=".2" stopColor="#47fbe4" stopOpacity=".84" />
            <stop offset="1" stopColor="#00f8dd" stopOpacity="0" />
          </radialGradient>
        </defs>
        <g stroke="#61d9ea" strokeWidth=".8">
          <ellipse opacity=".34" cx="344" cy="188" rx="248" ry="62" transform="rotate(-21 344 188)" />
          <ellipse
            opacity=".36"
            cx="344"
            cy="188"
            rx="263"
            ry="80"
            transform="rotate(-21 344 188)"
            strokeDasharray="2 5"
          />
        </g>
        {arcs.map((d, i) => (
          <g key={d}>
            <path d={d} stroke="#a0fff2" strokeOpacity=".65" strokeWidth="1" />
            <path
              d={d}
              stroke="#edfffd"
              pathLength="100"
              strokeWidth="1.6"
              className="signal-path"
              style={{ animationDelay: -i * 0.7 + 's' }}
            />
          </g>
        ))}
        {nodes.map(([x, y], i) => (
          <g key={x} transform={`translate(${x} ${y})`}>
            <circle r="18" fill="url(#pin-glow)" />
            <circle r="9" stroke="#9affef" opacity=".7" />
            <circle r={i === 1 ? 4 : 3} fill="white" />
          </g>
        ))}
      </svg>
    </div>
  );
});
