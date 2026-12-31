import React, { useEffect, useState } from 'react';
import { api } from '../api.js';

// BGG's list of games, which powers the suggestions on the game board.
function GameList() {
  const [s, setS] = useState(null);
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState(null);
  useEffect(() => { api('/api/admin/bgg/list').then(setS).catch((e) => setNote({ bad: true, text: e.message })); }, []);
  const upload = async (e) => {
    e.preventDefault();
    const form = e.target;
    if (!file) return;
    if (file.size > 19 * 1024 * 1024) { setNote({ bad: true, text: "That file is too large. Upload BGG's zip instead of the CSV." }); return; }
    setBusy(true); setNote(null);
    const body = new FormData(); body.append('file', file);
    try { const r = await api('/api/admin/bgg/list', { method: 'POST', body }); setS(r); setNote({ text: `Game list updated: ${r.games.toLocaleString()} games.` }); setFile(null); form.reset(); }
    catch (er) { setNote({ bad: true, text: er.message }); } finally { setBusy(false); }
  };
  return (
    <div className="card">
      <h3>Game list</h3>
      <p className="muted">Suggests names when someone posts a game. Update it before each event so new releases show up.</p>
      {s && (s.games
        ? <p>{s.games.toLocaleString()} games, updated {new Date(s.updated_at).toLocaleDateString()}</p>
        : <p>No list yet, so people type game names by hand.</p>)}
      {s && !s.key_set && <p className="err">The BoardGameGeek key isn't set (BGG_API_TOKEN), so player counts won't fill in.</p>}
      <form onSubmit={upload}>
        <ol className="small">
          <li>Sign in to BoardGameGeek and open <a href="https://boardgamegeek.com/data_dumps/bg_ranks" target="_blank" rel="noopener">its data download page</a>.</li>
          <li>Download the latest file. The zip or the CSV inside it both work.</li>
          <li>Choose it here.</li>
        </ol>
        <label>File<input type="file" accept=".csv,.zip" onChange={(e) => setFile(e.target.files[0] || null)} /></label>
        <button type="submit" disabled={!file || busy}>{busy ? 'Updating…' : 'Update game list'}</button>
      </form>
      {note && <p className={note.bad ? 'err' : 'ok'} role="status">{note.text}</p>}
    </div>
  );
}

// One meal's settings: name, description, hosts, and 21+ for extras.
function MealEditor({ meal, edit, people, note, onChange, onSave, onRemove }) {
  const key = (h) => `${h.user_id}|${h.companion || ''}`;
  const picked = new Set(edit.hosts.map(key));
  const open = people.filter((p) => !picked.has(key(p)));
  const members = open.filter((p) => !p.companion);
  const guests = open.filter((p) => p.companion);
  const add = (k) => { const p = people.find((x) => key(x) === k); if (p) onChange({ hosts: [...edit.hosts, p] }); };
  return (
    <form className="mealadmin" onSubmit={(e) => { e.preventDefault(); onSave(); }}>
      <label>Name<input value={edit.label} placeholder={meal.service} onChange={(e) => onChange({ label: e.target.value })} /></label>
      <label>Description or recipe link
        <textarea rows={3} maxLength={1000} value={edit.description} placeholder="What's being served, or paste a link to the recipe" onChange={(e) => onChange({ description: e.target.value })} />
      </label>
      <label>Hosts
        <select value="" disabled={edit.hosts.length >= 8} onChange={(e) => add(e.target.value)}>
          <option value="">{edit.hosts.length >= 8 ? 'Up to 8 hosts' : 'Add a host…'}</option>
          {members.length > 0 && <optgroup label="Members">{members.map((p) => <option key={key(p)} value={key(p)}>{p.name}</option>)}</optgroup>}
          {guests.length > 0 && <optgroup label="In members' bookings">{guests.map((p) => <option key={key(p)} value={key(p)}>{p.name} (with {p.with})</option>)}</optgroup>}
        </select>
      </label>
      {edit.hosts.length > 0 && (
        <div className="chips">
          {edit.hosts.map((h) => <button key={key(h)} type="button" className="chip" aria-label={`Remove ${h.name} as a host`} onClick={() => onChange({ hosts: edit.hosts.filter((x) => key(x) !== key(h)) })}>{h.name} ✕</button>)}
        </div>
      )}
      {meal.extra && <label className="check"><input type="checkbox" checked={edit.adults_only} onChange={(e) => onChange({ adults_only: e.target.checked })} /> 21+ only</label>}
      <div className="btnrow">
        <button type="submit">Save</button>
        {meal.extra && <button type="button" className="ghost-danger" onClick={onRemove}>Remove</button>}
      </div>
      {note && <p className={note.bad ? 'err' : 'ok'} role="status">{note.text}</p>}
    </form>
  );
}

