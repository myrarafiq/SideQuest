import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ActivityCard, { CategoryArt, MapsLink } from "./ActivityCard.jsx";
import Confetti from "./Confetti.jsx";
import { api, clearToken, getToken, setToken } from "./api.js";

const POLL_MS = 2000;
const DATA_USE_CONSENT_VERSION = "2026-12-09-v1";

function joinCodeFromUrl() {
  const m = window.location.pathname.match(/^\/join\/([A-Za-z0-9-]+)/);
  return m ? m[1].toUpperCase() : "";
}

function prettyDate(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

function Logo() {
  return <div className="logo">side<span>quest</span></div>;
}

function ErrorText({ children }) {
  return children ? <p className="error" role="alert">{children}</p> : null;
}

function DataUseDisclosure({ accepted, onChange, showHeading = true }) {
  return (
    <div className="data-use-notice">
      {showHeading && <p><strong>How SideQuest uses your data</strong></p>}
      <p>We store your room activity, availability, access needs, selected interests and budget, the places
        shown to you, and your Yes/No votes in the app database under your username. Your interests and
        budget filter the group’s suggestions. Your votes update your individual recommendation profile
        and are used to improve future recommendations. Other room members see shared room status, not
        your individual votes.</p>
      <label className="consent-check">
        <input type="checkbox" checked={accepted} onChange={(e) => onChange(e.target.checked)} />
        <span>I have read this and agree to this data use.</span>
      </label>
    </div>
  );
}

// -- app shell ---------------------------------------------------------------------------------------
export default function App() {
  const [token, setTok] = useState(getToken());
  const [me, setMe] = useState(null);
  const [error, setError] = useState("");
  const [options, setOptions] = useState(null);
  const [optionsError, setOptionsError] = useState(false);
  const pendingCode = useMemo(joinCodeFromUrl, []);

  useEffect(() => {
    let stopped = false;
    let retryTimer;
    const loadOptions = async () => {
      try {
        const result = await api("GET", "/api/options");
        if (!stopped) {
          setOptions(result);
          setOptionsError(false);
        }
      } catch {
        if (!stopped) {
          setOptionsError(true);
          retryTimer = setTimeout(loadOptions, POLL_MS);
        }
      }
    };
    loadOptions();
    return () => {
      stopped = true;
      clearTimeout(retryTimer);
    };
  }, []);

  const loadMe = useCallback(async () => {
    if (!getToken()) return;
    try {
      setMe(await api("GET", "/api/session/me"));
      setError("");
    } catch (e) {
      if (e.status === 401) {
        clearToken();
        setTok(null);
        setMe(null);
      } else {
        setError(e.message);
      }
    }
  }, []);

  useEffect(() => { loadMe(); }, [token, loadMe]);

  const signOut = () => {
    clearToken();
    setTok(null);
    setMe(null);
  };

  const exitRoom = () => {
    if (window.location.pathname !== "/") window.history.replaceState(null, "", "/");
    loadMe();
  };

  let screen;
  if (!token) {
    screen = <Welcome onClaimed={(t) => { setToken(t); setTok(t); }} />;
  } else if (!me) {
    screen = error ? <div className="panel"><ErrorText>{error}</ErrorText>
      <button className="btn" onClick={loadMe}>Try again</button></div> : <Loading />;
  } else if (me.data_use_consent_version !== DATA_USE_CONSENT_VERSION) {
    screen = <DataUseConsent onAccepted={loadMe} onSignOut={signOut} />;
  } else if (!me.has_pin) {
    screen = <SetPin me={me} onDone={loadMe} />;
  } else if (me.active_room) {
    screen = <Room code={me.active_room} options={options} optionsError={optionsError}
      onExit={exitRoom} onSessionLost={signOut} />;
  } else {
    screen = <Home me={me} initialCode={pendingCode} onEntered={loadMe} onSignOut={signOut} />;
  }

  return (
    <div className="shell">
      <header className="topbar">
        <Logo />
        {me && <AccountMenu me={me} onSignOut={signOut} />}
      </header>
      <main>{screen}</main>
    </div>
  );
}

function AccountMenu({ me, onSignOut }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const close = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [open]);
  return (
    <div className="account" ref={ref}>
      <button type="button" className="whoami" aria-haspopup="menu" aria-expanded={open}
              onClick={() => setOpen((o) => !o)}>@{me.display_name} <span aria-hidden="true">▾</span></button>
      {open && (
        <div className="account-menu" role="menu">
          <p className="muted small">Signed in as @{me.display_name}. Your username and PIN sign you back in on
            any device.</p>
          <button type="button" role="menuitem" className="btn btn-secondary btn-block btn-small"
                  onClick={() => { setOpen(false); onSignOut(); }}>Sign out</button>
        </div>
      )}
    </div>
  );
}

