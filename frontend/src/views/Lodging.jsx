import React, { useEffect, useMemo, useState } from 'react';
import { api } from '../api.js';
import { useOverlay } from '../useOverlay.js';

// Phone-first booking: (1) nights + who's coming, (2) pick a room from lodges
// ordered so the ones with open rooms come first (Black Bear first while it
// has room; full lodges drop to the bottom, collapsed), (3) a confirm sheet
// that slides up the moment a room is chosen.

const NIGHTS = ['thu', 'fri', 'sat'];
const LABEL = { thu: 'Thu', fri: 'Fri', sat: 'Sat' };
const money = (c) => `$${(c / 100).toFixed(c % 100 ? 2 : 0)}`;
const BED = {
  queen: '1 queen', single: '1 queen', double_twin: '1 double + 1 twin', double: '2 beds',
  bunk: 'bunks', pullout: 'pull-out couch',
};
const FLOOR = { upstairs: 'upstairs', main: 'main floor', down: 'downstairs' };
const bed = (b) => BED[b] || b;
// A calendar file for the weekend, so it lands in people's phone calendars.
function icsHref(ev, room) {
  const stamp = (iso) => new Date(iso).toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '');
  const esc = (t) => String(t || '').replace(/[\\;,]/g, (c) => '\\' + c).replace(/\n/g, '\\n');
  const lines = [
    'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//TregoCon//Lodging//EN', 'BEGIN:VEVENT',
    `UID:tregocon-${ev.year || ''}@play.tregocon.games`, `DTSTAMP:${stamp(new Date().toISOString())}`,
    `DTSTART:${stamp(ev.event_start)}`, `DTEND:${stamp(ev.event_end)}`,
    `SUMMARY:${esc(ev.name || 'TregoCon')}`, `LOCATION:${esc(ev.resort_name || '')}`,
    `DESCRIPTION:${esc(`Your room: ${room}\nhttps://play.tregocon.games`)}`, 'END:VEVENT', 'END:VCALENDAR',
  ];
  return 'data:text/calendar;charset=utf-8,' + encodeURIComponent(lines.join('\r\n'));
}
const fmtDay = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' }) : '');
// Admin notes like "(floor to confirm)" are for organizers, not members.
const cleanNote = (n) => (n || '')
  .replace(/\s*\([^)]*to confirm\)/gi, '')
  .replace(/;?\s*where the queen is is unconfirmed\.?/gi, '.')
  .replace(/^(Private room, )?1 queen bed[,.]?\s*/i, '')   // already shown as "1 queen"
  .replace(/^1 double \+ 1 twin\.\s*/i, '')               // already shown in the bed line
  .trim()
  .replace(/^./, (c) => c.toUpperCase());

// Diet notes and arrival time, saved separately from the booking itself.
function TripNotes({ mine, onSaved }) {
  const [open, setOpen] = useState(false);
  const [diet, setDiet] = useState(mine.dietary_notes || '');
  const [arrival, setArrival] = useState(mine.arrival || '');
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState('');
  const has = mine.dietary_notes || mine.arrival;
  const save = async (e) => {
    e.preventDefault(); setSaving(true); setMsg('');
    try {
      const r = await api('/api/lodging/my-reservation/notes', { method: 'PUT', body: { dietary_notes: diet, arrival } });
      onSaved(r); setOpen(false);
    } catch (err) { setMsg(err.message); } finally { setSaving(false); }
  };
  if (!open) {
    return (
      <div className="tripnotes">
        {mine.arrival && <div className="small"><span className="muted">Arriving:</span> {mine.arrival}</div>}
        {mine.dietary_notes && <div className="small"><span className="muted">Diet notes:</span> {mine.dietary_notes}</div>}
        <button type="button" className="linklike small" onClick={() => { setDiet(mine.dietary_notes || ''); setArrival(mine.arrival || ''); setOpen(true); }}>
          {has ? 'Edit diet notes or arrival time' : 'Add diet notes or your arrival time'}
        </button>
      </div>
    );
  }
  return (
    <form className="tripnotes" onSubmit={save}>
      <label>Food allergies or diet needs for your group
        <textarea rows={2} maxLength={300} placeholder="e.g. Sam: no peanuts. I'm vegetarian." value={diet} onChange={(e) => setDiet(e.target.value)} />
      </label>
      <div className="muted small" style={{ marginTop: '-.2rem' }}>The cooks see this with your name.</div>
      <label>When will you get there?
        <input type="text" maxLength={60} placeholder="e.g. Thursday around 7pm" value={arrival} onChange={(e) => setArrival(e.target.value)} />
      </label>
      {msg && <div className="err small">{msg}</div>}
      <div className="btnrow">
        <button type="submit" disabled={saving}>{saving ? 'Saving…' : 'Save notes'}</button>
        <button type="button" className="secondary" onClick={() => setOpen(false)}>Cancel</button>
      </div>
    </form>
  );
}

