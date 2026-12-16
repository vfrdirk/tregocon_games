import React, { useEffect, useState } from 'react';
import { api } from '../api.js';

const NIGHTS = ['thu', 'fri', 'sat'];
const LABEL = { thu: 'Thu', fri: 'Fri', sat: 'Sat' };
const money = (c) => `$${(c / 100).toFixed(2)}`;
const BED = {
  queen: '1 queen', single: '1 queen', double_twin: 'double + twin', double: '2 beds',
  bunk: 'bunks', pullout: 'pull-out couch',
};
const bed = (b) => BED[b] || b;
const FLOOR_ORDER = ['upstairs', 'main', 'down'];
const FLOOR_LABEL = { upstairs: 'Upstairs', main: 'Main Floor', down: 'Downstairs' };
const blankKid = () => ({ name: '', where: 'room' });

export default function Lodging() {
  const [data, setData] = useState(null);
  const [mine, setMine] = useState(null);
  const [sel, setSel] = useState({ room: null, nights: [] });
  const [people, setPeople] = useState([]); // [{name, where: 'room' | 'bunk'}]
  const [bunkRoom, setBunkRoom] = useState('');
  const [msg, setMsg] = useState('');
  const [editing, setEditing] = useState(false);
  const [confirmRelease, setConfirmRelease] = useState(false);
  const [err, setErr] = useState('');

  const load = async () => {
    const [av, my] = await Promise.all([api('/api/lodging/availability'), api('/api/lodging/my-reservation')]);
    setData(av); setMine(my.reservation);
  };
  useEffect(() => { load().catch((e) => setErr(e.message)); }, []);

  if (!data) return <div>Loading…</div>;

  const rate = data.event?.rate_per_night_cents ?? 5000;
  const allRooms = (data.lodges || []).flatMap((lg) => lg.rooms.map((r) => ({ ...r, lodge: lg.name })));
  const bunkRooms = allRooms.filter((r) => r.kind === 'bunk');
  const adultsInBunks = data.bunks_open_to_adults;
  const selectedRoom = editing && mine
    ? (allRooms.find((r) => r.id === mine.room_id) || null)
    : (allRooms.find((r) => r.id === sel.room) || null);
  const selIsBunk = selectedRoom?.kind === 'bunk';

  const named = people.filter((p) => p.name.trim());
  const inRoom = named.filter((p) => selIsBunk || p.where === 'room');
  const inBunk = selIsBunk ? [] : named.filter((p) => p.where === 'bunk');
  // How many more people fit in the chosen room besides you. When changing an
  // existing booking, your own party's spots count as available.
  const mineInRoom = editing && mine ? 1 + (mine.companions?.length || 0) : 0;
  const roomRoomFor = selectedRoom
    ? (selIsBunk ? selectedRoom.spaces_left + mineInRoom : selectedRoom.capacity) - 1
    : 0;
  const mineInBunk = (id) => (editing && mine && mine.bunk_room_id === id ? (mine.bunk_companions?.length || 0) : 0);
  const total = sel.nights.length * rate * (1 + named.length);

  const choose = (r) => {
    if (mine) return; // one booking per person: change it from "Your room"
    if (r.spaces_left <= 0) return;
    if (r.kind === 'bunk' && !adultsInBunks) return;
    setSel((s) => ({ ...s, room: r.id })); setErr('');
  };
  const toggleNight = (n) => setSel((s) => ({ ...s, nights: s.nights.includes(n) ? s.nights.filter((x) => x !== n) : [...s.nights, n] }));
  const setPerson = (i, patch) => setPeople((ps) => ps.map((p, j) => (j === i ? { ...p, ...patch } : p)));

  const startEdit = () => {
    setEditing(true); setErr(''); setMsg('');
    setSel({ room: null, nights: [...mine.nights] });
    setPeople([
      ...(mine.companions || []).map((name) => ({ name, where: 'room' })),
      ...(mine.bunk_companions || []).map((name) => ({ name, where: 'bunk' })),
    ]);
    setBunkRoom(mine.bunk_room_id ? String(mine.bunk_room_id) : '');
  };
  const stopEdit = () => { setEditing(false); setSel({ room: null, nights: [] }); setPeople([]); setBunkRoom(''); };

  const saveChange = async () => {
    setErr(''); setMsg('');
    if (sel.nights.length === 0) return setErr('Keep at least one night, or release the room instead');
    if (inRoom.length > roomRoomFor) return setErr(`${selectedRoom.label} sleeps ${roomRoomFor + 1} including you. Move someone to a bunk room.`);
    if (inBunk.length && !bunkRoom) return setErr('Pick a bunk room for the kids');
    try {
      const r = await api('/api/lodging/reserve', {
        method: 'PUT',
        body: {
          nights: sel.nights, companions: inRoom.map((p) => p.name.trim()),
          bunk_companions: inBunk.map((p) => p.name.trim()),
          bunk_room_id: inBunk.length ? Number(bunkRoom) : null,
        },
      });
      setMsg(`Booking updated: ${money(r.cost_cents)}. A confirmation email is on its way.`);
      stopEdit();
      await load();
    } catch (e) { setErr(e.message); }
  };

  const reserve = async () => {
    setErr(''); setMsg('');
    if (!sel.room || sel.nights.length === 0) return setErr('Pick a room and at least one night');
    if (inRoom.length > roomRoomFor) return setErr(`${selectedRoom.label} sleeps ${roomRoomFor + 1} including you. Move someone to a bunk room.`);
    if (inBunk.length && !bunkRoom) return setErr('Pick a bunk room for the kids');
    try {
      const r = await api('/api/lodging/reserve', {
        method: 'POST',
        body: {
          room_id: sel.room, nights: sel.nights, commitment_status: 'committed',
          companions: inRoom.map((p) => p.name.trim()),
          bunk_companions: inBunk.map((p) => p.name.trim()),
          bunk_room_id: inBunk.length ? Number(bunkRoom) : null,
        },
      });
      const extra = [...r.companions, ...r.bunk_companions];
      setMsg(`Reserved! ${r.nights.map((n) => LABEL[n]).join(', ')}: ${money(r.cost_cents)}${extra.length ? ` (incl. ${extra.join(', ')})` : ''}. A confirmation email is on its way.`);
      setSel({ room: null, nights: [] }); setPeople([]); setBunkRoom('');
      await load();
    } catch (e) { setErr(e.message); }
  };

  const cancel = async () => {
    try {
      await api('/api/lodging/reserve', { method: 'DELETE' });
      setConfirmRelease(false); stopEdit();
      setMsg('Room released. Your meal sign-ups were cleared too.');
      await load();
    } catch (e) { setErr(e.message); }
  };

  const roomCard = (r) => {
    const bunk = r.kind === 'bunk';
    const lockedBunk = bunk && !adultsInBunks;
    const full = r.spaces_left <= 0;
    const status = bunk
      ? (full ? 'FULL' : `${r.spaces_left} of ${r.capacity} spots open`)
      : (full ? 'Taken' : `Open · sleeps ${r.capacity}`);
    return (
      <div key={r.id}
        className={'room' + (bunk ? ' bunk' : '') + (sel.room === r.id ? ' sel' : '') + (full ? ' full' : '') + (lockedBunk && !full ? ' locked' : '')}
        onClick={() => choose(r)}>
        <div className="rlabel">{r.label} <small>({bed(r.bed_config)})</small></div>
        <div className="rcap">{status}</div>
        {lockedBunk && !full && <div className="rnote">Kids welcome now. Adults once private rooms are full.</div>}
        {r.notes && <div className="rnote">{r.notes}</div>}
        <div className="occupants">
          {r.occupants.length === 0 && <div className="occ empty">— empty —</div>}
          {r.occupants.map((o, i) => (
            <div key={i} className={'occ' + (o.is_guest ? ' guest' : '')}>
              <span className="oname">{o.display_name}{o.is_guest && o.guest_of ? ` (with ${o.guest_of})` : ''}</span>
              <span className="onights">{o.nights.map((n) => LABEL[n]).join(', ')}</span>
            </div>
          ))}
        </div>
      </div>
    );
  };

  return (
    <div>
      <h2>Lodging — {data.event?.name}</h2>
      {(data.event?.event_start || data.event?.event_end) && (
        <p className="event-dates">📅 {data.event.event_start ? new Date(data.event.event_start).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' }) : '?'} – {data.event.event_end ? new Date(data.event.event_end).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' }) : '?'}</p>
      )}
      <div className="card">
        <p><strong>Private rooms left: {data.private_rooms_left} of {data.private_rooms_total}</strong></p>
        <p className="muted">
          {money(rate)} per person per night, kids included. Please take one room per person or couple. Kids can
          stay in your room if there's a bed for them, or in a bunk room.
          {adultsInBunks ? ' Private rooms are full; bunk spots are open to everyone.' : ' Bunk rooms open to adults once the private rooms are full.'}
        </p>
      </div>
      {mine && (
        <div className="card">
          <h3>Your room</h3>
          <p>{mine.room_label} · {mine.nights.map((n) => LABEL[n]).join(', ')} · {money(mine.cost_cents)} · {mine.payment}</p>
          {mine.companions?.length > 0 && <p className="muted">With you: {mine.companions.join(', ')}</p>}
          {mine.bunk_companions?.length > 0 && <p className="muted">In {mine.bunk_room_label}: {mine.bunk_companions.join(', ')}</p>}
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
                <button className="danger" onClick={cancel}>Yes, release it</button>
                <button onClick={() => setConfirmRelease(false)}>Keep my room</button>
              </div>
            </div>
          )}
        </div>
      )}
      {msg && <p className="ok">{msg}</p>}
      {err && <p className="err">{err}</p>}

      {(data.lodges || []).map((lg) => (
        <div className="card" key={lg.id}>
          <h3>{lg.name}</h3>
          {lg.description && <p className="muted">{lg.description}</p>}
          {FLOOR_ORDER.map((floor) => {
            const rooms = lg.rooms.filter((r) => (FLOOR_ORDER.includes(r.floor) ? r.floor : 'main') === floor);
            if (!rooms.length) return null;
            return (
              <div key={floor}>
                <h4>{FLOOR_LABEL[floor]}</h4>
                <div className="rooms">{rooms.map(roomCard)}</div>
              </div>
            );
          })}
        </div>
      ))}

      {selectedRoom && (!mine || editing) && (
        <div className="card">
          <h3>{editing ? `Change your booking: ${selectedRoom.label} (${selectedRoom.lodge})` : `Reserve ${selectedRoom.label} (${selectedRoom.lodge})`}</h3>
          <p className="muted">{bed(selectedRoom.bed_config)} · {selIsBunk ? `${selectedRoom.spaces_left} spot(s) open` : `sleeps ${selectedRoom.capacity}, including you`}</p>
          {NIGHTS.map((n) => (
            <label key={n} className="night">
              <input type="checkbox" checked={sel.nights.includes(n)} onChange={() => toggleNight(n)} /> {LABEL[n]}
            </label>
          ))}
          <div style={{ marginTop: '.5rem' }}>
            <p className="muted">Bringing a partner or kids? Each is billed {money(rate)}/night.</p>
            {people.map((p, i) => (
              <div key={i} className="companion">
                <input placeholder="Full name" value={p.name} onChange={(e) => setPerson(i, { name: e.target.value })} />
                {!selIsBunk && (
                  <select value={p.where} onChange={(e) => setPerson(i, { where: e.target.value })}>
                    <option value="room">in my room</option>
                    <option value="bunk">bunk room (kids)</option>
                  </select>
                )}
                <button onClick={() => setPeople((ps) => ps.filter((_, j) => j !== i))}>✕</button>
              </div>
            ))}
            <button onClick={() => setPeople((ps) => [...ps, blankKid()])}>+ Add person</button>
            {inRoom.length > roomRoomFor && <p className="err">Only room for {roomRoomFor} more in {selectedRoom.label}.</p>}
            {inBunk.length > 0 && (
              <label style={{ display: 'block', marginTop: '.5rem' }}>Bunk room for the kids
                <select value={bunkRoom} onChange={(e) => setBunkRoom(e.target.value)}>
                  <option value="">Pick one…</option>
                  {bunkRooms.filter((b) => b.spaces_left + mineInBunk(b.id) >= inBunk.length).map((b) => (
                    <option key={b.id} value={b.id}>{b.label} ({b.lodge}), {b.spaces_left + mineInBunk(b.id)} open</option>
                  ))}
                </select>
              </label>
            )}
          </div>
          <p className="muted">Total: {money(total)}</p>
          {editing ? (
            <div className="btnrow">
              <button onClick={saveChange}>Save changes</button>
              <button className="secondary" onClick={stopEdit}>Cancel</button>
            </div>
          ) : (
            <button onClick={reserve}>Reserve</button>
          )}
        </div>
      )}
    </div>
  );
}