export default function Admin() {
  const [tab, setTab] = useState('dashboard');
  const [dash, setDash] = useState(null);
  const [users, setUsers] = useState([]);
  const [waitlists, setWaitlists] = useState([]);
  const [uq, setUq] = useState('');
  const [resendMsg, setResendMsg] = useState('');
  const [comms, setComms] = useState(null);
  const [cfg, setCfg] = useState({ name: '', resort_name: '', event_start: '', event_end: '', opens_at: '', closes_at: '', lodging_rate_per_night_cents: 5000, payment_instructions: '', payment_due: '' });

  const loadCfg = async () => {
    try {
      const r = await api('/api/event/config');
      if (r.event) {
        const e = r.event;
        setCfg({
          name: e.name || '',
          resort_name: e.resort_name || '',
          event_start: e.event_start ? e.event_start.slice(0, 16) : '',
          event_end: e.event_end ? e.event_end.slice(0, 16) : '',
          opens_at: e.opens_at ? e.opens_at.slice(0, 16) : '',
          closes_at: e.closes_at ? e.closes_at.slice(0, 16) : '',
          lodging_rate_per_night_cents: e.lodging_rate_per_night_cents ?? 5000,
          payment_instructions: e.payment_instructions || '',
          payment_due: e.payment_due || '',
        });
      }
    } catch (e) { setErr(e.message); }
  };
  const [nextYear, setNextYear] = useState(new Date().getFullYear() + 1);
  const [rooms, setRooms] = useState([]);
  const [roomEdits, setRoomEdits] = useState({});
  const [meals, setMeals] = useState([]);
  const [mealEdits, setMealEdits] = useState({});
  const [mealNote, setMealNote] = useState(null); // { id, text, bad }, shown on the meal it's about
  const [hostChoices, setHostChoices] = useState([]);
  const [mealPrice, setMealPrice] = useState('');
  const [newMeal, setNewMeal] = useState({ label: '', after_service: '', adults_only: false });
  const [msg, setMsg] = useState('');
  const [bookings, setBookings] = useState([]);
  const [moveTo, setMoveTo] = useState({});
  const [releasing, setReleasing] = useState(null);
  const [q, setQ] = useState('');
  const [eaters, setEaters] = useState(null);
  const [posting, setPosting] = useState(false);
  const loadEaters = async () => { try { setEaters((await api('/api/admin/meals/eaters')).meals); } catch (e) { setErr(e.message); } };
  const postHeadcounts = async () => {
    setErr(''); setMsg(''); setPosting(true);
    try {
      const r = await api('/api/admin/meals/post-headcounts', { method: 'POST' });
      setMsg(r.posted ? "Posted to the cooks' Discord channel." : "Not posted: the cooks' Discord webhook isn't set (DISCORD_COOKS_WEBHOOK_URL).");
    } catch (e) { setErr(e.message); } finally { setPosting(false); }
  };
  const setPaid = async (b, status) => {
    setErr(''); setMsg('');
    try { await api('/api/admin/payment', { method: 'POST', body: { user_id: b.user_id, status } }); setMsg(`${b.user}: ${status === 'unpaid' ? 'marked unpaid' : 'marked paid'}`); await loadBookings(); }
    catch (e) { setErr(e.message); }
  };
  const [err, setErr] = useState('');

  const loadDash = async () => {
    try {
      const r = await api('/api/admin/dashboard');
      setDash(r.event ? r.lodging : null);
      if (!r.event) setMsg('No event yet — seed the first event (run the seed script or use "Create next event" after one exists).');
    } catch (e) { setErr(e.message); }
  };
  const loadUsers = async () => { try { setUsers((await api('/api/admin/users')).users); } catch (e) { setErr(e.message); } };
  const removeWaiting = async (e, lodge) => {
    if (!window.confirm(`Take ${e.user} off the ${lodge} waitlist?${e.status === 'offered' ? ` The room held for them goes to the next person.` : ''}`)) return;
    try { await api(`/api/admin/waitlist/${e.id}`, { method: 'DELETE' }); await loadBookings(); } catch (err) { setErr(err.message); }
  };
  const loadBookings = async () => {
    try {
      const [b, d] = await Promise.all([api('/api/admin/reservations'), api('/api/lodging/availability')]);
      setBookings(b.reservations || []);
      api('/api/admin/waitlist').then((w) => setWaitlists(w.lodges || [])).catch(() => setWaitlists([]));
      const flat = [];
      for (const lg of (d.lodges || [])) for (const r of lg.rooms) flat.push({ ...r, lodge: lg.name });
      setRooms(flat);
    } catch (e) { setErr(e.message); }
  };
  const moveBooking = async (b) => {
    const room_id = Number(moveTo[b.id]);
    if (!room_id) return;
    setErr(''); setMsg('');
    try { await api(`/api/admin/reservations/${b.id}`, { method: 'PATCH', body: { room_id } }); setMsg(`Moved ${b.user}. They've been emailed.`); setMoveTo({ ...moveTo, [b.id]: '' }); await loadBookings(); }
    catch (e) { setErr(e.message); }
  };
  const releaseBooking = async (b) => {
    setErr(''); setMsg('');
    try { await api(`/api/admin/reservations/${b.id}`, { method: 'DELETE' }); setMsg(`Released ${b.user}'s room. They've been emailed.`); setReleasing(null); await loadBookings(); }
    catch (e) { setErr(e.message); }
  };
  const loadComms = async () => { try { setComms(await api('/api/admin/event/comms-status')); } catch (e) { setErr(e.message); } };
  const loadRooms = async () => {
    try {
      const d = await api('/api/lodging/availability');
      const flat = [];
      for (const lg of (d.lodges || [])) for (const r of lg.rooms) flat.push(r);
      setRooms(flat);
      const init = {};
      for (const r of flat) init[r.id] = { label: r.label, floor: r.floor, bed_config: r.bed_config, kind: r.kind, capacity: r.capacity };
      setRoomEdits(init);
      if (!d.lodges || d.lodges.length === 0) setMsg('No rooms yet — seed an event first.');
    } catch (e) { setErr(e.message); }
  };

  // Reload the meals. With keep, unsaved edits stay, except on the meal just saved.
  const loadMeals = async (keep = false, savedId = null) => {
    try {
      const r = await api('/api/meals');
      setMeals(r.services || []);
      setMealEdits((prev) => Object.fromEntries((r.services || []).map((m) => [m.id,
        keep && m.id !== savedId && prev[m.id] ? prev[m.id]
          : { label: m.label || '', adults_only: !!m.adults_only, description: m.description || '', hosts: m.hosts || [] }])));
      if (!keep) setMealPrice(((r.event?.meal_price_per_service_cents || 0) / 100).toFixed(2));
    } catch (e) { setErr(e.message); }
  };
  const loadHostChoices = async () => { try { setHostChoices((await api('/api/admin/meals/host-choices')).people); } catch (e) { setErr(e.message); } };
  const saveMealPrice = async (e) => {
    e.preventDefault();
    const price_cents = Math.round(parseFloat(mealPrice) * 100);
    if (!(price_cents >= 0)) { setMealNote({ id: 'price', bad: true, text: 'Enter a price, or 0 for no charge.' }); return; }
    try {
      await api('/api/admin/meal-price', { method: 'POST', body: { price_cents } });
      setMealPrice((price_cents / 100).toFixed(2));
      setMealNote({ id: 'price', text: 'Saved. It applies to every meal.' });
    } catch (er) { setMealNote({ id: 'price', bad: true, text: er.message }); }
  };
  const addMeal = async (e) => {
    e.preventDefault();
    try {
      const r = await api('/api/admin/meal', { method: 'POST', body: newMeal });
      setMealNote({ id: 'new', text: `Added "${r.label}". You can fill in its description and hosts above.` });
      setNewMeal({ label: '', after_service: '', adults_only: false });
      await Promise.all([loadMeals(true), loadEaters()]);
    } catch (er) { setMealNote({ id: 'new', bad: true, text: er.message }); }
  };
  const removeMeal = async (m) => {
    if (!window.confirm(`Remove ${m.label}?${m.headcount ? ` ${m.headcount} signed up, and their sign-ups for it will be deleted.` : ''}`)) return;
    try { await api(`/api/admin/meal/${m.id}`, { method: 'DELETE' }); setMealNote({ id: 'new', text: `Removed "${m.label}"` }); await Promise.all([loadMeals(true), loadEaters()]); }
    catch (er) { setMealNote({ id: m.id, bad: true, text: er.message }); }
  };
  const saveMeal = async (id) => {
    try {
      const e = mealEdits[id];
      const was = meals.find((m) => m.id === id);
      const hosts = e.hosts.map((h) => ({ user_id: h.user_id, companion: h.companion || null }));
      const body = { label: e.label, hosts, adults_only: e.adults_only };
      // Hosts can edit the description too, so only send it if it was changed here.
      if (e.description !== (was?.description || '')) body.description = e.description;
      await api(`/api/admin/meal/${id}`, { method: 'PATCH', body });
      const check = e.adults_only && was && !was.adults_only && was.headcount > 0;
      setMealNote({ id, text: `Saved${check ? `. ${was.headcount} already signed up without being asked their age, so check the names at the top of this page.` : ''}` });
      await Promise.all([loadMeals(true, id), loadEaters()]);
    } catch (er) { setMealNote({ id, bad: true, text: er.message }); }
  };

  useEffect(() => {
    if (tab === 'dashboard') loadDash();
    if (tab === 'users') loadUsers();
    if (tab === 'comms') loadComms();
    if (tab === 'bookings') loadBookings();
    if (tab === 'meals') { setMealNote(null); loadEaters(); loadMeals(); loadHostChoices(); }
    if (tab === 'rooms') loadRooms();
    if (tab === 'config') loadCfg();
  }, [tab]);

  const setStatus = async (id, status) => { try { await api(`/api/admin/users/${id}`, { method: 'POST', body: { status } }); await loadUsers(); } catch (e) { setErr(e.message); } };
  const resendApproval = async (count) => {
    if (!window.confirm(`Email ${count === 1 ? 'this member' : `these ${count} members`} their approval with a link to log in? Anyone emailed in the last week is skipped.`)) return;
    setResendMsg('');
    try {
      const r = await api('/api/admin/resend-approval', { method: 'POST' });
      setResendMsg(r.sent ? `Sent to ${r.names.join(', ')}.` : 'Nobody to email: everyone was emailed in the last week.');
      await loadUsers();
    } catch (e) { setResendMsg(e.message); }
  };
  const changeAccess = (u, status) => {
    if (status === u.status) return;
    if ((status === 'admin' || u.status === 'admin') && !window.confirm(status === 'admin' ? `Make ${u.display_name} an organizer? They'll see everyone's contact details and can change bookings.` : `Remove organizer access from ${u.display_name}?`)) return;
    setStatus(u.id, status);
  };
  const delUser = async (id) => {
    if (!window.confirm('Delete this user? Removes their profile, reservations, and uploaded photos. Cannot be undone.')) return;
    try { await api(`/api/auth/users/${id}`, { method: 'DELETE' }); await loadUsers(); } catch (e) { setErr(e.message); }
  };
  const saveCfg = async (e) => {
    e.preventDefault();
    const body = {
      ...cfg,
      event_start: cfg.event_start || null,
      event_end: cfg.event_end || null,
      registration_opens_at: cfg.opens_at || null,
      registration_closes_at: cfg.closes_at || null,
    };
    delete body.opens_at;
    delete body.closes_at;
    setErr(''); setMsg('');
    try { await api('/api/admin/event/config', { method: 'PUT', body }); setMsg('Config saved'); }
    catch (e) { setErr(e.message); }
  };
  const createNext = async () => {
    try { const r = await api('/api/admin/event/create-next', { method: 'POST', body: { year: nextYear } }); setMsg(r.message); }
    catch (e) { setErr(e.message); }
  };
  const saveRoom = async (id) => {
    try {
      const e = roomEdits[id];
      await api(`/api/admin/room/${id}`, { method: 'PATCH', body: e });
      setMsg(`Saved "${e.label}"`);
      await loadRooms();
    } catch (er) { setErr(er.message); }
  };

  return (
    <div>
      <h2>Admin</h2>
      <nav className="subnav">
        {['dashboard', 'bookings', 'meals', 'games', 'users', 'rooms', 'config', 'comms'].map((t) => <button key={t} className={tab === t ? 'active' : ''} onClick={() => setTab(t)}>{t}</button>)}
      </nav>
      {msg && <p className="ok">{msg}</p>}
      {err && <p className="err">{err}</p>}

      {tab === 'dashboard' && dash && (
        <div className="card">
          <h3>Coordinator summary</h3>
          <p>Reservations: {dash.reservations} · Rooms filled: {dash.rooms_filled}/{dash.rooms_total} · Nights booked: {dash.nights_booked}</p>
          <p>Lodging revenue: ${(dash.lodging_revenue_cents / 100).toFixed(2)} · Paid: {dash.paid_count}</p>
        </div>
      )}

      {tab === 'users' && (() => {
        const term = uq.trim().toLowerCase();
        const shown = [...users].sort((a, b) => a.display_name.localeCompare(b.display_name)).filter((u) => !term || [u.display_name, u.email, u.phone].some((v) => (v || '').toLowerCase().includes(term)));
        const waiting = shown.filter((u) => u.status === 'pending');
        const members = shown.filter((u) => u.status !== 'pending');
        const pendingAll = users.filter((u) => u.status === 'pending').length;
        const neverIn = users.filter((u) => u.status === 'approved' && !u.signed_in);
        const row = (u) => (
          <div className="userrow" key={u.id}>
            <div className="who">
              <strong>{u.display_name}</strong>{u.status === 'admin' && <span className="badge" style={{ marginLeft: '.4rem' }}>organizer</span>}
              {u.status === 'approved' && !u.signed_in && <span className="muted small" style={{ marginLeft: '.5rem' }}>never signed in</span>}
              <div className="contact small">
                <a href={`mailto:${u.email}`}>{u.email}</a>
                {u.phone && <a href={`tel:${u.phone}`}>{u.phone}</a>}
              </div>
            </div>
            <div className="useractions">
              {u.status === 'pending' && <button className="small-btn" onClick={() => setStatus(u.id, 'approved')}>Approve</button>}
              <select aria-label={`Access for ${u.display_name}`} value={u.status} onChange={(e) => changeAccess(u, e.target.value)}>
                <option value="pending">Pending</option>
                <option value="approved">Member</option>
                <option value="admin">Organizer</option>
              </select>
              <button className="small-btn ghost-danger" onClick={() => delUser(u.id)}>Delete</button>
            </div>
          </div>
        );
        return (
          <div className="card">
            <h3>Users</h3>
            <p className="muted small">{users.length} accounts{pendingAll ? `, ${pendingAll} waiting for approval` : ''}</p>
            {neverIn.length > 0 && (
              <div className="callout">
                <p><strong>{neverIn.length === 1 ? '1 member has' : `${neverIn.length} members have`} never signed in.</strong> People approved before approval emails were added never got one.</p>
                <button className="small-btn" onClick={() => resendApproval(neverIn.length)}>Email them their approval</button>
                {resendMsg && <p className="muted small" style={{ marginTop: '.5rem' }}>{resendMsg}</p>}
              </div>
            )}
            {!neverIn.length && resendMsg && <p className="muted small">{resendMsg}</p>}
            <input className="admin-search" type="search" placeholder="Search name, email or phone" value={uq} onChange={(e) => setUq(e.target.value)} />
            {waiting.length > 0 && (<><h4>Waiting for approval</h4>{waiting.map(row)}</>)}
            {members.length > 0 && (<><h4>Members</h4>{members.map(row)}</>)}
            {shown.length === 0 && <p className="muted">No one matches that search.</p>}
          </div>
        );
      })()}

      {tab === 'config' && (
        <div className="card">
          <h3>Event settings</h3>
          <form onSubmit={saveCfg}>
            <label>Event name<input type="text" value={cfg.name} onChange={(e) => setCfg({ ...cfg, name: e.target.value })} /></label>
            <label>Resort / venue name<input type="text" value={cfg.resort_name} onChange={(e) => setCfg({ ...cfg, resort_name: e.target.value })} /></label>
            <label>Event starts<input type="datetime-local" value={cfg.event_start} onChange={(e) => setCfg({ ...cfg, event_start: e.target.value })} /></label>
            <label>Event ends<input type="datetime-local" value={cfg.event_end} onChange={(e) => setCfg({ ...cfg, event_end: e.target.value })} /></label>
            <label>Registration opens<input type="datetime-local" value={cfg.opens_at} onChange={(e) => setCfg({ ...cfg, opens_at: e.target.value })} /></label>
            <label>Registration closes<input type="datetime-local" value={cfg.closes_at} onChange={(e) => setCfg({ ...cfg, closes_at: e.target.value })} /></label>
            <label>Lodging $/night (cents)<input type="number" value={cfg.lodging_rate_per_night_cents} onChange={(e) => setCfg({ ...cfg, lodging_rate_per_night_cents: +e.target.value })} /></label>
            <label>How to pay (shown on each member's booking)
              <textarea rows={3} placeholder="e.g. Venmo @TregoCon (Dirk), or cash at check-in" value={cfg.payment_instructions} onChange={(e) => setCfg({ ...cfg, payment_instructions: e.target.value })} />
            </label>
            <label>Payment due<input type="date" value={cfg.payment_due} onChange={(e) => setCfg({ ...cfg, payment_due: e.target.value })} /></label>
            <button type="submit">Save</button>
          </form>
          <h3>Next event</h3>
          <label>Year<input type="number" value={nextYear} onChange={(e) => setNextYear(+e.target.value)} /></label>
          <button onClick={createNext}>Create next event (copy template)</button>
        </div>
      )}

      {tab === 'rooms' && (
        <div className="card">
          <h3>Rooms (rename / relabel live)</h3>
          <p className="muted">Edit a room's name, floor, beds, type (private or shared bunk) or how many it sleeps, then Save. No redeploy needed.</p>
          {rooms.map((r) => (
            <div key={r.id} className="roomedit">
              <input value={roomEdits[r.id]?.label || ''} onChange={(e) => setRoomEdits({ ...roomEdits, [r.id]: { ...roomEdits[r.id], label: e.target.value } })} />
              <select value={roomEdits[r.id]?.floor || 'main'} onChange={(e) => setRoomEdits({ ...roomEdits, [r.id]: { ...roomEdits[r.id], floor: e.target.value } })}>
                <option value="upstairs">Upstairs</option>
                <option value="main">Main</option>
                <option value="down">Down</option>
              </select>
              <select value={roomEdits[r.id]?.bed_config || 'double'} onChange={(e) => setRoomEdits({ ...roomEdits, [r.id]: { ...roomEdits[r.id], bed_config: e.target.value } })}>
                <option value="queen">Queen</option>
                <option value="double_twin">Double + twin</option>
                <option value="bunk">Bunks</option>
                <option value="pullout">Pull-out</option>
                <option value="double">2 beds (old)</option>
                <option value="single">Queen (old)</option>
              </select>
              <select value={roomEdits[r.id]?.kind || 'private'} onChange={(e) => setRoomEdits({ ...roomEdits, [r.id]: { ...roomEdits[r.id], kind: e.target.value } })}>
                <option value="private">Private</option>
                <option value="bunk">Bunk (shared)</option>
              </select>
              <input type="number" min="1" style={{ width: '4rem', flex: 'none' }} title="Sleeps" value={roomEdits[r.id]?.capacity ?? 2} onChange={(e) => setRoomEdits({ ...roomEdits, [r.id]: { ...roomEdits[r.id], capacity: +e.target.value } })} />
              <button onClick={() => saveRoom(r.id)}>Save</button>
            </div>
          ))}
        </div>
      )}

      {tab === 'bookings' && (
        <div className="card">
          <h3>Bookings ({bookings.length})</h3>
          <p className="muted">Move someone to another room or release their booking. They get an email either way.</p>
          {waitlists.map((w) => (
            <div key={w.lodge_id} className="callout">
              <strong>{w.lodge} waitlist</strong>
              {w.entries.map((e, i) => (
                <div key={e.id} className="waitrow">
                  <span>{i + 1}. {e.user}{e.status === 'offered' && e.room
                    ? <span className="muted"> · {e.room} held until {new Date(e.held_until).toLocaleString(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' })}</span>
                    : <span className="muted"> · waiting since {new Date(e.joined_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}</span>}</span>
                  <button type="button" className="linklike small" onClick={() => removeWaiting(e, w.lodge)}>Remove</button>
                </div>
              ))}
            </div>
          ))}
          <p><a href="/api/admin/roster.csv">Download roster (CSV)</a> <span className="muted">· names, email, phone, rooms, nights and totals for the resort or check-in</span></p>
          {bookings.length === 0 && <p className="muted">No bookings yet.</p>}
          {bookings.length > 0 && (
            <>
              <input className="admin-search" type="search" placeholder="Search name, email or room" value={q} onChange={(e) => setQ(e.target.value)} />
              <p className="muted small">
                Paid {bookings.filter((b) => b.payment !== 'unpaid').length} of {bookings.length} ·
                {' '}${(bookings.filter((b) => b.payment === 'unpaid').reduce((t, b) => t + b.cost_cents, 0) / 100).toFixed(2)} lodging still owed
              </p>
            </>
          )}
          {bookings
            .filter((b) => !q.trim() || `${b.user} ${b.email} ${b.room}`.toLowerCase().includes(q.trim().toLowerCase()))
            .map((b, i, arr) => {
              const lodge = b.lodge || '';
              const prevLodge = i > 0 ? (arr[i - 1].lodge || '') : null;
              return (
            <React.Fragment key={b.id}>
            {lodge !== prevLodge && <div className="group-label">{lodge}</div>}
            <div key={b.id} className="booking">
              <div><strong>{b.user}</strong>{b.commitment === 'maybe' && <span className="badge" style={{ marginLeft: '.4rem' }}>maybe</span>} <span className="muted">{b.email}{b.phone ? `, ${b.phone}` : ''}</span></div>
              <div>{b.room_label || b.room} · {b.nights.map((n) => n[0].toUpperCase() + n.slice(1)).join(', ')} · ${(b.cost_cents / 100).toFixed(2)}{' '}
                <select className="paysel" aria-label={`Payment for ${b.user}`} value={b.payment} onChange={(e) => setPaid(b, e.target.value)}>
                  <option value="unpaid">Not paid</option>
                  <option value="paid_venmo">Paid: Venmo</option>
                  <option value="paid_cash">Paid: cash</option>
                  <option value="paid_other">Paid: other</option>
                </select>
              </div>
              {b.arrival && <div className="small"><span className="muted">Arriving:</span> {b.arrival}</div>}
              {b.dietary_notes && <div className="small"><span className="muted">Diet notes:</span> {b.dietary_notes}</div>}
              {(b.companions.length > 0 || b.bunk_companions.length > 0) && (
                <div className="muted">
                  {b.companions.length > 0 && `With: ${b.companions.join(', ')}`}
                  {b.bunk_companions.length > 0 && ` · In ${b.bunk_room}: ${b.bunk_companions.join(', ')}`}
                </div>
              )}
              {releasing === b.id ? (
                <div className="confirm">
                  <span>Release {b.user}'s room? Their meal sign-ups are cleared too.</span>
                  <div className="btnrow">
                    <button className="danger" onClick={() => releaseBooking(b)}>Yes, release</button>
                    <button onClick={() => setReleasing(null)}>Cancel</button>
                  </div>
                </div>
              ) : (
                <div className="btnrow">
                  <select value={moveTo[b.id] || ''} onChange={(e) => setMoveTo({ ...moveTo, [b.id]: e.target.value })}>
                    <option value="">Move to…</option>
                    {rooms.filter((r) => r.id !== b.room_id && r.spaces_left > 0).map((r) => (
                      <option key={r.id} value={r.id}>{r.label} ({r.lodge}){r.kind === 'bunk' ? `, ${r.spaces_left} spots` : ''}</option>
                    ))}
                  </select>
                  <button disabled={!moveTo[b.id]} onClick={() => moveBooking(b)}>Move</button>
                  <button className="secondary" onClick={() => setReleasing(b.id)}>Release</button>
                </div>
              )}
            </div>
            </React.Fragment>
              );
            })}
        </div>
      )}

      {tab === 'meals' && (<>
        <div className="card">
          <h3>Meals for the cooks</h3>
          <p className="muted small">Headcounts post to the cooks' Discord channel at 9 am every Monday from four weeks before the event, then every day for the last four days, so they can shop and prep. They stop once the weekend starts. Post now any time.</p>
          <button disabled={posting} onClick={postHeadcounts}>{posting ? 'Posting…' : "Post headcounts to cooks' Discord"}</button>
          {(eaters || []).map((m) => (
            <div key={m.service} className="booking eaters">
              <div><strong>{m.label}</strong> · {m.headcount} eating</div>
              {m.people.length > 0 && <div className="muted">{m.people.join(', ')}</div>}
            </div>
          ))}
        </div>
        <div className="card">
          <h3>Meal setup</h3>
          <p className="muted small">Members see each meal's description and hosts on the Meals page. Hosts can edit their own meal's description there, and they're named in the cooks' headcounts.</p>
          <form className="mealprice" onSubmit={saveMealPrice}>
            <label>Price per person ($)<input type="number" min="0" step="0.01" inputMode="decimal" value={mealPrice} onChange={(e) => setMealPrice(e.target.value)} /></label>
            <button type="submit">Save price</button>
          </form>
          {mealNote?.id === 'price' && <p className={mealNote.bad ? 'err' : 'ok'} role="status">{mealNote.text}</p>}
          {meals.map((m) => mealEdits[m.id] && (
            <MealEditor key={m.id} meal={m} edit={mealEdits[m.id]} people={hostChoices} note={mealNote?.id === m.id ? mealNote : null}
              onChange={(c) => { setMealNote(null); setMealEdits((prev) => ({ ...prev, [m.id]: { ...prev[m.id], ...c } })); }}
              onSave={() => saveMeal(m.id)} onRemove={() => removeMeal(m)} />
          ))}
          {meals.length > 0 && (
            <form className="mealadmin" onSubmit={addMeal}>
              <h4>Add a meal or extra</h4>
              <p className="muted small">Members sign up for it on the Meals page, and it's counted for the cooks like any other meal. Put the day in the name.</p>
              <label>Name<input value={newMeal.label} maxLength={60} placeholder="e.g. Friday Bloody Mary Bar" onChange={(e) => setNewMeal({ ...newMeal, label: e.target.value })} /></label>
              <label>List it after
                <select value={newMeal.after_service} onChange={(e) => setNewMeal({ ...newMeal, after_service: e.target.value })}>
                  <option value="">Pick a meal…</option>
                  {meals.filter((m) => !m.extra).map((m) => <option key={m.id} value={m.service}>{m.label}</option>)}
                </select>
              </label>
              <label className="check"><input type="checkbox" checked={newMeal.adults_only} onChange={(e) => setNewMeal({ ...newMeal, adults_only: e.target.checked })} /> 21+ only (members confirm each person's age)</label>
              <button type="submit" disabled={!newMeal.label.trim() || !newMeal.after_service}>Add meal</button>
              {mealNote?.id === 'new' && <p className={mealNote.bad ? 'err' : 'ok'} role="status">{mealNote.text}</p>}
            </form>
          )}
        </div>
      </>)}

      {tab === 'games' && <GameList />}

      {tab === 'comms' && comms && (
        <div className="card">
          <h3>Comms channels</h3>
          <p>Email ({comms.email_provider}): <strong>{comms.email_enabled ? `LIVE, from ${comms.email_from}` : 'disabled (no RESEND_API_KEY)'}</strong></p>
          {comms.email_usage && (
            <p className={comms.email_usage.day >= comms.email_usage.day_limit * 0.8 ? 'err' : 'muted'}>
              Emails sent: {comms.email_usage.day} of {comms.email_usage.day_limit} in the last 24 hours,
              {' '}{comms.email_usage.month} of {comms.email_usage.month_limit} in the last 30 days.
              The last {comms.email_usage.reserve} each day are kept for password resets and booking emails.
            </p>
          )}
          <p>Discord announcements: <strong>{comms.discord_enabled ? 'LIVE' : 'disabled (no DISCORD_WEBHOOK_URL)'}</strong></p>
          <p>Discord cooks' headcounts: <strong>{comms.cooks_enabled ? 'LIVE' : 'disabled (no DISCORD_COOKS_WEBHOOK_URL)'}</strong></p>
        </div>
      )}
    </div>
  );
}