function Loading({ label = "Loading…" }) {
  return <div className="loading"><span className="spinner" aria-hidden="true" />{label}</div>;
}

// -- username ----------------------------------------------------------------------------------------
const pinOk = (pin) => /^[0-9]{4}$/.test(pin);

function PinInput({ id, value, onChange, autoComplete }) {
  return (
    <input id={id} className="input input-big input-pin" value={value} type="password" inputMode="numeric"
           pattern="[0-9]*" autoComplete={autoComplete} placeholder="••••"
           onChange={(e) => onChange(e.target.value.replace(/[^0-9]/g, "").slice(0, 4))} />
  );
}

function Welcome({ onClaimed }) {
  const [name, setName] = useState("");
  const [pin, setPin] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [accepted, setAccepted] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const res = await api("POST", "/api/session/claim", { username: name, pin, data_use_consent: accepted });
      onClaimed(res.token);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="hero">
      <p className="kicker">Group plans, decided together</p>
      <h1>Swipe until your whole crew says <em>yes</em>.</h1>
      <p className="lede">Make a room, share the code, and vote on NYC spots together.</p>
      <form className="panel" onSubmit={submit}>
        <label htmlFor="username" className="label">Username</label>
        <input id="username" className="input input-big" value={name} autoFocus autoComplete="username"
               maxLength={20} placeholder="e.g. sam_k" onChange={(e) => setName(e.target.value)} />
        <label htmlFor="pin" className="label">4-digit PIN</label>
        <PinInput id="pin" value={pin} onChange={setPin} autoComplete="current-password" />
        <p className="hint">New here? Pick a username (3–20 letters, numbers, _ or -) and a PIN. The name is yours
          for good, and SideQuest learns what you like under it. Been here before? Enter the same name and PIN to
          sign back in on any device.</p>
        <DataUseDisclosure accepted={accepted} onChange={setAccepted} />
        <ErrorText>{error}</ErrorText>
        <button className="btn btn-primary btn-block"
                disabled={busy || name.trim().length < 3 || !pinOk(pin) || !accepted}>
          {busy ? "Checking…" : "Let's go"}
        </button>
      </form>
    </section>
  );
}

function DataUseConsent({ onAccepted, onSignOut }) {
  const [accepted, setAccepted] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api("PUT", "/api/session/consent", { data_use_consent: true });
      await onAccepted();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack">
      <div>
        <p className="kicker">Before continuing</p>
        <h1 className="h1-small">How your SideQuest data is used</h1>
      </div>
      <form className="panel" onSubmit={submit}>
        <DataUseDisclosure accepted={accepted} onChange={setAccepted} showHeading={false} />
        <ErrorText>{error}</ErrorText>
        <button className="btn btn-primary btn-block" disabled={busy || !accepted}>
          {busy ? "Saving…" : "Agree and continue"}
        </button>
        <button type="button" className="link" onClick={onSignOut}>Sign out</button>
      </form>
    </section>
  );
}

function SetPin({ me, onDone }) {
  const [pin, setPin] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const mismatch = pinOk(pin) && pinOk(again) && pin !== again;

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api("PUT", "/api/session/pin", { pin });
      await onDone();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack">
      <div>
        <p className="kicker">One more step</p>
        <h1 className="h1-small">Set a PIN for @{me.display_name}</h1>
      </div>
      <form className="panel" onSubmit={submit}>
        <p className="muted">Usernames are now yours for good. Your PIN lets you sign back in as
          @{me.display_name} on any phone or browser, and keeps anyone else out.</p>
        <label htmlFor="new-pin" className="label">4-digit PIN</label>
        <PinInput id="new-pin" value={pin} onChange={setPin} autoComplete="new-password" />
        <label htmlFor="new-pin-again" className="label">Type it again</label>
        <PinInput id="new-pin-again" value={again} onChange={setAgain} autoComplete="new-password" />
        {mismatch && <p className="hint">The PINs don't match.</p>}
        <ErrorText>{error}</ErrorText>
        <button className="btn btn-primary btn-block" disabled={busy || !pinOk(pin) || pin !== again}>
          {busy ? "Saving…" : "Save PIN"}
        </button>
      </form>
    </section>
  );
}

