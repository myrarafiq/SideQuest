// One activity card: a Google photo of the place when one is available (fetched by our backend),
// over category artwork that shows while it loads or when there's no photo. Warm neutral backdrops
// (Espresso and oat palette); the icon tells the categories apart.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "./api.js";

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

export function CategoryArt({ category, small = false, children }) {
  const art = ART[category] || DEFAULT_ART;
  return (
    <div className={small ? "art art-small" : "art"}
         style={{ background: `linear-gradient(135deg, ${art.from}, ${art.to})` }}>
      <span className="art-icon" aria-hidden="true">{art.icon}</span>
      <span className="art-ring art-ring-1" aria-hidden="true" />
      <span className="art-ring art-ring-2" aria-hidden="true" />
      {children}
    </div>
  );
}

// One lookup per card per page load: the room polls every 2 s, so remember answers (and requests).
const photoCache = new Map();

function usePhoto(path) {
  const [photo, setPhoto] = useState(() => (path && photoCache.has(path) ? photoCache.get(path) : null));
  useEffect(() => {
    if (!path) { setPhoto(null); return undefined; }
    let live = true;
    if (!photoCache.has(path)) {
      photoCache.set(path, api("GET", path).then((r) => r.photo || null).catch(() => null));
    }
    Promise.resolve(photoCache.get(path)).then((p) => { if (live) setPhoto(p); });
    return () => { live = false; };
  }, [path]);
  return photo instanceof Promise ? null : photo;
}

function CardArt({ card }) {
  const photo = usePhoto(card.photo_path);
  return (
    <CategoryArt category={card.category}>
      {card.price && (
        <span className="price-badge" title={card.price.startsWith("~") ? "Typical price per person (estimated)"
                                                                        : "Price per person"}>
          {card.price}{card.price !== "Free" && <small> / person</small>}
        </span>
      )}
      {/* keyed by URL: each photo starts with fresh load state, so nothing has to reset it later */}
      {photo?.url && <Photo key={photo.url} photo={photo} alt={card.name} />}
    </CategoryArt>
  );
}

// Fades in once loaded. An image the browser already has (the match card, a reload) can finish loading
// before React attaches onLoad, so also check img.complete when it mounts.
function Photo({ photo, alt }) {
  const ref = useRef(null);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  useLayoutEffect(() => {
    const img = ref.current;
    if (img?.complete) {
      if (img.naturalWidth > 0) setLoaded(true);
      else setFailed(true);
    }
  }, []);
  if (failed) return null;
  return (
    <>
      <img ref={ref} className={loaded ? "art-photo shown" : "art-photo"} src={photo.url} alt={alt}
           draggable={false} referrerPolicy="no-referrer"
           onLoad={() => setLoaded(true)} onError={() => setFailed(true)} />
      {loaded && photo.author && (
        photo.author_uri
          ? <a className="photo-credit" href={photo.author_uri} target="_blank" rel="noreferrer"
               onPointerDown={(e) => e.stopPropagation()}>Photo: {photo.author}</a>
          : <span className="photo-credit">Photo: {photo.author}</span>
      )}
    </>
  );
}

const PRICE_FIELDS = new Set(["price_range", "price_note", "free", "free_if_library"]);

export default function ActivityCard({ card, children }) {
  if (!card) return null;
  const f = card.fields || {};
  // the price badge on the picture replaces the price chips
  const chips = FIELD_ORDER.filter((k) => !(card.price && PRICE_FIELDS.has(k))).map((k) => f[k]).filter(Boolean);
  const unique = [...new Set(chips)];
  return (
    <article className="activity">
      <CardArt card={card} />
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

export function MapsLink({ card, compact = false }) {
  if (!card) return null;
  const href = card.maps_uri ||
    `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`${card.name} ${card.address || ""}`)}`;
  if (compact) {
    return <a className="btn btn-ghost btn-small" href={href} target="_blank" rel="noreferrer">Maps</a>;
  }
  return (
    <a className="btn btn-ghost" href={href} target="_blank" rel="noreferrer">
      Open in Maps{card.address ? ` · ${card.address.split(",")[0]}` : ""}
    </a>
  );
}
