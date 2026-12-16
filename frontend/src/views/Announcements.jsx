import React, { useEffect, useState } from 'react';
import { api } from '../api.js';

export default function Announcements({ user }) {
  const isAdmin = user?.role === 'admin';
  const [list, setList] = useState([]);
  const [body, setBody] = useState('');
  const [err, setErr] = useState('');

  const load = async () => { try { setList((await api('/api/announcements')).announcements); } catch (e) { setErr(e.message); } };
  useEffect(() => { load(); }, []);

  const post = async (e) => {
    e.preventDefault();
    try { await api('/api/announcements', { method: 'POST', body: { body } }); setBody(''); await load(); }
    catch (e) { setErr(e.message); }
  };

  return (
    <div>
      <h2>Announcements</h2>
      <div className="card">
        {list.map((a) => (
          <div key={a.id} className="ann">
            <div>{a.body}</div>
            <div className="muted ann-meta">
              {a.organizer && <span className="badge">Organizer</span>} {a.author || ''}
              {a.created_at ? ` · ${new Date(a.created_at + (a.created_at.endsWith('Z') ? '' : 'Z')).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}` : ''}
            </div>
          </div>
        ))}
        {list.length === 0 && <p className="muted">Nothing posted yet.</p>}
      </div>
      {isAdmin && (
        <form className="card" onSubmit={post}>
          <textarea placeholder="Post an announcement (organizers only)" value={body} onChange={(e) => setBody(e.target.value)} />
          <button type="submit">Post</button>
        </form>
      )}
      {err && <p className="err">{err}</p>}
    </div>
  );
}