// -- create / join -----------------------------------------------------------------------------------
function Home({ me, initialCode, onEntered, onSignOut }) {
  const [code, setCode] = useState(initialCode);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  async function create() {
    setBusy("create");
    setError("");
    try {
      await api("POST", "/api/rooms");
      onEntered();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  }

  async function join(e) {
    e.preventDefault();
    setBusy("join");
    setError("");
    try {
      await api("POST", "/api/rooms/join", { code });
      onEntered();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy("");
    }
  }

  return (
    <section className="stack">
      <div>
        <p className="kicker">Hey @{me.display_name}</p>
        <h1 className="h1-small">Where are we going?</h1>
      </div>
      <div className="panel how-it-works">
        <h3 className="panel-title">How it works</h3>
        <ol>
          <li><strong>Make a room</strong> and send the invite link to your group (or join with a code).</li>
          <li><strong>Everyone answers:</strong> when you're free, what you're into, and your budget.</li>
          <li><strong>Swipe yes or no</strong> on 8 places. A place that gets enough yeses is your match.
            No match? You get a fresh deck that learns from your swipes.</li>
        </ol>
      </div>
      <form className="panel" onSubmit={join}>
        <label htmlFor="code" className="label">Join with a code</label>
        <div className="row">
          <input id="code" className="input input-code" value={code} maxLength={8} autoComplete="off"
                 placeholder="K7P2QX" onChange={(e) => setCode(e.target.value.toUpperCase())} />
          <button className="btn btn-primary" disabled={busy !== "" || code.replace(/[^A-Z0-9]/g, "").length < 6}>
            {busy === "join" ? "Joining…" : "Join"}
          </button>
        </div>
      </form>
      <div className="divider"><span>or</span></div>
      <button className="btn btn-secondary btn-block" onClick={create} disabled={busy !== ""}>
        {busy === "create" ? "Creating…" : "Create a new room"}
      </button>
      <ErrorText>{error}</ErrorText>
      <button className="link" onClick={onSignOut}>Not @{me.display_name}? Use a different name</button>
    </section>
  );
}

// -- room ----------------------------------------------------------------------------------------------
function Room({ code, options, optionsError, onExit, onSessionLost }) {
  const [state, setState] = useState(null);
  const [error, setError] = useState("");
  const timer = useRef(null);

  const refresh = useCallback(async () => {
    try {
      const s = await api("GET", `/api/rooms/${code}`);
      setState(s);
      setError("");
      return s;
    } catch (e) {
      if (e.status === 401) onSessionLost();
      else if (e.status === 403 || e.status === 404) onExit();
      else setError(e.message);
      return null;
    }
  }, [code, onExit, onSessionLost]);

  const status = state?.status;
  useEffect(() => { window.scrollTo(0, 0); }, [status]);

  useEffect(() => {
    let alive = true;
    const loop = async () => {
      await refresh();
      if (alive) timer.current = setTimeout(loop, POLL_MS);
    };
    loop();
    return () => {
      alive = false;
      clearTimeout(timer.current);
    };
  }, [refresh]);

  async function leave() {
    try {
      await api("POST", `/api/rooms/${code}/leave`);
    } catch {
      /* leaving is best effort */
    }
    onExit();
  }

  if (!state) return error ? <div className="panel"><ErrorText>{error}</ErrorText></div> : <Loading label="Opening room…" />;

  const common = { state, code, refresh, leave, options, optionsError };
  return (
    <>
      {error && <p className="banner">Connection trouble: {error} Retrying…</p>}
      {state.status === "lobby" && <Lobby {...common} />}
      {state.status === "voting" && <Voting {...common} />}
      {state.status === "matched" && <Matched {...common} />}
      {state.status === "no_match" && <NoMatch {...common} />}
      {state.status === "closed" && (
        <div className="panel center">
          <h2>This room was closed</h2>
          <p className="muted">The host closed it before voting started.</p>
          <button className="btn btn-primary" onClick={leave}>Back home</button>
        </div>
      )}
    </>
  );
}

function RoomHeader({ state, code }) {
  const [copied, setCopied] = useState(false);
  const link = `${window.location.origin}/join/${code}`;
  async function copy() {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      window.prompt("Copy this link", link);
    }
  }
  return (
    <div className="room-header">
      <div>
        <p className="kicker">Room code</p>
        <p className="room-code">{code}</p>
      </div>
      {!state.started && (
        <button className="btn btn-ghost btn-small" onClick={copy}>{copied ? "Link copied ✓" : "Copy invite link"}</button>
      )}
    </div>
  );
}