function PartyEditor({ nights, setNights, partner, setPartner, kids, setKids, bunkAllowed = true }) {
  const setKid = (i, patch) => setKids((ks) => ks.map((k, j) => (j === i ? { ...k, ...patch } : k)));
  return (
    <>
      <div className="field-label">Nights</div>
      <div className="chips" role="group" aria-label="Nights">
        {NIGHTS.map((n) => {
          const on = nights.includes(n);
          return (
            <button key={n} type="button" className={'chip' + (on ? ' on' : '')} aria-pressed={on}
              onClick={() => setNights(on ? nights.filter((x) => x !== n) : NIGHTS.filter((x) => x === n || nights.includes(x)))}>
              {LABEL[n]}
            </button>
          );
        })}
      </div>
      <div className="field-label">Who's coming</div>
      <div className="chips">
        <span className="chip fixed">You</span>
        <button type="button" className={'chip' + (partner.on ? ' on' : '')} aria-pressed={partner.on}
          onClick={() => setPartner({ ...partner, on: !partner.on })}>+ partner</button>
        <button type="button" className="chip" onClick={() => setKids([...kids, { name: '', where: 'room' }])}>+ kid</button>
      </div>
      {partner.on && (
        <label className="inline-field">Partner's name
          <input value={partner.name} autoComplete="off" onChange={(e) => setPartner({ ...partner, name: e.target.value })} />
        </label>
      )}
      {kids.map((k, i) => (
        <div key={i} className="kid-row">
          <label className="inline-field">Kid {i + 1}'s name
            <input value={k.name} autoComplete="off" onChange={(e) => setKid(i, { name: e.target.value })} />
          </label>
          {bunkAllowed && (
            <div className="seg small" role="group" aria-label={`Where kid ${i + 1} sleeps`}>
              <button type="button" className={k.where === 'room' ? 'on' : ''} onClick={() => setKid(i, { where: 'room' })}>Our room</button>
              <button type="button" className={k.where === 'bunk' ? 'on' : ''} onClick={() => setKid(i, { where: 'bunk' })}>Bunk room</button>
            </div>
          )}
          <button type="button" className="icon-btn" aria-label={`Remove kid ${i + 1}`} onClick={() => setKids(kids.filter((_, j) => j !== i))}>✕</button>
        </div>
      ))}
    </>
  );
}

