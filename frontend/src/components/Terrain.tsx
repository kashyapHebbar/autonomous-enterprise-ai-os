import { memo } from 'react';

// A projected surface made from intersecting ridges. Decorative, never run data.
function point(x: number, z: number) {
  const ridge = (center: number, width: number) => Math.exp(-(((x - center) / width) ** 2));
  const height =
    132 * ridge(418 + 85 * z, 70 + 38 * z) + 74 * ridge(235 - 74 * z, 82) + 99 * ridge(663 - 50 * z, 88);
  return [
    x,
    156 + 124 * z - height * (1 - 0.5 * z) + 20 * Math.sin(x / 57 + z * 5) - 24 * Math.sin(z * 7 + x / 90),
  ]
    .map((n) => n.toFixed(1))
    .join(',');
}
const lines = Array.from({ length: 52 }, (_, i) =>
  Array.from({ length: 161 }, (_, j) => point(j * 4, i / 51)).join(' '),
);
const stars = Array.from({ length: 95 }, (_, i) => [(i * 271) % 640, (i * i * 17 + 11 * i) % 240]);
export default memo(function Terrain() {
  return (
    <svg aria-hidden="true" className="terrain" viewBox="0 0 640 240" preserveAspectRatio="none">
      <defs>
        <linearGradient id="ridge">
          <stop stopColor="#269ffc" />
          <stop offset=".4" stopColor="#44c9ff" />
          <stop offset=".72" stopColor="#59ffce" />
          <stop offset="1" stopColor="#13bcb6" />
        </linearGradient>
        <radialGradient id="glow">
          <stop stopColor="#45ffd3" stopOpacity=".9" />
          <stop offset="1" stopColor="#39edc7" stopOpacity="0" />
        </radialGradient>
      </defs>
      {stars.map(([x, y], i) => (
        <circle key={i} cx={x} cy={y} r={i % 6 ? 0.75 : 1.5} fill="#7afbe3" opacity={0.25 + (i % 4) * 0.15} />
      ))}
      <g stroke="url(#ridge)" fill="none" strokeWidth=".85">
        {lines.map((points, i) => (
          <polyline key={i} points={points} opacity={0.84 - i * 0.013} />
        ))}
      </g>
      {[
        [236, 0.14],
        [425, 0.08],
        [331, 0.37],
        [546, 0.5],
        [607, 0.16],
        [155, 0.51],
        [461, 0.66],
      ].map(([x, z]) => (
        <g key={x} transform={`translate(${point(x, z)})`}>
          <circle r="16" fill="url(#glow)" />
          <circle r="3" fill="#eaffff" />
        </g>
      ))}
    </svg>
  );
});
