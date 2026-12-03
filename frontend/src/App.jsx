import { useEffect, useRef, useState } from "react";

const FIELD_LABELS = {
  cuisine: "Cuisine",
  type: "Type",
  price_range: "Price",
  price_note: "Price",
  rating: "Rating",
  neighborhood: "Where",
  open_until: "Hours",
  inspection_grade: "Health",
  free: "Price",
  free_if_library: "Price",
  size: "Size",
  nearest_subway: "Subway",
  official_label: "",
  famous: "",
  venue_note: "",
};

function nextFridayEvening() {
  const next = new Date();
  next.setDate(next.getDate() + ((5 - next.getDay() + 7) % 7 || 7));
  next.setHours(19, 30, 0, 0);
  const pad = (n) => String(n).padStart(2, "0");
  return `${next.getFullYear()}-${pad(next.getMonth() + 1)}-${pad(next.getDate())}T${pad(next.getHours())}:${pad(next.getMinutes())}`;
}

function blankMember(index) {
  return {
    name: `Person ${index + 1}`,
    max_price: 2,
    categories: [],
    toggles: [],
    needs_wheelchair: false,
  };
}

function withToggled(order, selected, value, checked) {
  const next = new Set(selected);
  if (checked) next.add(value);
  else next.delete(value);
  return order.filter((item) => next.has(item));
}

function deckNotes(data) {
  if (!data.deck.length) {
    return data.message || "Nothing fits. Try another time, more boroughs or a higher budget.";
  }
  const notes = Object.entries(data.unserved_members || {}).map(
    ([who, why]) => `No card for ${who}: ${why}.`,
  );
  if (data.deck.length < 10) {
    const place = data.deck.length === 1 ? "place" : "places";
    notes.unshift(
      `Only ${data.deck.length} ${place} fit everyone's limits at that time. ` +
        "A different time, another borough or a higher budget would give more options.",
    );
  }
  return notes.join(" ");
}

function fieldLabel(key) {
  return FIELD_LABELS[key] || "";
}

function Check({ name, value, label, checked, onChange }) {
  return (
    <label className="check">
      <input type="checkbox" name={name} value={value} checked={checked} onChange={onChange} />
      {" "}
      {label}
    </label>
  );
}

