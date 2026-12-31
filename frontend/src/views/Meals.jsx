import React, { useEffect, useState } from 'react';
import { api } from '../api.js';

// Text with any web addresses in it made clickable. Only http(s) links count.
function Linked({ text }) {
  return text.split(/(https?:\/\/[^\s<>"]+)/i).map((part, i) => {
    if (i % 2 === 0) return part;
    const url = part.replace(/[.,;:!?)\]]+$/, '');
    return <React.Fragment key={i}><a href={url} target="_blank" rel="noopener noreferrer">{url.replace(/^https?:\/\/(www\.)?/i, '')}</a>{part.slice(url.length)}</React.Fragment>;
  });
}

// The meal's description. Its hosts can edit it right here.
function Description({ meal, onSaved }) {
  const [draft, setDraft] = useState(null); // null = not editing
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const save = async (e) => {
    e.preventDefault();
    setBusy(true); setErr('');
    try {
      const r = await api(`/api/meals/${meal.id}/description`, { method: 'PUT', body: { description: draft } });
      onSaved(r.description); setDraft(null);
    } catch (er) { setErr(er.message); } finally { setBusy(false); }
  };
  if (draft !== null) {
    return (
      <form onSubmit={save}>
        <label>Description or recipe link
          <textarea rows={4} maxLength={1000} autoFocus value={draft} placeholder="What's being served, or paste a link to the recipe" onChange={(e) => setDraft(e.target.value)} />
        </label>
        {err && <p className="err" role="alert">{err}</p>}
        <div className="btnrow">
          <button type="submit" className="small-btn" disabled={busy}>{busy ? 'Saving…' : 'Save'}</button>
          <button type="button" className="secondary small-btn" disabled={busy} onClick={() => { setDraft(null); setErr(''); }}>Cancel</button>
        </div>
      </form>
    );
  }
  return (
    <>
      {meal.description && <p className="meal-desc"><Linked text={meal.description} /></p>}
      {meal.can_edit && (
        <button type="button" className="linklike small" aria-label={`${meal.description ? 'Edit' : 'Add'} the description for ${meal.label}`} onClick={() => setDraft(meal.description || '')}>
          {meal.description ? 'Edit description' : "You're hosting: add a description or recipe link"}
        </button>
      )}
    </>
  );
}

const money = (c) => `$${(c / 100).toFixed(2)}`;