export default function Lodging() {
  const [data, setData] = useState(null);
  const [mine, setMine] = useState(null);
  const [ledger, setLedger] = useState(null);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const busyRef = React.useRef(false);
  busyRef.current = busy;

  // step 1
  const [nights, setNights] = useState([...NIGHTS]);
  const [partner, setPartner] = useState({ on: false, name: '' });
  const [kids, setKids] = useState([]);
  // step 2/3
  const [fitOnly, setFitOnly] = useState(true);
  const [chosen, setChosen] = useState(null);
  useOverlay(!!chosen, () => setChosen(null), () => !busyRef.current);
  const [maybe, setMaybe] = useState(false);
  const [bunkRoom, setBunkRoom] = useState('');
  const [openTaken, setOpenTaken] = useState({});
  const [openFull, setOpenFull] = useState({});
  const [showWho, setShowWho] = useState(false);
  // your room
  const [editing, setEditing] = useState(false);
  const [confirmRelease, setConfirmRelease] = useState(false);

  const load = async () => {
    const [av, my, lg] = await Promise.all([api('/api/lodging/availability'), api('/api/lodging/my-reservation'),
      api('/api/meals/ledger/me').catch(() => null)]);
    // A room held for you from the waitlist is open to you (and only you).
    for (const l of av.lodges || []) for (const r of l.rooms) if (r.held_for_you) r.spaces_left = r.capacity;
    setData(av); setMine(my.reservation); setLedger(lg);
  };

  const wl = async (path, okMsg) => {
    setErr(''); setMsg('');
    try { const r = await api(`/api/lodging/waitlist/${path}`, { method: 'POST' }); await load(); if (okMsg) setMsg(okMsg(r)); }
    catch (e) { setErr(e.message); window.scrollTo({ top: 0, behavior: 'smooth' }); }
  };
  const fmtWhen = (iso) => new Date(iso).toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
  useEffect(() => { load().catch((e) => setErr(e.message)); }, []);

  const rate = data?.event?.rate_per_night_cents ?? 5000;
  const adultsInBunks = !!data?.bunks_open_to_adults;
  const lodges = data?.lodges || [];
  const allRooms = useMemo(() => lodges.flatMap((lg) => lg.rooms.map((r) => ({ ...r, lodge: lg.name }))), [data]);
  const bunkRooms = allRooms.filter((r) => r.kind === 'bunk');

  const partnerName = partner.on ? partner.name.trim() : '';
  const named = (list) => list.filter((k) => k.name.trim());
  const kidsInRoom = named(kids).filter((k) => k.where === 'room');
  const kidsInBunk = named(kids).filter((k) => k.where === 'bunk');
  const partySize = 1 + (partner.on ? 1 : 0) + kids.length;
  const inRoomSize = 1 + (partner.on ? 1 : 0) + kids.filter((k) => k.where === 'room').length;
  const total = nights.length * rate * partySize;

  const fits = (r) => (r.kind === 'bunk'
    ? adultsInBunks && r.spaces_left >= partySize
    : r.spaces_left > 0 && r.capacity >= inRoomSize);
  const openPrivate = (lg) => lg.rooms.filter((r) => r.kind !== 'bunk' && r.spaces_left > 0);

  // Lodges with open private rooms first (in their natural order, so Black
  // Bear leads while it has room); full lodges drop to the bottom.
  const ordered = useMemo(() => {
    const open = lodges.filter((lg) => openPrivate(lg).length > 0 || (adultsInBunks && lg.rooms.some((r) => r.kind === 'bunk' && r.spaces_left > 0)));
    const full = lodges.filter((lg) => !open.includes(lg));
    return [...open.map((lg) => ({ lg, full: false })), ...full.map((lg) => ({ lg, full: true }))];
  }, [data]);

  const partyProblem = () => {
    if (nights.length === 0) return 'Pick at least one night.';
    if (partner.on && !partnerName) return "Add your partner's name.";
    if (kids.some((k) => !k.name.trim())) return 'Add a name for each kid.';
    return '';
  };

  const choose = (r) => {
    setErr(''); setMsg('');
    const p = partyProblem();
    if (p) { setErr(p); window.scrollTo({ top: 0, behavior: 'smooth' }); return; }
    setChosen(r);
    const firstBunk = bunkRooms.find((b) => b.spaces_left >= kidsInBunk.length);
    setBunkRoom(kidsInBunk.length && firstBunk ? String(firstBunk.id) : '');
  };

  const book = async () => {
    setErr(''); setBusy(true);
    const isBunk = chosen.kind === 'bunk';
    const companions = [...(partnerName ? [partnerName] : []), ...(isBunk ? named(kids) : kidsInRoom).map((k) => k.name.trim())];
    const bunkKids = isBunk ? [] : kidsInBunk.map((k) => k.name.trim());
    try {
      const r = await api('/api/lodging/reserve', {
        method: 'POST',
        body: { room_id: chosen.id, nights, commitment_status: maybe ? 'maybe' : 'committed', companions,
          bunk_companions: bunkKids, bunk_room_id: bunkKids.length ? Number(bunkRoom) : null },
      });
      setChosen(null); setMaybe(false);
      setMsg(`Booked ${chosen.label}${maybe ? ' as a maybe' : ''}! ${money(r.cost_cents)} total. A confirmation email is on its way.`);
      setPartner({ on: false, name: '' }); setKids([]); setNights([...NIGHTS]);
      await load();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (e) { setErr(e.message); await load().catch(() => {}); } finally { setBusy(false); }
  };

  // ----- your room: change / release -----
  const startEdit = () => {
    setErr(''); setMsg(''); setEditing(true); setConfirmRelease(false);
    setNights([...mine.nights]);
    const [first, ...rest] = mine.companions || [];
    // Can't tell partner from kid in stored names; treat the first in-room companion as "partner".
    setPartner(first ? { on: true, name: first } : { on: false, name: '' });
    setKids([...rest.map((name) => ({ name, where: 'room' })), ...(mine.bunk_companions || []).map((name) => ({ name, where: 'bunk' }))]);
    setBunkRoom(mine.bunk_room_id ? String(mine.bunk_room_id) : '');
  };
  const stopEdit = () => { setEditing(false); setPartner({ on: false, name: '' }); setKids([]); setNights([...NIGHTS]); };
  const myRoom = mine ? allRooms.find((r) => r.id === mine.room_id) : null;
  const ownBunkSpots = (b) => (mine && mine.bunk_room_id === b.id ? (mine.bunk_companions || []).length : 0);

  const saveChange = async () => {
    setErr('');
    const p = partyProblem();
    if (p) return setErr(p);
    const isBunk = myRoom?.kind === 'bunk';
    const companions = [...(partnerName ? [partnerName] : []), ...(isBunk ? named(kids) : kidsInRoom).map((k) => k.name.trim())];
    const bunkKids = isBunk ? [] : kidsInBunk.map((k) => k.name.trim());
    if (bunkKids.length && !bunkRoom) return setErr('Pick a bunk room for the kids.');
    setBusy(true);
    try {
      const r = await api('/api/lodging/reserve', {
        method: 'PUT', body: { nights, companions, bunk_companions: bunkKids, bunk_room_id: bunkKids.length ? Number(bunkRoom) : null },
      });
      setMsg(`Booking updated: ${money(r.cost_cents)} total. A confirmation email is on its way.`);
      stopEdit(); await load();
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  const setCommit = async (c) => {
    setErr('');
    try {
      await api('/api/lodging/reserve', { method: 'PUT', body: { nights: mine.nights, companions: mine.companions || [],
        bunk_companions: mine.bunk_companions || [], bunk_room_id: mine.bunk_room_id || null, commitment_status: c } });
      setMsg(c === 'committed' ? "Great, you're confirmed." : 'Marked as a maybe.'); await load();
    } catch (e) { setErr(e.message); }
  };
  const release = async () => {
    setBusy(true);
    try {
      await api('/api/lodging/reserve', { method: 'DELETE' });
      setConfirmRelease(false); setMsg('Room released. Your meal sign-ups were cleared too.'); await load();
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };

  if (!data) return <div className="muted">Loading…</div>;
  const ev = data.event || {};

  const bunkPicker = (needed) => (
    <label className="inline-field">Bunk room for the kids
      <select value={bunkRoom} onChange={(e) => setBunkRoom(e.target.value)}>
        <option value="">Pick one…</option>
        {bunkRooms.filter((b) => b.spaces_left + ownBunkSpots(b) >= needed).map((b) => (
          <option key={b.id} value={b.id}>{b.label} ({b.lodge}), {b.spaces_left + ownBunkSpots(b)} open</option>
        ))}
      </select>
    </label>
  );

  const roomRow = (r) => {
    const ok = fits(r);
    const why = r.kind === 'bunk'
      ? (!adultsInBunks ? 'Adults once private rooms are full' : `${r.spaces_left} spots left`)
      : (r.capacity < inRoomSize ? `Sleeps ${r.capacity}; you're ${inRoomSize}` : '');
    const sub = [bed(r.bed_config), FLOOR[r.floor] || r.floor_label, r.kind === 'bunk' ? `${r.spaces_left} of ${r.capacity} spots` : `sleeps ${r.capacity}`].filter(Boolean).join(' · ');
    return (
      <div key={r.id} className={'room-row' + (ok ? '' : ' no-fit')}>
        <div className="room-info">
          <div className="room-name">{r.label}</div>
          <div className="room-sub">{sub}</div>
          {cleanNote(r.notes) && (
            <div className="room-note">{cleanNote(r.notes)}</div>
          )}
          {!ok && why && <div className="room-note">{why}</div>}
        </div>
        {!mine && (
          <button type="button" className="choose" disabled={!ok}
            aria-label={`Choose ${r.label}, ${sub}${ok ? '' : `, not available: ${why}`}`}
            onClick={() => choose(r)}>Choose</button>
        )}
      </div>
    );
  };

  return (
    <div className="lodging">
      <div className="card status">
        <div className="status-big">{data.private_rooms_left} of {data.private_rooms_total} private rooms left</div>
        <div className="muted">
          {fmtDay(ev.event_start)} – {fmtDay(ev.event_end)} · {money(rate)} per person per night
          {ev.closes_at ? ` · booking closes ${fmtDay(ev.closes_at)}` : ''}
        </div>
      </div>

      {msg && <p className="ok" role="status">{msg}</p>}
      {err && !chosen && <p className="err" role="alert">{err}</p>}

      {data.my_offer && (() => {
        const o = data.my_offer;
        const room = allRooms.find((r) => r.id === o.room_id);
        return (
          <div className="card offer" role="status">
            <h3>A room opened up for you</h3>
            <p><strong>{o.room_label}</strong> in {o.lodge} is held for you until <strong>{fmtWhen(o.expires_at)}</strong>. After that it goes to the next person on the waitlist.</p>
            <div className="btnrow">
              {mine
                ? <button onClick={() => wl('offer/accept', (r) => `Done: you're in ${r.room_label} now.`)}>Move my booking there</button>
                : room && <button onClick={() => choose(room)}>Book {o.room_label}</button>}
              <button className="secondary" onClick={() => window.confirm(`Pass on ${o.room_label}? It goes to the next person and you leave the ${o.lodge} waitlist.`) && wl('offer/decline', () => 'No problem. The room has gone to the next person.')}>No thanks</button>
            </div>
            {mine && <p className="muted small">Your nights and who's coming stay the same; your current room is let go.</p>}
          </div>
        );
      })()}

      {mine && (
        <div className="card your-room">
          <h3>Your room</h3>
          <div className="room-name">{mine.room_label}</div>
          {mine.commitment === 'maybe' && <div className="small" style={{ color: 'var(--brass)' }}>You're down as a maybe. <button type="button" className="linklike" style={{ padding: 0, minHeight: 0 }} onClick={() => setCommit('committed')}>I'm coming for sure</button></div>}
          <div className="muted">
            {mine.nights.map((n) => LABEL[n]).join(', ')} · lodging {money(mine.cost_cents)}
          </div>
          {mine.companions?.length > 0 && <div className="muted">With you: {mine.companions.join(', ')}</div>}
          {mine.bunk_companions?.length > 0 && <div className="muted">In {mine.bunk_room_label}: {mine.bunk_companions.join(', ')}</div>}
          <div className={'pay' + (mine.payment !== 'unpaid' ? ' paid' : '')}>
            {mine.payment !== 'unpaid' ? (
              <div><strong>Paid</strong> <span className="muted">· thanks! ({mine.payment.replace('paid_', '').replace('venmo', 'Venmo')})</span></div>
            ) : (
              <>
                <div className="pay-amount">You owe {money(ledger?.total_cents ?? mine.cost_cents)}</div>
                {ledger && ledger.meals_cents > 0 && <div className="muted small">Lodging {money(ledger.lodging_cents)} + meals {money(ledger.meals_cents)}</div>}
                {ev.payment_instructions
                  ? <div className="pay-instr">{ev.payment_instructions}</div>
                  : <div className="muted small">An organizer will tell you how to pay.</div>}
                {ev.payment_due && <div className="muted small">Please pay by {fmtDay(ev.payment_due)}.</div>}
              </>
            )}
          </div>

          {ev.event_start && ev.event_end && (
            <p className="small"><a href={icsHref(ev, mine.room_label)} download="tregocon.ics">Add the weekend to your calendar</a></p>
          )}
          <TripNotes key={`${mine.dietary_notes}|${mine.arrival}`} mine={mine} onSaved={(r) => setMine({ ...mine, ...r })} />
          {!editing && !confirmRelease && (
            <div className="btnrow">
              <button onClick={startEdit}>Change nights or people</button>
              <button className="secondary" onClick={() => setConfirmRelease(true)}>Release room</button>
            </div>
          )}
          {confirmRelease && (
            <div className="confirm">
              <p><strong>Release {mine.room_label}?</strong> Someone else can book it right away, and your meal sign-ups will be cleared.</p>
              <div className="btnrow">
                <button className="danger" disabled={busy} onClick={release}>Yes, release it</button>
                <button onClick={() => setConfirmRelease(false)}>Keep my room</button>
              </div>
            </div>
          )}
          {editing && (
            <div className="edit">
              <PartyEditor nights={nights} setNights={setNights} partner={partner} setPartner={setPartner}
                kids={kids} setKids={setKids} bunkAllowed={myRoom?.kind !== 'bunk'} />
              {myRoom?.kind !== 'bunk' && kidsInBunk.length > 0 && bunkPicker(kidsInBunk.length)}
              <div className="total">Total <strong>{money(total)}</strong></div>
              {err && <p className="err" role="alert">{err}</p>}
              <div className="btnrow">
                <button disabled={busy} onClick={saveChange}>Save changes</button>
                <button className="secondary" onClick={stopEdit}>Cancel</button>
              </div>
            </div>
          )}
        </div>
      )}

      {!mine && (
        <div className="card step">
          <h3><span className="step-n">1</span>Nights and who's coming</h3>
          <PartyEditor nights={nights} setNights={setNights} partner={partner} setPartner={setPartner} kids={kids} setKids={setKids} />
          <div className="total">{partySize} {partySize === 1 ? 'person' : 'people'} × {nights.length} {nights.length === 1 ? 'night' : 'nights'} = <strong>{money(total)}</strong></div>
          <p className="muted small">One room per person or couple, please. Kids can share your room if there's a bed, or sleep in a bunk room.</p>
        </div>
      )}

      <div className={mine ? '' : 'card step'}>
        {!mine && (
          <>
            <h3><span className="step-n">2</span>Pick a room</h3>
            <label className="switch-row">
              <span>Show only rooms that fit you</span>
              <input type="checkbox" role="switch" checked={fitOnly} onChange={(e) => setFitOnly(e.target.checked)} />
            </label>
          </>
        )}
        {mine && <h3 className="section-h">Lodges</h3>}

        {ordered.map(({ lg, full }) => {
          const privates = lg.rooms.filter((r) => r.kind !== 'bunk');
          const open = privates.filter((r) => r.spaces_left > 0);
          // Small parties see queen rooms first, keeping the bigger family rooms
          // (double + twin) for families who need the extra bed.
          const shown = open.filter((r) => !fitOnly || mine || fits(r))
            .sort((a, b) => (inRoomSize <= 2 ? a.capacity - b.capacity : 0));
          const taken = privates.filter((r) => r.spaces_left <= 0);
          const bunks = lg.rooms.filter((r) => r.kind === 'bunk');
          const collapsed = full && !openFull[lg.id];
          return (
            <section key={lg.id} className={'lodge' + (full ? ' full' : '')} aria-label={lg.name}>
              <button type="button" className="lodge-head" aria-expanded={!collapsed}
                onClick={() => full && setOpenFull({ ...openFull, [lg.id]: !openFull[lg.id] })}>
                <span className="lodge-name">{lg.name}</span>
                <span className={'lodge-count' + (open.length ? ' has' : '')}>{full ? 'Full' : `${open.length} of ${privates.length} open`}</span>
              </button>
              {(() => {
                const w = lg.waitlist || { count: 0 };
                const inThisLodge = mine && mine.room_kind !== 'bunk' && (mine.room_label || '').endsWith(`(${lg.name})`);
                const heldForMe = data.my_offer && data.my_offer.lodge_id === lg.id;
                if (inThisLodge || heldForMe || (open.length > 0 && !w.my_position)) return null;
                return (
                  <div className="waitlist">
                    {w.my_position ? (
                      <>
                        <span>You're number {w.my_position} in line for a room here.</span>
                        <button type="button" className="linklike small" onClick={() => window.confirm(`Leave the ${lg.name} waitlist?`) && wl(`${lg.id}/leave`, () => `You've left the ${lg.name} waitlist.`)}>Leave the waitlist</button>
                      </>
                    ) : (
                      <>
                        <span>{w.count ? `${w.count} ${w.count === 1 ? 'person is' : 'people are'} waiting. ` : ''}When a room here opens, the next person in line gets it held for a day.</span>
                        <button type="button" className="small-btn" onClick={() => wl(`${lg.id}/join`, (r) => `You're on the ${lg.name} waitlist, number ${r.position} in line. We'll email you when a room opens.`)}>Join the waitlist</button>
                      </>
                    )}
                  </div>
                );
              })()}
              {!collapsed && (
                <>
                  {lg.description && <p className="muted small">{lg.description}</p>}
                  {shown.map((r) => roomRow({ ...r, lodge: lg.name }))}
                  {!mine && open.length > 0 && shown.length === 0 && (
                    <p className="muted small">None of the {open.length} open rooms here sleep {inRoomSize}. Try another lodge, or put kids in a bunk room.</p>
                  )}
                  {!mine && fitOnly && shown.length > 0 && shown.length < open.length && (
                    <p className="muted small">{open.length - shown.length} more open {open.length - shown.length === 1 ? 'room is' : 'rooms are'} too small for your group.</p>
                  )}
                  {taken.length > 0 && (
                    <button type="button" className="linklike" aria-expanded={!!openTaken[lg.id]}
                      onClick={() => setOpenTaken({ ...openTaken, [lg.id]: !openTaken[lg.id] })}>
                      {openTaken[lg.id] ? '▾' : '▸'} {taken.length} taken {taken.length === 1 ? 'room' : 'rooms'}
                    </button>
                  )}
                  {openTaken[lg.id] && taken.map((r) => (
                    <div key={r.id} className="taken-row">
                      <span>{r.label}</span>
                      <span className="muted">{r.occupants.length ? r.occupants.filter((o) => !o.is_guest).map((o) => o.display_name).join(', ') : (r.held_until ? 'Held for the waitlist' : '')}</span>
                    </div>
                  ))}
                  {bunks.length > 0 && (
                    <>
                      <div className="group-label">Bunk rooms</div>
                      {!adultsInBunks && <p className="muted small">Kids can take a bunk spot now (add them above as "Bunk room"). Adults can book bunks once every private room is gone.</p>}
                      {bunks.map((r) => roomRow({ ...r, lodge: lg.name }))}
                    </>
                  )}
                </>
              )}
            </section>
          );
        })}
      </div>

      <div className="card">
        <button type="button" className="linklike" aria-expanded={showWho} onClick={() => setShowWho(!showWho)}>
          {showWho ? '▾' : '▸'} Who's where
        </button>
        {showWho && lodges.map((lg) => (
          <div key={lg.id} className="who-lodge">
            <div className="group-label">{lg.name}</div>
            {lg.rooms.filter((r) => r.occupants.length).map((r) => (
              <div key={r.id} className="taken-row">
                <span>{r.label}</span>
                <span className="muted">{r.occupants.map((o) => o.display_name + (o.is_guest && o.guest_of ? ` (with ${o.guest_of})` : '') + (!o.is_guest && o.commitment === 'maybe' ? ' (maybe)' : '')).join(', ')}</span>
              </div>
            ))}
          </div>
        ))}
      </div>

      {chosen && (
        <div className="sheet-backdrop" onClick={() => !busy && setChosen(null)}>
          <div className="sheet" role="dialog" aria-modal="true" aria-label={`Book ${chosen.label}`} onClick={(e) => e.stopPropagation()}>
            <div className="sheet-title">{chosen.label} · {chosen.lodge}</div>
            <div className="muted">{bed(chosen.bed_config)} · {nights.map((n) => LABEL[n]).join(', ')}</div>
            <div className="muted">
              You{partnerName ? `, ${partnerName}` : ''}
              {(chosen.kind === 'bunk' ? named(kids) : kidsInRoom).map((k) => `, ${k.name.trim()}`).join('')}
              {chosen.kind !== 'bunk' && kidsInBunk.length > 0 && ` · in a bunk room: ${kidsInBunk.map((k) => k.name.trim()).join(', ')}`}
            </div>
            {chosen.kind !== 'bunk' && kidsInBunk.length > 0 && bunkPicker(kidsInBunk.length)}
            <div className="field-label">Are you sure you're coming?</div>
            <div className="seg" role="group" aria-label="How sure are you">
              <button type="button" className={!maybe ? 'on' : ''} onClick={() => setMaybe(false)}>Yes, I'm coming</button>
              <button type="button" className={maybe ? 'on' : ''} onClick={() => setMaybe(true)}>Maybe</button>
            </div>
            {maybe && <p className="muted small">The room is still yours. Organizers see you as a maybe; switch to "coming" any time from Your room.</p>}
            <div className="total">Total <strong>{money(total)}</strong></div>
            {err && <p className="err" role="alert">{err}</p>}
            <button className="big" disabled={busy || (chosen.kind !== 'bunk' && kidsInBunk.length > 0 && !bunkRoom)} onClick={book}>
              {busy ? 'Booking…' : `Book ${chosen.label}`}
            </button>
            <button className="secondary wide" disabled={busy} onClick={() => setChosen(null)}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}
