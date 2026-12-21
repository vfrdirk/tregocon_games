import React, { useEffect, useState, useCallback } from 'react';
import { api } from './api.js';
import Login from './views/Login.jsx';
import Register from './views/Register.jsx';
import Lodging from './views/Lodging.jsx';
import Meals from './views/Meals.jsx';
import Games from './views/Games.jsx';
import Announcements from './views/Announcements.jsx';
import Photos from './views/Photos.jsx';
import Admin from './views/Admin.jsx';
import Privacy from './views/Privacy.jsx';
import Account from './views/Account.jsx';
import ResetPassword from './views/ResetPassword.jsx';
import { Meeple, Bed, Plate, Die, Camera, Menu } from './icons.jsx';

function fmtDate(iso) {
  if (!iso) return null;
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
}

function EventBanner({ ev, state }) {
  const start = fmtDate(ev.event_start);
  const end = fmtDate(ev.event_end);
  const regOpen = fmtDate(ev.opens_at);
  const regClose = fmtDate(ev.closes_at);
  return (
    <div className="event-banner">
      <Meeple className="mark" style={{ color: 'var(--brass)' }} />
      <h2>{ev.name}</h2>
      {ev.resort_name && <p className="resort">{ev.resort_name}</p>}
      {start && end && <p className="dates">📅 {start} – {end}</p>}
      {state === 'open' && <p className="open">Registration is open{regClose ? ` until ${regClose}` : ''}.</p>}
      {state === 'before' && regOpen && <p className="soon">Registration opens {regOpen}.</p>}
      {state === 'closed' && <p className="closed">Registration is closed.</p>}
      {state === 'no_event' && <p className="soon">No event scheduled yet.</p>}
    </div>
  );
}

export default function App() {
  const [user, setUser] = useState(null);
  const [status, setStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  // A link like https://play.tregocon.games/#games (from a game alert) opens that tab.
  const startView = () => { const h = window.location.hash.slice(1); return ['lodging', 'meals', 'games', 'photos'].includes(h) ? h : 'lodging'; };
  const [view, setView] = useState(startView);
  const [showRegister, setShowRegister] = useState(false);
  const [resetToken, setResetToken] = useState(() => new URLSearchParams(window.location.search).get('reset'));
  const clearReset = () => { window.history.replaceState(null, '', window.location.pathname); setResetToken(null); };

  const refreshMe = useCallback(async () => {
    try {
      const me = await api('/api/auth/me');
      setUser(me);
      setView(startView());
    } catch {
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  const loadStatus = useCallback(async () => {
    try { setStatus(await api('/api/event/status')); } catch { setStatus(null); }
  }, []);

  useEffect(() => { refreshMe(); loadStatus(); }, [refreshMe, loadStatus]);

  const logout = async () => { await api('/api/auth/logout', { method: 'POST' }); setUser(null); setView('lodging'); };

  if (loading) return <div className="center">Loading…</div>;

  if (resetToken) {
    return (
      <div className="authwrap">
        <ResetPassword token={resetToken} onDone={() => { clearReset(); setUser(null); }} />
      </div>
    );
  }

  if (!user) {
    return (
      <div className="authwrap">
        {status && status.event && <EventBanner ev={status.event} state={status.state} />}
        {view === 'privacy' && <Privacy />}
        {view !== 'privacy' && !showRegister && (
          <>
            <Login onLogin={refreshMe} />
            <p className="muted" style={{ textAlign: 'center' }}>New here? <a href="#" onClick={(e) => { e.preventDefault(); setShowRegister(true); }}>Request an account</a></p>
          </>
        )}
        {view !== 'privacy' && showRegister && (
          <>
            <Register />
            <p className="muted" style={{ textAlign: 'center' }}>Already have an account? <a href="#" onClick={(e) => { e.preventDefault(); setShowRegister(false); }}>Log in</a></p>
          </>
        )}
        <p className="legal">
          <a href="#" onClick={(e) => { e.preventDefault(); setView(view === 'privacy' ? 'lodging' : 'privacy'); }}>
            {view === 'privacy' ? 'Back to log in' : 'Privacy policy'}
          </a>
        </p>
      </div>
    );
  }

  const tabs = [
    { id: 'lodging', label: 'Lodging', icon: <Bed /> },
    { id: 'meals', label: 'Meals', icon: <Plate /> },
    { id: 'games', label: 'Games', icon: <Die /> },
    { id: 'photos', label: 'Photos', icon: <Camera /> },
    { id: 'more', label: 'More', icon: <Menu /> },
  ];
  const moreViews = ['more', 'announcements', 'account', 'dashboard', 'privacy'];
  const go = (v) => { setView(v); window.scrollTo(0, 0); };

  return (
    <div className="app">
      <header className="topbar">
        <h1 className="brand"><Meeple />TregoCon</h1>
        <span className="page-title" aria-hidden="true" />
        <button className="who-name" onClick={() => go('account')} aria-label="Your account">{user.display_name}</button>
      </header>
      <nav className="tabbar" aria-label="Sections">
        {tabs.map((t) => {
          const active = t.id === 'more' ? moreViews.includes(view) : view === t.id;
          return (
            <button key={t.id} className={active ? 'active' : ''} aria-current={active ? 'page' : undefined} onClick={() => go(t.id)}>
              {t.icon}
              <span className="tab-label">{t.label}</span>
            </button>
          );
        })}
      </nav>
      <main>
        {view === 'lodging' && <Lodging />}
        {view === 'meals' && <Meals user={user} />}
        {view === 'games' && <Games user={user} />}
        {view === 'photos' && <Photos user={user} />}
        {view === 'announcements' && <Announcements user={user} />}
        {view === 'dashboard' && <Admin user={user} />}
        {view === 'account' && <Account onLogin={refreshMe} />}
        {view === 'privacy' && <Privacy />}
        {view === 'more' && (
          <div className="card menu">
            <button onClick={() => go('announcements')}>Announcements</button>
            {user.role === 'admin' && <button onClick={() => go('dashboard')}>Admin</button>}
            <button onClick={() => go('account')}>Your account</button>
            <button onClick={() => go('privacy')}>Privacy policy</button>
            <button className="secondary" onClick={logout}>Log out</button>
          </div>
        )}
      </main>
    </div>
  );
}