// Each meal lists the people in your booking as chips: tap to say who's
// eating it. Counts go straight to the cooks' headcount.
export default function Meals() {
  const [list, setList] = useState(null);
  const [my, setMy] = useState(null);
  const [ledger, setLedger] = useState(null);
  const [guest, setGuest] = useState('');
  const [err, setErr] = useState('');
  const [saving, setSaving] = useState(false);

  const load = async () => {
    const [l, m, lg] = await Promise.all([api('/api/meals'), api('/api/meals/my'), api('/api/meals/ledger/me')]);
    setList(l); setMy(m); setLedger(lg);
  };
  useEffect(() => { load().catch((e) => setErr(e.message)); }, []);

  if (!list || !my) return <div className="muted">Loading…</div>;
  const price = list.event?.meal_price_per_service_cents || 0;
  const people = [...my.party, ...my.guests.filter((g) => !my.party.includes(g))];
  const choice = (svc) => my.meals[svc] || { self: false, names: [] };

  const save = async (meals) => {
    setErr(''); setSaving(true);
    setMy({ ...my, meals }); // optimistic
    try {
      const r = await api('/api/meals/mine', { method: 'PUT', body: { meals } });
      setMy(r);
      const [l, lg] = await Promise.all([api('/api/meals'), api('/api/meals/ledger/me')]);
      setList(l); setLedger(lg);
    } catch (e) { setErr(e.message); await load(); } finally { setSaving(false); }
  };
  const toggle = (s, who) => {
    const svc = s.service;
    const c = choice(svc);
    const adding = who === null ? !c.self : !c.names.includes(who);
    if (s.adults_only && adding) {
      if (!window.confirm(who === null ? `${s.label} is 21+ only. Are you 21 or older?` : `${s.label} is 21+ only. Is ${who} 21 or older?`)) return;
    }
    const next = who === null
      ? { ...c, self: !c.self }
      : { ...c, names: c.names.includes(who) ? c.names.filter((n) => n !== who) : [...c.names, who] };
    save({ ...my.meals, [svc]: s.adults_only && adding ? { ...next, confirmed_21: true } : next });
  };
  const everyone = (svc, on) => save({ ...my.meals, [svc]: on ? { self: true, names: [...people] } : { self: false, names: [] } });
  const addGuest = (e) => {
    e.preventDefault();
    const g = guest.trim();
    if (!g || people.includes(g)) return;
    setMy({ ...my, guests: [...my.guests, g] });
    setGuest('');
  };

  return (
    <div className="meals">
      <div className="card status">
        <div className="status-big">Meals</div>
        <div className="muted">Tap who's eating each meal so the cooks know how much to make. {price > 0 ? `${money(price)} per person per meal.` : 'No charge set.'}</div>
      </div>
      {err && <p className="err" role="alert">{err}</p>}
      {list.services.map((s) => {
        const c = choice(s.service);
        const mineCount = (c.self ? 1 : 0) + c.names.length;
        const all = c.self && people.every((p) => c.names.includes(p));
        return (
          <div key={s.id} className="card meal">
            <div className="meal-head">
              <div>
                <div className="room-name">{s.label}{s.adults_only && !s.label.includes('21+') && <span className="badge">21+</span>}</div>
                <div className="muted small">{s.headcount} eating{mineCount ? ` · ${mineCount} from you` : ''}</div>
                {s.adults_only && <div className="muted small">Add each person who's 21 or older.</div>}
              </div>
              {people.length > 0 && !s.adults_only && (
                <button type="button" className="secondary small-btn" disabled={saving} onClick={() => everyone(s.service, !all)}>
                  {all ? 'None of us' : 'All of us'}
                </button>
              )}
            </div>
            <Description meal={s} onSaved={(description) => setList((l) => ({ ...l, services: l.services.map((x) => (x.id === s.id ? { ...x, description } : x)) }))} />
            {s.hosts?.length > 0 && <p className="muted small">Hosted by {s.hosts.map((h) => h.name).join(', ')}</p>}
            <div className="chips" role="group" aria-label={`Who's eating ${s.label}`}>
              <button type="button" className={'chip' + (c.self ? ' on' : '')} aria-pressed={c.self} disabled={saving}
                onClick={() => toggle(s, null)}>{my.you || 'You'}</button>
              {people.map((p) => (
                <button key={p} type="button" className={'chip' + (c.names.includes(p) ? ' on' : '')} aria-pressed={c.names.includes(p)}
                  disabled={saving} onClick={() => toggle(s, p)}>{p}</button>
              ))}
            </div>
          </div>
        );
      })}
      <form className="card" onSubmit={addGuest}>
        <label className="inline-field">Someone eating with you who isn't in your room booking? (a day guest)
          <input value={guest} onChange={(e) => setGuest(e.target.value)} placeholder="Their name" />
        </label>
        <button type="submit" disabled={!guest.trim()} style={{ marginTop: '.4rem' }}>Add to my meal list</button>
        {!my.booked && <p className="muted small">Once you book a room, the people in your booking show up here automatically.</p>}
      </form>
      {ledger && (ledger.lodging_cents > 0 || ledger.meals_cents > 0) && (
        <div className="card">
          <div className="muted">Lodging {money(ledger.lodging_cents)} · Meals {money(ledger.meals_cents)}</div>
          <div className="total">Your total <strong>{money(ledger.total_cents)}</strong></div>
        </div>
      )}
    </div>
  );
}
