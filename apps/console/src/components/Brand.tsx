import logo from "../../../../branding/assets/svg/logo-reverse.svg?no-inline";
import symbol from "../../../../branding/assets/svg/symbol-white.svg?no-inline";

export function Brand() {
  return <img className="wordmark" src={logo} alt="LingGenAI" />;
}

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
