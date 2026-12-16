import React, { useState } from 'react';
import { api } from '../api.js';

export default function Login({ onLogin }) {
  const [email, setEmail] = useState('');
  const [pw, setPw] = useState('');
  const [err, setErr] = useState('');
  const [forgot, setForgot] = useState(false);
  const [sent, setSent] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setErr('');
    try { await api('/api/auth/login', { method: 'POST', body: { email, password: pw } }); await onLogin(); }
    catch (e) { setErr(e.message); }
  };
  const requestReset = async (e) => {
    e.preventDefault();
    setErr('');
    try { await api('/api/auth/reset/request', { method: 'POST', body: { email } }); setSent(true); }
    catch (e) { setErr(e.message); }
  };

  if (forgot) {
    return (
      <form className="card" onSubmit={requestReset}>
        <h2>Reset your password</h2>
        {sent ? (
          <p className="ok">If that email has an account, a reset link is on its way. It works for 1 hour. Check spam if it doesn't arrive in a few minutes.</p>
        ) : (
          <>
            <p className="muted">Enter your account's email and we'll send you a link to set a new password.</p>
            <input type="email" autoComplete="email" placeholder="email" value={email} onChange={(e) => setEmail(e.target.value)} />
            <button type="submit">Send reset link</button>
          </>
        )}
        {err && <p className="err">{err}</p>}
        <p className="muted"><a href="#" onClick={(e) => { e.preventDefault(); setForgot(false); setSent(false); }}>Back to log in</a></p>
      </form>
    );
  }

  return (
    <form className="card" onSubmit={submit}>
      <h2>Log in</h2>
      <input type="email" autoComplete="email" placeholder="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      <input type="password" autoComplete="current-password" placeholder="password" value={pw} onChange={(e) => setPw(e.target.value)} />
      <button type="submit">Log in</button>
      {err && <p className="err">{err}</p>}
      <p className="muted"><a href="#" onClick={(e) => { e.preventDefault(); setErr(''); setForgot(true); }}>Forgot password?</a></p>
    </form>
  );
}
