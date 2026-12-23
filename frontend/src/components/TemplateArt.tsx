import { useId } from 'react';

// Three small isometric illustrations share a light source and perspective.
export default function TemplateArt({ index }: { index: number }) {
  const id = useId().replace(/:/g, '');
  const paint = (name: string) => 'url(#' + id + name + ')';
  const shield = 'M84 21 Q99 33 117 35 L117 62 Q116 89 84 108 Q52 89 51 62 L51 35 Q69 32 84 21Z';
  return (
    <svg className="template-art" aria-hidden="true" viewBox="0 0 164 138" fill="none">
      <defs>
        <linearGradient id={id + 'glass'} x1="0" x2="1" y1="0" y2="1">
          <stop stopColor="currentColor" stopOpacity=".75" />
          <stop offset=".46" stopColor="currentColor" stopOpacity=".22" />
          <stop offset="1" stopColor="currentColor" stopOpacity=".62" />
        </linearGradient>
        <linearGradient id={id + 'face'}>
          <stop stopColor="currentColor" stopOpacity=".35" />
          <stop offset=".34" stopColor="currentColor" stopOpacity=".14" />
          <stop offset="1" stopColor="currentColor" stopOpacity=".5" />
        </linearGradient>
        <pattern id={id + 'grid'} width="36" height="18" patternUnits="userSpaceOnUse">
          <path d="M0 9 18 0 36 9 18 18Z" stroke="currentColor" strokeWidth=".7" />
        </pattern>
        <radialGradient id={id + 'light'}>
          <stop stopColor="currentColor" stopOpacity=".32" />
          <stop offset="1" stopColor="currentColor" stopOpacity="0" />
        </radialGradient>
      </defs>
      <ellipse cx="87" cy="73" rx="82" ry="71" fill={paint('light')} />
      <rect x="0" y="46" width="164" height="93" fill={paint('grid')} opacity=".2" />
      <g stroke="currentColor" strokeLinejoin="round">
        <path d="M14 93 86 57 153 91 81 128Z" fill={paint('face')} opacity=".48" />
        <path d="M14 99 81 134 153 97" opacity=".38" />
        <g className="template-object">
          {index === 0 ? (
            <g transform="translate(3 -5) skewY(5)">
              <path d={shield} transform="translate(-9 2)" fill="var(--art-base)" />
              <path d={shield} transform="translate(-9 2)" fill={paint('face')} />
              <path d={shield} fill="var(--art-base)" />
              <path d={shield} fill={paint('glass')} strokeWidth="1.7" />
              <path d={shield} transform="translate(13 10) scale(.845)" strokeOpacity=".55" />
              <path d="m68 62 11 11 21-25" stroke="currentColor" strokeWidth="6" strokeLinecap="round" />
            </g>
          ) : index === 1 ? (
            <g>
              {[32, 56, 83].map((height, i) => {
                const x = 39 + i * 31,
                  y = 88 + i * 4;
                return (
                  <g key={height} transform={`translate(${x} ${y - height})`}>
                    <path d={`M0 0 14 -7 28 0V${height}l-14 7-14-7Z`} fill="var(--art-base)" />
                    <path d={`M0 0 14 7v${height}l-14-7Z`} fill={paint('glass')} />
                    <path d={`M14 7 28 0v${height}l-14 7Z`} fill={paint('face')} />
                    <path d="M0 0 14-7 28 0 14 7Z" fill="currentColor" fillOpacity=".75" />
                  </g>
                );
              })}
            </g>
          ) : (
            <g>
              {[78, 56, 34].map((y) => (
                <g key={y} transform={`translate(84 ${y})`}>
                  <path d="M-38 0V16 A38 15 0 0 0 38 16V0Z" fill="var(--art-base)" />
                  <path d="M-38 0V16 A38 15 0 0 0 38 16V0" fill={paint('face')} />
                  <ellipse rx="38" ry="15" fill="var(--art-base)" />
                  <ellipse rx="38" ry="15" fill={paint('glass')} />
                  <circle cx="-23" cy="20" r="1.7" fill="currentColor" />
                </g>
              ))}
              <circle cx="115" cy="89" r="17" fill="var(--art-base)" strokeWidth="1.5" />
              <path d="m107 89 6 6 10-12" strokeWidth="3" strokeLinecap="round" />
            </g>
          )}
        </g>
      </g>
      <g fill="currentColor">
        {[
          [24, 61],
          [138, 42],
          [32, 108],
          [128, 116],
          [58, 13],
        ].map(([x, y], i) => (
          <circle key={i} cx={x} cy={y} r={i % 2 ? 1.3 : 2} />
        ))}
      </g>
    </svg>
  );
}
