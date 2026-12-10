// One activity card: category artwork (no photos in the catalog) + the place's details.
// Warm neutral backdrops (Espresso and oat palette); the icon tells the categories apart.
const TONES = {
  oat: { from: "#EADCC6", to: "#D9C3A5" },
  latte: { from: "#E2CBAA", to: "#C9A882" },
  sand: { from: "#EFE3D1", to: "#DCC7A8" },
  cocoa: { from: "#D6B794", to: "#B88E66" },
};
const ART = {
  "Restaurants": { icon: "🍜", ...TONES.latte },
  "Cafes & Desserts": { icon: "🧁", ...TONES.oat },
  "Parks & Outdoors": { icon: "🌳", ...TONES.sand },
  "Spas & Wellness": { icon: "🧖", ...TONES.oat },
  "Bars & Nightlife": { icon: "🍸", ...TONES.cocoa },
  "Shopping": { icon: "🛍️", ...TONES.sand },
  "Attractions & Tours": { icon: "🗽", ...TONES.latte },
  "Sports & Fitness": { icon: "🏀", ...TONES.oat },
  "Museums & Galleries": { icon: "🖼️", ...TONES.sand },
  "Shows & Live Events": { icon: "🎭", ...TONES.cocoa },
  "Libraries & Bookstores": { icon: "📚", ...TONES.latte },
  "Games & Indoor Fun": { icon: "🎳", ...TONES.oat },
};
const DEFAULT_ART = { icon: "☕", ...TONES.latte };

const FIELD_ORDER = ["cuisine", "type", "price_range", "price_note", "free", "free_if_library", "open_until",
  "nearest_subway", "size", "official_label", "famous", "inspection_grade", "venue_note"];

export function CategoryArt({ category, small = false }) {
  const art = ART[category] || DEFAULT_ART;
  return (
    <div className={small ? "art art-small" : "art"}
         style={{ background: `linear-gradient(135deg, ${art.from}, ${art.to})` }} aria-hidden="true">
      <span className="art-icon">{art.icon}</span>
      <span className="art-ring art-ring-1" />
      <span className="art-ring art-ring-2" />
    </div>
  );
}

export default function ActivityCard({ card, children }) {
  if (!card) return null;
  const f = card.fields || {};
  const chips = FIELD_ORDER.map((k) => f[k]).filter(Boolean);
  const unique = [...new Set(chips)];
  return (
    <article className="activity">
      <CategoryArt category={card.category} />
      <div className="activity-body">
        <p className="activity-category">{card.category}</p>
        <h2 className="activity-name">{card.name}</h2>
        <p className="activity-meta">
          {f.neighborhood && <span>📍 {f.neighborhood}</span>}
          {f.rating && <span>{f.rating}</span>}
        </p>
        {unique.length > 0 && (
          <ul className="chips">
            {unique.map((c) => <li key={c} className={c === "Hours not listed" ? "chip chip-warn" : "chip"}>{c}</li>)}
          </ul>
        )}
        {f.summary && <p className="activity-summary">{f.summary}</p>}
        {Array.isArray(f.tags) && f.tags.length > 0 && (
          <ul className="chips chips-quiet">{f.tags.map((t) => <li key={t} className="chip">{t}</li>)}</ul>
        )}
        {children}
      </div>
    </article>
  );
}

export function MapsLink({ card }) {
  if (!card) return null;
  const href = card.maps_uri ||
    `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`${card.name} ${card.address || ""}`)}`;
  return (
    <a className="btn btn-ghost" href={href} target="_blank" rel="noreferrer">
      Open in Maps{card.address ? ` · ${card.address.split(",")[0]}` : ""}
    </a>
  );
}
