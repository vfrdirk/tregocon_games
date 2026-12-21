import React, { useEffect, useRef, useState } from 'react';
import { api, SSE_BASE } from '../api.js';

const TB = { now: 'Now', after_breakfast: 'After breakfast', noon: 'Noon', evening: 'Evening', specific_time: 'Specific time' };
const fmtTime = (iso) => { if (!iso) return ''; return new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }); };

// Game alerts: a public ntfy topic (no account). Shown until dismissed on this device.
function NotifyCard({ notify }) {
  const key = 'tc-game-alerts-dismissed';
  const [hidden, setHidden] = useState(() => { try { return localStorage.getItem(key) === '1'; } catch { return false; } });
  const [open, setOpen] = useState(false);
  if (!notify || !notify.enabled) return null;
  const host = notify.server.replace(/^https?:\/\//, '');
  const web = `${notify.server}/${notify.topic}`;
  if (hidden) {
    return <p className="muted small"><a href="#" onClick={(e) => { e.preventDefault(); setHidden(false); setOpen(true); try { localStorage.removeItem(key); } catch {} }}>Get game alerts on your phone</a></p>;
  }
  return (
    <div className="card notify-card">
      <div className="row between">
        <strong>Get game alerts</strong>
        <button className="secondary small-btn" onClick={() => { setHidden(true); try { localStorage.setItem(key, '1'); } catch {} }} aria-label="Hide game alerts">Hide</button>
      </div>
      <p className="muted small">A notification when someone posts a game, when a game is down to its last seat, or when one is cancelled. No account needed.</p>
      <div className="btnrow">
        <a className="button" href={`ntfy://${host}/${notify.topic}`}>Open in the ntfy app</a>
        <a className="button secondary" href={web} target="_blank" rel="noopener">Use your browser</a>
      </div>
      <button type="button" className="collapse-toggle" onClick={() => setOpen((v) => !v)}>{open ? '▾' : '▸'} Don't have the app?</button>
      {open && (
        <ol className="small">
          <li>Install ntfy: <a href="https://play.google.com/store/apps/details?id=io.heckel.ntfy" target="_blank" rel="noopener">Android</a> · <a href="https://apps.apple.com/us/app/ntfy/id1625396347" target="_blank" rel="noopener">iPhone</a></li>
          <li>Tap <b>+</b>, then <b>Use another server</b> and enter <code>{notify.server}</code></li>
          <li>Topic: <code>{notify.topic}</code></li>
        </ol>
      )}
    </div>
  );
}

export default function Games({ user }) {
  const [games, setGames] = useState([]);
  const [title, setTitle] = useState('');
  const [when, setWhen] = useState('');
  const [maxPlayers, setMaxPlayers] = useState('');
  const [showCancelled, setShowCancelled] = useState(false);
  const [posting, setPosting] = useState(false);
  const [err, setErr] = useState('');
  const esRef = useRef(null);
  const [notify, setNotify] = useState(null);
  useEffect(() => { api('/api/games').then((d) => setNotify(d.notify || null)).catch(() => {}); }, []);

  useEffect(() => {
    const es = new EventSource(SSE_BASE + '/api/games/stream', { withCredentials: true });
    es.onmessage = (e) => { try { setGames(JSON.parse(e.data).games); } catch {} };
    es.onerror = () => {};
    esRef.current = es;
    return () => es.close();
  }, []);

  const post = async (e) => {
    e.preventDefault(); setErr('');
    if (!title.trim()) return setErr('Title required');
    const body = { title, when: when.trim() || null };
    if (maxPlayers.trim()) body.max_players = parseInt(maxPlayers, 10);
    try { await api('/api/games', { method: 'POST', body }); setTitle(''); setWhen(''); setMaxPlayers(''); setPosting(false); }
    catch (e) { setErr(e.message); }
  };
  const signup = async (id, interest) => {
    try { await api(`/api/games/${id}/signup`, { method: 'POST', body: { interest } }); }
    catch (e) { setErr(e.message); }
  };
  const leave = async (id) => { try { await api(`/api/games/${id}/signup`, { method: 'DELETE' }); } catch (e) { setErr(e.message); } };
  const setStatus = async (id, status) => { try { await api(`/api/games/${id}/status`, { method: 'POST', body: { status } }); } catch (e) { setErr(e.message); } };

  const playing = games.filter((g) => g.status === 'playing');
  const open = games.filter((g) => g.status === 'open' || g.status === 'full');
  const played = games.filter((g) => g.status === 'played');
  const cancelled = games.filter((g) => g.status === 'cancelled');

  const whenLabel = (g) => {
    if (g.when) return g.when;
    if (g.time_box) return TB[g.time_box] || g.time_box;
    return '';
  };
  const countLabel = (g) => (g.max_players ? `${g.in_count} / ${g.max_players}` : `${g.in_count}`);

  const Card = ({ g }) => {
    const isPlayed = g.status === 'played';
    const isPlaying = g.status === 'playing';
    const full = g.full;
    const [expanded, setExpanded] = useState(false);
    if (isPlayed) {
      const count = g.in_count + g.maybe_count;
      return (
        <div className="gcard status-played" title={g.title}>
          <span className="gplayed" onClick={() => setExpanded((v) => !v)} style={{ cursor: 'pointer' }}>
            {g.title} {count > 0 && <span className="played-count">· {count} player{count === 1 ? '' : 's'}</span>}
            <span className="expand-cue">{expanded ? ' ▾' : ' ▸'}</span>
          </span>
          {expanded && (
            <div className="played-detail">
              {g.in_names?.length > 0 && <div className="names in">▶ Played: {g.in_names.join(', ')}</div>}
              {g.maybe_names?.length > 0 && <div className="names maybe">? Maybe: {g.maybe_names.join(', ')}</div>}
              {count === 0 && <div className="muted">No players recorded</div>}
            </div>
          )}
        </div>
      );
    }
    return (
      <div key={g.id} className={'gcard status-' + g.status + (isPlaying ? ' nowplaying' : '') + (full ? ' full' : '')}>
        <div className="ghead">
          <strong>{g.title}</strong>
          {isPlaying && <span className="live">Playing now</span>}
          {whenLabel(g) && <span className="tb">{whenLabel(g)}</span>}
          {g.posted_at && <span className="posted">· {fmtTime(g.posted_at)}</span>}
          {g.location && <span className="loc">@ {g.location}</span>}
        </div>
        {g.description && <div className="gdesc">{g.description}</div>}
        <div className="gsign">
          <span className="in">In: {countLabel(g)}{full && ' (full)'}</span>
          <span className="maybe">Maybe: {g.maybe_count}</span>
        </div>
        {g.in_names?.length > 0 && <div className="names in">▶ {g.in_names.join(', ')}</div>}
        {g.maybe_names?.length > 0 && <div className="names maybe">? {g.maybe_names.join(', ')}</div>}
        <div className="gacts">
          {g.my_interest === 'in' ? (
            <>
              <button onClick={() => signup(g.id, 'maybe')}>Maybe</button>
              <button onClick={() => leave(g.id)}>Leave</button>
            </>
          ) : g.my_interest === 'maybe' ? (
            <>
              <button onClick={() => signup(g.id, 'in')}>I'm in!</button>
              <button onClick={() => leave(g.id)}>Leave</button>
            </>
          ) : (
            <>
              <button onClick={() => signup(g.id, 'in')} disabled={full}>I'm in!</button>
              <button onClick={() => signup(g.id, 'maybe')}>Maybe</button>
            </>
          )}
          {(user.role === 'admin' || g.proposed_by === user.id) && (
            <>
              {!isPlaying && <button className="start" onClick={() => setStatus(g.id, 'playing')}>Start</button>}
              <button onClick={() => setStatus(g.id, 'played')}>Played</button>
              <button className="secondary" onClick={() => setStatus(g.id, 'cancelled')}>Cancel game</button>
            </>
          )}
        </div>
      </div>
    );
  };

  return (
    <div>
      <div className="row between">
        <h2>Game board</h2>
        {!posting && <button onClick={() => setPosting(true)}>Post a game</button>}
      </div>
      {posting && (
        <form className="card" onSubmit={post}>
          <label>Game<input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Wingspan" /></label>
          <label>When <span className="muted small">(optional)</span><input value={when} onChange={(e) => setWhen(e.target.value)} placeholder="after dinner, 8pm, ASAP" /></label>
          <label>Max players <span className="muted small">(optional)</span><input type="number" min="1" inputMode="numeric" value={maxPlayers} onChange={(e) => setMaxPlayers(e.target.value)} style={{ maxWidth: '9rem' }} /></label>
          <p className="muted small">You're added as a player when you post. The board updates for everyone right away.</p>
          <div className="btnrow">
            <button type="submit">Post game</button>
            <button type="button" className="secondary" onClick={() => setPosting(false)}>Cancel</button>
          </div>
        </form>
      )}
      {err && <p className="err">{err}</p>}
      <NotifyCard notify={notify} />

      {playing.length > 0 && (
        <div className="section now"><h3>Playing now</h3><div className="games">{playing.map((g) => <Card key={g.id} g={g} />)}</div></div>
      )}
      <div className="section"><h3>On deck</h3><div className="games">
        {open.map((g) => <Card key={g.id} g={g} />)}
        {open.length === 0 && <p className="muted">No games posted yet. Post one and others can join.</p>}
      </div></div>
      {played.length > 0 && (<div className="section done"><h3>Played</h3><div className="games played">{played.map((g) => <Card key={g.id} g={g} />)}</div></div>)}
      {cancelled.length > 0 && (
        <div className="section cancelled-section">
          <button className="collapse-toggle" onClick={() => setShowCancelled((v) => !v)}>
            {showCancelled ? '▾' : '▸'} Cancelled ({cancelled.length})
          </button>
          {showCancelled && <div className="games cancelled">{cancelled.map((g) => <Card key={g.id} g={g} />)}</div>}
        </div>
      )}
    </div>
  );
}
