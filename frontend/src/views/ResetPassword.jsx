import React, { useState } from 'react';
import { api } from '../api.js';

// Opened from the emailed link: https://play.tregocon.games/?reset=<token>
export default function ResetPassword({ token, onDone }) {
  const [pw, setPw] = useState('');
  const [pw2, setPw2] = useState('');
  const [err, setErr] = useState('');
  const [done, setDone] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setErr('');
    if (pw.length < 8) return setErr('Use at least 8 characters');
    if (pw !== pw2) return setErr("The two passwords don't match");
    try { await api('/api/auth/reset/confirm', { method: 'POST', body: { token, new_password: pw } }); setDone(true); }
    catch (e) { setErr(e.message); }
  };

  return (
    <form className="card" onSubmit={submit}>
      <h2>Choose a new password</h2>
      {done ? (
        <>
          <p className="ok">Password updated. You've been logged out everywhere, so log in with the new one.</p>
          <button type="button" onClick={onDone}>Go to log in</button>
        </>
      ) : (
        <>
          <input type="password" autoComplete="new-password" placeholder="new password (8+ characters)" value={pw} onChange={(e) => setPw(e.target.value)} />
          <input type="password" autoComplete="new-password" placeholder="new password again" value={pw2} onChange={(e) => setPw2(e.target.value)} />
          <button type="submit">Set password</button>
        </>
      )}
      {err && <p className="err">{err}</p>}
    </form>
  );
}
