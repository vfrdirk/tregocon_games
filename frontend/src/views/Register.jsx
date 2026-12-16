import React, { useState } from 'react';
import { api } from '../api.js';

export default function Register() {
  const [form, setForm] = useState({ email: '', display_name: '', password: '', phone: '' });
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const submit = async (e) => {
    e.preventDefault();
    setErr(''); setMsg('');
    try {
      const r = await api('/api/auth/register', { method: 'POST', body: form });
      setMsg(r.message);
    } catch (e) { setErr(e.message); }
  };
  return (
    <form className="card" onSubmit={submit}>
      <h2>Request account</h2>
      <label>Your name, as the group knows you<input autoComplete="nickname" value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} /></label>
      <label>Email<input type="email" autoComplete="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></label>
      <label>Phone <span className="muted small">(optional, organizers only)</span><input type="tel" autoComplete="tel" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} /></label>
      <label>Password <span className="muted small">(8 or more characters)</span><input type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
      <p className="consent">We'll email you about your account and bookings only. Your phone number is only for organizers to reach you at the event. We never text it or share it. See the Privacy Policy below.</p>
      <button type="submit">Request account</button>
      {msg && <p className="ok">{msg}</p>}
      {err && <p className="err">{err}</p>}
    </form>
  );
}