function MemberFields({ index, member, options, onChange }) {
  function patch(partial) {
    onChange(index, partial);
  }

  return (
    <fieldset className="member">
      <legend>{member.name.trim() || `Person ${index + 1}`}</legend>
      <div className="row">
        <label>
          Name <input name="name" maxLength={40} required value={member.name} onChange={(event) => patch({ name: event.target.value })} />
        </label>
        <label>
          Max spend per person
          <select name="max_price" value={member.max_price} onChange={(event) => patch({ max_price: Number(event.target.value) })}>
            {options.prices.map((price) => (
              <option key={price.value} value={price.value}>{price.label}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="sub">Activities</div>
      <div className="choices categories">
        {options.categories.map((category) => (
          <Check
            key={category}
            name="categories"
            value={category}
            label={category}
            checked={member.categories.includes(category)}
            onChange={(event) => patch({
              categories: withToggled(options.categories, member.categories, category, event.target.checked),
            })}
          />
        ))}
      </div>
      <div className="sub">Extras (optional)</div>
      <div className="choices toggles">
        {options.toggles.map((toggle) => (
          <Check
            key={toggle.id}
            name="toggles"
            value={toggle.id}
            label={toggle.label}
            checked={member.toggles.includes(toggle.id)}
            onChange={(event) => patch({
              toggles: withToggled(options.toggles.map((item) => item.id), member.toggles, toggle.id, event.target.checked),
            })}
          />
        ))}
      </div>
      <label className="check">
        <input
          type="checkbox"
          name="needs_wheelchair"
          checked={member.needs_wheelchair}
          onChange={(event) => patch({ needs_wheelchair: event.target.checked })}
        />
        {" "}
        Needs a wheelchair-accessible entrance
      </label>
    </fieldset>
  );
}

function PlaceCard({ card, index }) {
  const fields = Object.entries(card.fields).filter(([key]) => key !== "summary" && key !== "tags");
  const tags = card.fields.tags || [];
  return (
    <li className="card">
      <div className="card-top">
        <p className="category">{card.category}</p>
        <span className="rank">{String(index + 1).padStart(2, "0")}</span>
      </div>
      <h3>
        {card.maps_uri ? (
          <a href={card.maps_uri} target="_blank" rel="noreferrer">{card.name}</a>
        ) : card.name}
      </h3>
      <dl className="facts">
        {fields.map(([key, value]) => (
          <div key={key}>
            {fieldLabel(key) && <dt>{fieldLabel(key)}</dt>}
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {tags.length > 0 && (
        <p className="tags">{tags.map((tag) => <span key={tag}>{tag}</span>)}</p>
      )}
      {card.fields.summary && <p className="summary">{card.fields.summary}</p>}
      <p className="for">
        {card.for.length ? `Good for ${card.for.join(", ")}` : "A shared pick for the group"}
      </p>
    </li>
  );
}

export default function App() {
  const [options, setOptions] = useState(null);
  const [groupSize, setGroupSize] = useState(3);
  const [when, setWhen] = useState(nextFridayEvening);
  const [boroughs, setBoroughs] = useState([]);
  const [members, setMembers] = useState([]);
  const [message, setMessage] = useState("");
  const [showResults, setShowResults] = useState(false);
  const [result, setResult] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const resultsRef = useRef(null);
  const groupSizeRef = useRef(groupSize);

  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      try {
        const response = await fetch("/api/options", { signal: controller.signal });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Could not load the form.");
        const size = groupSizeRef.current;
        setOptions(data);
        setBoroughs(data.boroughs.includes("Manhattan") ? ["Manhattan"] : []);
        setMembers(Array.from({ length: size }, (_, index) => blankMember(index)));
      } catch (error) {
        if (error.name === "AbortError") return;
        setMessage(error.message);
      }
    })();
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (result) resultsRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [result]);

  function changeGroupSize(event) {
    const size = Number(event.target.value);
    groupSizeRef.current = size;
    setGroupSize(size);
    setMembers((current) => {
      if (current.length === 0 || current.length >= size) return current;
      const added = Array.from({ length: size - current.length }, (_, index) => blankMember(current.length + index));
      return [...current, ...added];
    });
  }

  function changeMember(index, partial) {
    setMembers((current) => current.map((member, i) => (i === index ? { ...member, ...partial } : member)));
  }

  async function onSubmit(event) {
    event.preventDefault();
    setSubmitting(true);
    setMessage("");
    const visible = members.slice(0, groupSize);
    try {
      const response = await fetch("/api/recommend", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          room: { boroughs, group_size: groupSize, when },
          members: visible.map((member) => ({
            name: member.name,
            max_price: member.max_price,
            categories: member.categories,
            toggles: member.toggles,
            needs_wheelchair: member.needs_wheelchair,
          })),
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Something went wrong.");
      setResult(data);
      setShowResults(data.deck.length > 0);
      setMessage(deckNotes(data));
    } catch (error) {
      setShowResults(false);
      setMessage(error.message);
    } finally {
      setSubmitting(false);
    }
  }

  const limits = result?.room_limits;
  const visibleMembers = members.slice(0, groupSize);

  return (
    <main>
      <header className="hero">
        <p className="kicker">New York, together</p>
        <h1>Side Quest</h1>
        <p className="lede">Set up the outing, add what each person wants, and get one deck of places that fits the whole group.</p>
      </header>

      <form id="plan-form" onSubmit={onSubmit}>
        <section>
          <h2>The outing</h2>
          <fieldset>
            <legend>Borough(s)</legend>
            <div id="boroughs" className="choices">
              {options?.boroughs.map((borough) => (
                <Check
                  key={borough}
                  name="boroughs"
                  value={borough}
                  label={borough}
                  checked={boroughs.includes(borough)}
                  onChange={(event) => setBoroughs(withToggled(options.boroughs, boroughs, borough, event.target.checked))}
                />
              ))}
            </div>
          </fieldset>
          <div className="row">
            <label>
              How many people
              <select name="group_size" id="group-size" value={groupSize} onChange={changeGroupSize}>
                {[2, 3, 4, 5].map((size) => (
                  <option key={size} value={size}>{size}</option>
                ))}
              </select>
            </label>
            <label>
              When <input type="datetime-local" name="when" id="when" required value={when} onChange={(event) => setWhen(event.target.value)} />
            </label>
          </div>
        </section>

        <section>
          <h2>Each person</h2>
          <p className="note">Budgets use Google's price levels ($ to $$$$) and count as a hard limit: the deck never goes above the lowest one.</p>
          <div id="members">
            {options && visibleMembers.map((member, index) => (
              <MemberFields key={index} index={index} member={member} options={options} onChange={changeMember} />
            ))}
          </div>
        </section>

        <button type="submit" disabled={submitting}>Show our deck</button>
      </form>

      <p id="message" className="message" hidden={!message}>{message}</p>

      <section id="results" hidden={!showResults} ref={resultsRef}>
        <h2>Your deck</h2>
        <p id="limits" className="note">
          {limits && (
            `${limits.boroughs.join(", ")} · ${limits.when} · up to ${limits.max_price}` +
            (limits.wheelchair_access ? " · wheelchair accessible" : "")
          )}
        </p>
        <ol id="deck" className="deck">
          {result?.deck.map((card, index) => <PlaceCard key={card.id} card={card} index={index} />)}
        </ol>
      </section>
    </main>
  );
}
