import { memo } from "react";
import logo from "../../../../branding/assets/svg/logo-reverse.svg?no-inline";
import symbol from "../../../../branding/assets/svg/symbol-white.svg?no-inline";

export function Brand() {
  return <img className="wordmark" src={logo} alt="LingGenAI" />;
}

/** The animated LingGenAI mark: a breathing core, a drifting halo and three
 *  orbiting nodes. Pure SVG + CSS (see .mark in index.css), no JS per frame. */
export const Mark = memo(function Mark({ size = 34 }: { size?: number }) {
  return (
    <svg
      className="mark"
      width={size}
      height={size}
      viewBox="-300 -300 600 600"
      fill="none"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id="mark-edge" x1="0" y1="0" x2="1" y2="1">
          <stop stopColor="#8f63de" />
          <stop offset=".45" stopColor="#edd9ff" />
          <stop offset="1" stopColor="#6633cf" />
        </linearGradient>
        <radialGradient id="mark-core" cx=".5" cy=".5" r=".5">
          <stop stopColor="#cbb2ff" />
          <stop offset="1" stopColor="#7c4dd0" stopOpacity=".35" />
        </radialGradient>
      </defs>
      {/* halo breathes behind the hexagon */}
      <circle className="mark-halo" cx="0" cy="0" r="196" stroke="url(#mark-edge)" strokeWidth="1.2" opacity=".25" />
      <circle className="mark-halo mark-halo-slow" cx="0" cy="0" r="228" stroke="url(#mark-edge)" strokeWidth="1" opacity=".16" />
      {/* hexagon shell, drawn once and lit by the sweeping gradient */}
      <path
        className="mark-shell"
        stroke="url(#mark-edge)"
        strokeWidth="14"
        strokeLinejoin="round"
        d="M-18 -94 Q0 -104 18 -94 L72 -63 Q90 -53 90 -32 V32 Q90 53 72 63 L18 94 Q0 104 -18 94 L-72 63 Q-90 53 -90 32 V-32 Q-90 -53 -72 -63Z"
      />
      {/* luminous core */}
      <circle className="mark-core" cx="0" cy="0" r="52" fill="url(#mark-core)" />
      {/* three nodes orbit the shell */}
      <g className="mark-orbit">
        <circle cx="0" cy="-150" r="12" fill="#edd9ff" />
        <circle cx="130" cy="75" r="9" fill="#b18bee" />
        <circle cx="-130" cy="75" r="7" fill="#8f63de" />
      </g>
    </svg>
  );
});

// Rotating contour lines echo the six sides of the LingGenAI symbol.
export function Emblem() {
  return (
    <div className="emblem" aria-hidden="true">
      <svg viewBox="-300 -300 600 600" fill="none">
        <defs>
          <linearGradient id="edge" x1="0" y1="0" x2="1" y2="1">
            <stop stopColor="#8f63de" />
            <stop offset=".42" stopColor="#edd9ff" />
            <stop offset="1" stopColor="#6633cf" />
          </linearGradient>
        </defs>
        {Array.from({ length: 55 }, (_, i) => (
          <path
            key={i}
            stroke="url(#edge)"
            strokeWidth="1.1"
            vectorEffect="non-scaling-stroke"
            opacity={0.84 - i * 0.013}
            transform={`rotate(${i * 1.65}) scale(${1 + i * 0.034})`}
            d="M-18 -94 Q0 -104 18 -94 L72 -63 Q90 -53 90 -32 V32 Q90 53 72 63 L18 94 Q0 104 -18 94 L-72 63 Q-90 53 -90 32 V-32 Q-90 -53 -72 -63Z"
          />
        ))}
      </svg>
      <img src={symbol} alt="" />
    </div>
  );
}