// -- lobby ---------------------------------------------------------------------------------------------
function Lobby({ state, code, refresh, leave, options, optionsError }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [quorumBusy, setQuorumBusy] = useState(false);
  const isHost = state.is_creator;

  async function updateRequiredYes(value) {
    setQuorumBusy(true);
    setError("");
    try {
      await api("PUT", `/api/rooms/${code}/settings`, { required_yes: Number(value) });
      await refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setQuorumBusy(false);
    }
  }

  async function start() {
    setBusy(true);
    setError("");
    try {
      await api("POST", `/api/rooms/${code}/start`);
      await refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack">
      <RoomHeader state={state} code={code} />
      {state.started && (
        <p className="banner banner-info">Revising: change what you need, then get ready again. Places you've
          already seen won't come back.</p>
      )}
      <Members state={state} />
      <Settings state={state} code={code} refresh={refresh} options={options} optionsError={optionsError} />
      <MyIntake state={state} code={code} refresh={refresh} options={options} />
      <div className="panel">
        <p className="muted small">
          {state.cohort_size} {state.cohort_size === 1 ? "person" : "people"} ·{" "}
          {state.cohort_size > 1 ? <>a place wins when <strong>{state.required_yes} of {state.cohort_size}</strong> say yes.</> :
            "invite at least one more person to set the Yes count."}
        </p>
        {isHost && state.cohort_size > 1 && (
          <>
            <label className="label" htmlFor="required-yes">How many Yes votes should a place need?</label>
            <select id="required-yes" className="input" value={state.required_yes}
                    disabled={quorumBusy}
                    onChange={(e) => updateRequiredYes(e.target.value)}>
              {Array.from({ length: state.cohort_size }, (_, i) => i + 1).map((count) => (
                <option key={count} value={count}>{count} {count === 1 ? "person" : "people"}</option>
              ))}
            </select>
            <p className="hint">Preselected: {state.default_required_yes} of {state.cohort_size} (75%, rounded up). The host can choose any count, including everyone.</p>
          </>
        )}
        {isHost ? (
          <>
            {state.start_blockers?.length > 0 && (
              <ul className="blockers">{state.start_blockers.map((b) => <li key={b}>{b}</li>)}</ul>
            )}
            <ErrorText>{error}</ErrorText>
            <button className="btn btn-primary btn-block" onClick={start}
                    disabled={busy || state.start_blockers?.length > 0}>
              {busy ? "Dealing cards…" : state.started ? "Restart voting" : "Start voting"}
            </button>
          </>
        ) : (
          <p className="waiting">Waiting for the host to start…</p>
        )}
      </div>
      <button className="link" onClick={leave}>{isHost && !state.started ? "Close room" : "Leave room"}</button>
    </section>
  );
}

function Members({ state }) {
  return (
    <div className="panel">
      <h3 className="panel-title">Who's in</h3>
      <ul className="members">
        {state.members.map((m) => (
          <li key={m.display_name} className={m.ready ? "member ready" : "member"}>
            <span className="avatar">{m.display_name.slice(0, 1).toUpperCase()}</span>
            <span className="member-name">
              {m.display_name}{m.is_me && " (you)"}{m.is_creator && <span className="tag">host</span>}
            </span>
            <span className="member-status">{m.ready ? "Ready ✓" : "Not ready"}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Settings({ state, code, refresh, options, optionsError }) {
  const [error, setError] = useState("");
  const { settings } = state;
  if (!state.is_creator) {
    return (
      <div className="panel">
        <h3 className="panel-title">Where & when</h3>
        <p className="setting-readout">
          {settings.borough ? `📍 ${settings.borough}` : "Host hasn't picked a borough yet"}
          {settings.date && ` · 📅 ${prettyDate(settings.date)}`}
        </p>
      </div>
    );
  }
  async function save(patch) {
    setError("");
    try {
      await api("PUT", `/api/rooms/${code}/settings`, {
        borough: settings.borough, date: settings.date || settings.today, ...patch,
      });
      await refresh();
    } catch (e) {
      setError(e.message);
    }
  }
  return (
    <div className="panel">
      <h3 className="panel-title">Where & when <span className="tag">host</span></h3>
      <p className="label">Borough</p>
      <div className="chip-row" role="radiogroup" aria-label="Borough">
        {options?.boroughs?.length ? options.boroughs.map((b) => (
          <button key={b} type="button" role="radio" aria-checked={settings.borough === b}
                  className={settings.borough === b ? "pick on" : "pick"}
                  onClick={() => save({ borough: b })}>{b}</button>
        )) : (
          <p className={optionsError ? "error" : "hint"} role={optionsError ? "alert" : undefined}>
            {optionsError ? "Couldn't load borough options. Retrying…" : "Loading borough options…"}
          </p>
        )}
      </div>
      <label className="label" htmlFor="date">Date</label>
      <input id="date" type="date" className="input" value={settings.date || ""} min={settings.today}
             max={settings.max_date} disabled={!settings.borough}
             onChange={(e) => e.target.value && save({ date: e.target.value })} />
      {!settings.borough && <p className="hint">Pick a borough first.</p>}
      <ErrorText>{error}</ErrorText>
    </div>
  );
}

const PRICE_LABELS = ["Free", "Up to $20", "Up to $30", "Up to $90", "Any"];   // per person

function MyIntake({ state, code, refresh, options }) {
  const mine = state.my_intake || {};
  const [draft, setDraft] = useState(() => fromServer(mine));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  function fromServer(m) {
    return {
      windows: m.windows?.length ? m.windows : [{ start: "18:00", end: "22:00" }],
      needs_wheelchair: m.needs_wheelchair ?? null,
      form: m.form || { categories: null, max_price: null, toggles: null },
    };
  }

  async function submit(ready) {
    setBusy(true);
    setError("");
    try {
      await api("PUT", `/api/rooms/${code}/me/intake`, { ...draft, ready });
      await refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function edit() {
    setDraft(fromServer(mine));
    await submit(false);
  }

  const savedPreferences = mine.form?.categories?.length && mine.form.max_price !== null
    && Array.isArray(mine.form.toggles);
  if (mine.ready && savedPreferences) {
    return (
      <div className="panel panel-ready">
        <h3 className="panel-title">You're ready ✓</h3>
        <p className="setting-readout">
          🕒 {mine.windows.map((w) => `${w.start}–${w.end}`).join(", ")} ·{" "}
          {mine.needs_wheelchair ? "♿ wheelchair access needed" : "no access needs"}
          {` · ${mine.form.categories.join(", ")} · ${PRICE_LABELS[mine.form.max_price]}`}
        </p>
        <button className="btn btn-ghost btn-small" onClick={edit} disabled={busy}>Edit my answers</button>
      </div>
    );
  }

  const setWindow = (i, key, value) =>
    setDraft((d) => ({ ...d, windows: d.windows.map((w, j) => (j === i ? { ...w, [key]: value } : w)) }));
  const setForm = (key, value) => setDraft((d) => ({ ...d, form: { ...d.form, [key]: value } }));
  const toggleIn = (key, value) => {
    const cur = draft.form[key] || [];
    const next = cur.includes(value) ? cur.filter((x) => x !== value) : [...cur, value];
    setForm(key, next.length ? next : key === "categories" ? null : []);
  };
  const preferencesComplete = Boolean(draft.form.categories?.length)
    && draft.form.max_price !== null && Array.isArray(draft.form.toggles);
  const intakeComplete = draft.needs_wheelchair !== null && preferencesComplete;

  return (
    <div className="panel">
      <h3 className="panel-title">Your answers</h3>
      <p className="label">When are you free{state.settings.date ? ` on ${prettyDate(state.settings.date)}` : ""}?</p>
      {draft.windows.map((w, i) => (
        <div className="row window-row" key={i}>
          <input type="time" className="input" aria-label={`Window ${i + 1} start`} value={w.start}
                 onChange={(e) => setWindow(i, "start", e.target.value)} />
          <span className="muted">to</span>
          <input type="time" className="input" aria-label={`Window ${i + 1} end`} value={w.end}
                 onChange={(e) => setWindow(i, "end", e.target.value)} />
          {draft.windows.length > 1 && (
            <button type="button" className="icon-btn" aria-label="Remove window"
                    onClick={() => setDraft((d) => ({ ...d, windows: d.windows.filter((_, j) => j !== i) }))}>✕</button>
          )}
        </div>
      ))}
      {draft.windows.length < 4 && (
        <button type="button" className="link" onClick={() => setDraft((d) => ({
          ...d, windows: [...d.windows, { start: "12:00", end: "14:00" }] }))}>+ Add another time</button>
      )}

      <p className="label">Do you need wheelchair access?</p>
      <div className="chip-row" role="radiogroup" aria-label="Wheelchair access">
        {[[true, "Yes"], [false, "No"]].map(([v, label]) => (
          <button key={label} type="button" role="radio" aria-checked={draft.needs_wheelchair === v}
                  className={draft.needs_wheelchair === v ? "pick on" : "pick"}
                  onClick={() => setDraft((d) => ({ ...d, needs_wheelchair: v }))}>{label}</button>
        ))}
      </div>
      {draft.needs_wheelchair && <p className="hint">We'll only show places with a confirmed accessible entrance.</p>}

      <p className="label">Choose activities that interest you</p>
      <div className="chip-row">
        {(options?.categories || []).map((c) => (
          <button key={c} type="button" className={draft.form.categories?.includes(c) ? "pick on" : "pick"}
                  aria-pressed={!!draft.form.categories?.includes(c)} onClick={() => toggleIn("categories", c)}>{c}</button>
        ))}
      </div>
      <p className="label">Your max price per person</p>
      <div className="chip-row" role="radiogroup" aria-label="Maximum price">
        {PRICE_LABELS.map((label, v) => (
          <button key={label} type="button" role="radio" className={draft.form.max_price === v ? "pick on" : "pick"}
                  aria-checked={draft.form.max_price === v}
                  onClick={() => setForm("max_price", v)}>{label}</button>
        ))}
      </div>
      <p className="label">Extra filters</p>
      <div className="chip-row">
        {(options?.toggles || []).map((t) => (
          <button key={t.id} type="button" className={draft.form.toggles?.includes(t.id) ? "pick on" : "pick"}
                  aria-pressed={!!draft.form.toggles?.includes(t.id)} onClick={() => toggleIn("toggles", t.id)}>{t.label}</button>
        ))}
        <button type="button" className={draft.form.toggles?.length === 0 ? "pick on" : "pick"}
                aria-pressed={draft.form.toggles?.length === 0}
                onClick={() => setForm("toggles", [])}>No extra filters</button>
      </div>
      <p className="hint">Your chosen categories, budget, and extra filters shape the places shown to the group.
        Activities are combined across the group. Prices go up to one step above the lowest budget in
        the group.</p>

      <ErrorText>{error}</ErrorText>
      <button className="btn btn-primary btn-block" onClick={() => submit(true)}
              disabled={busy || !intakeComplete}>
        {busy ? "Saving…" : "I'm ready"}
      </button>
    </div>
  );
}

// -- voting --------------------------------------------------------------------------------------------
function Voting({ state, code, refresh, leave }) {
  const round = state.round || {};
  const cardKey = `${round.id}:${round.position}`;
  const [myVote, setMyVote] = useState(null);
  const [error, setError] = useState("");
  const [drag, setDrag] = useState(0);
  const dragStart = useRef(null);
  const sent = useRef("");

  useEffect(() => { setMyVote(round.my_vote ?? null); setError(""); setDrag(0); }, [cardKey, round.my_vote]);

  const canVote = state.me.in_cohort && round.status === "open" && myVote === null;

  const cast = useCallback(async (vote) => {
    if (!canVote || sent.current === cardKey) return;
    sent.current = cardKey;
    setMyVote(vote);
    try {
      await api("POST", `/api/rooms/${code}/vote`, { round_id: round.id, position: round.position, vote });
    } catch (e) {
      if (e.status !== 409) {
        setError(e.message);
      }
      setMyVote(null);
      sent.current = "";
    }
    await refresh();
  }, [canVote, cardKey, code, round.id, round.position, refresh]);

  useEffect(() => {
    const onKey = (e) => {
      if (e.target.closest?.("input, textarea")) return;
      if (e.key === "ArrowRight" || e.key.toLowerCase() === "y") cast(true);
      if (e.key === "ArrowLeft" || e.key.toLowerCase() === "n") cast(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cast]);

  if (round.status === "complete") {
    return <DeckDone state={state} code={code} refresh={refresh} leave={leave} />;
  }

  if (round.status !== "open") {
    return (
      <section className="stack center">
        <div className="dealing"><span /><span /><span /></div>
        <h2>Dealing round {round.round_no || 1}…</h2>
        <p className="muted">Picking 8 spots for your group.</p>
        {state.model_error ? (
          <>
            <p className="banner">Couldn't load the cards. You can retry or leave the room.</p>
            {state.is_creator && <p className="hint">Host detail: {state.model_error}</p>}
            <button className="btn btn-secondary" onClick={refresh}>Try again</button>
          </>
        ) : null}
        <button className="link center" onClick={leave}>Leave room</button>
      </section>
    );
  }

  const onDown = (e) => {
    if (!canVote || e.button > 0) return;
    dragStart.current = e.clientX;
    e.currentTarget.setPointerCapture?.(e.pointerId);   // keep the swipe until release, even off the card
  };
  const onMove = (e) => { if (dragStart.current !== null) setDrag(e.clientX - dragStart.current); };
  const onUp = () => {
    if (dragStart.current === null) return;
    dragStart.current = null;
    if (drag > 110) cast(true);
    else if (drag < -110) cast(false);
    setDrag(0);
  };

  return (
    <section className="voting">
      <div className="vote-top">
        <span>Round {round.round_in_block} of {state.max_rounds}</span>
        <span>Card {round.position + 1} of {round.deck_length}</span>
      </div>
      {round.notice && <p className="deck-notice">{round.notice}</p>}
      <div className="card-stage">
        <div className={`swipe ${drag > 60 ? "lean-yes" : drag < -60 ? "lean-no" : ""} ${myVote === true ? "voted-yes" : myVote === false ? "voted-no" : ""}`}
             style={{ transform: `translateX(${drag}px) rotate(${drag / 22}deg)` }}
             onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp}
             onPointerCancel={() => { dragStart.current = null; setDrag(0); }} key={cardKey}>
          <span className="stamp stamp-yes">YES</span>
          <span className="stamp stamp-no">NOPE</span>
          <ActivityCard card={round.card} />
        </div>
      </div>
      <p className="vote-status">
        <strong>{round.voted_count} of {state.cohort_size}</strong> voted · {state.required_yes} yes needed
      </p>
      <ErrorText>{error}</ErrorText>
      {!state.me.in_cohort ? (
        <p className="banner banner-info">You joined after voting started, so you're watching this round.</p>
      ) : myVote !== null ? (
        <p className="waiting">Vote saved. Loading your next card…</p>
      ) : (
        <div className="vote-buttons">
          <button className="vote-btn no" onClick={() => cast(false)} aria-label="No">✕<span>Nope</span></button>
          <button className="vote-btn yes" onClick={() => cast(true)} aria-label="Yes">♥<span>Yes</span></button>
        </div>
      )}
      <p className="hint center">Swipe, tap, or use ← / → keys.</p>
      <button className="link center" onClick={leave}>Leave room</button>
    </section>
  );
}

// -- results -------------------------------------------------------------------------------------------
function Matched({ state, leave }) {
  const m = state.match;
  useEffect(() => {   // a little buzz on phones that support it (browsers only allow it after a tap)
    if (navigator.userActivation?.hasBeenActive) navigator.vibrate?.([40, 60, 90]);
  }, []);
  return (
    <section className="stack match">
      <Confetti />
      <p className="kicker center match-in" style={{ "--d": "0.05s" }}>It's a match</p>
      <h1 className="h1-small center match-title">You're going to {m?.card?.name}!</h1>
      <p className="approved center match-in" style={{ "--d": "0.45s" }}>
        <span className="approved-pill">{m?.yes_count} of {m?.cohort_size} approved</span>
      </p>
      {state.window && (
        <p className="muted center match-in" style={{ "--d": "0.55s" }}>{state.window.date} · from {state.window.start}</p>
      )}
      <div className="match-card">
        <ActivityCard card={m?.card}><MapsLink card={m?.card} /></ActivityCard>
      </div>
      {m?.also_approved?.length > 0 && (
        <div className="panel also-approved match-in" style={{ "--d": "0.9s" }}>
          <h3 className="panel-title">Also approved by your group</h3>
          <ul>
            {m.also_approved.map((o) => (
              <li key={o.card.id}>
                <div>
                  <p className="also-name">{o.card.name}</p>
                  <p className="muted small">
                    {o.card.category}{o.card.price ? ` · ${o.card.price}` : ""} · {o.yes_count} of {m.cohort_size} said yes
                  </p>
                </div>
                <MapsLink card={o.card} compact />
              </li>
            ))}
          </ul>
        </div>
      )}
      <button className="btn btn-primary btn-block match-in" style={{ "--d": "1s" }} onClick={leave}>
        Done — plan another
      </button>
    </section>
  );
}

// Shown after you've voted on all 8 cards, while others are still going.
function DeckDone({ state, code, refresh, leave }) {
  const round = state.round || {};
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const waiting = round.waiting_count ?? 0;
  async function finish() {
    setBusy(true);
    setError("");
    try {
      await api("POST", `/api/rooms/${code}/finish-deck`, { round_id: round.id });
      await refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="stack center">
      <p className="kicker">Round {round.round_in_block} of {state.max_rounds}</p>
      <h2>You’ve voted on every card</h2>
      <p className="muted">
        {waiting > 0
          ? <>Waiting for <strong>{waiting} {waiting === 1 ? "person" : "people"}</strong> to finish this deck.</>
          : "Working out the result…"}
      </p>
      <p className="vote-status">{round.deck_length} of {round.deck_length} cards complete</p>
      {round.left_count > 0 && (
        <p className="hint">{round.left_count} {round.left_count === 1 ? "person has" : "people have"} left. Their votes so far still count.</p>
      )}
      {round.can_finish && (
        <div className="stack finish-deck">
          <button className="btn btn-secondary btn-block" onClick={finish} disabled={busy}>
            {busy ? "Finishing…" : "Finish with the votes so far"}
          </button>
          <p className="hint">Someone gone quiet? Cards they haven't voted on count as no vote from them (never a No).</p>
          <ErrorText>{error}</ErrorText>
        </div>
      )}
      <button className="link center" onClick={leave}>Leave room</button>
    </section>
  );
}

function NoMatch({ state, code, refresh, leave }) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  async function go(action) {
    setBusy(action);
    setError("");
    try {
      await api("POST", `/api/rooms/${code}/continue`, { action });
      await refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  }
  return (
    <section className="stack center">
      <CategoryArt category={null} small />
      <h2>No match yet</h2>
      <p className="muted">{state.no_match?.message}</p>
      {state.is_creator ? (
        <div className="stack">
          {state.no_match?.can_keep_going && (
            <button className="btn btn-primary btn-block" onClick={() => go("keep_going")} disabled={!!busy}>
              {busy === "keep_going" ? "Dealing…" : `Keep going (${state.max_rounds} more rounds)`}
            </button>
          )}
          <button className="btn btn-secondary btn-block" onClick={() => go("revise")} disabled={!!busy}>
            {state.no_match?.reason === "not_enough_people" ? "Back to the lobby to change the Yes count"
                                                           : "Change answers & try again"}
          </button>
          <ErrorText>{error}</ErrorText>
        </div>
      ) : (
        <p className="waiting">Waiting for the host to keep going, or to reopen the lobby so everyone can
          change their answers…</p>
      )}
      <button className="link" onClick={leave}>Leave room</button>
    </section>
  );
}
