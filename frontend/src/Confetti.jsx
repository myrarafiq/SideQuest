import { useEffect, useMemo, useState } from "react";

// Full-screen confetti drop for the match moment, in the Espresso and oat palette plus a warm gold.
// Two waves of paper pieces fall the whole height of the screen, swaying and fluttering, then the
// layer removes itself. Phones set to "reduce motion" get no confetti.
const COLORS = ["#2B211B", "#8B5E3C", "#D9C3A5", "#C2683F", "#E0B15C", "#FFFBF4", "#5A3D27"];
const SHAPES = ["rect", "rect", "strip", "circle"];

function pieces(count, delayFrom, delayTo, seed) {
  let s = seed;
  const rand = () => {            // small deterministic PRNG so a re-render doesn't reshuffle pieces
    s = (s * 9301 + 49297) % 233280;
    return s / 233280;
  };
  return Array.from({ length: count }, (_, i) => {
    const shape = SHAPES[Math.floor(rand() * SHAPES.length)];
    const size = 7 + rand() * 7;
    return {
      key: `${seed}-${i}`,
      shape,
      style: {
        "--x": `${rand() * 100}%`,
        "--w": `${shape === "strip" ? size * 0.45 : size}px`,
        "--h": `${shape === "strip" ? size * 2.2 : shape === "circle" ? size : size * 0.62}px`,
        "--c": COLORS[Math.floor(rand() * COLORS.length)],
        "--delay": `${delayFrom + rand() * (delayTo - delayFrom)}s`,
        "--dur": `${2.8 + rand() * 1.8}s`,
        "--drift": `${(rand() - 0.5) * 160}px`,
        "--rot": `${(rand() > 0.5 ? 1 : -1) * (360 + rand() * 540)}deg`,
        "--flip": `${0.45 + rand() * 0.7}s`,
      },
    };
  });
}

export default function Confetti({ duration = 6500 }) {
  const [on, setOn] = useState(true);
  const reduce = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const all = useMemo(() => [...pieces(90, 0, 0.7, 7), ...pieces(60, 1.1, 2.1, 19)], []);

  useEffect(() => {
    const t = setTimeout(() => setOn(false), duration);
    return () => clearTimeout(t);
  }, [duration]);

  if (!on || reduce) return null;
  return (
    <div className="confetti-layer" aria-hidden="true">
      {all.map((p) => (
        <span key={p.key} className="confetti-piece" style={p.style}>
          <i className={`confetti-paper confetti-${p.shape}`} />
        </span>
      ))}
    </div>
  );
}
