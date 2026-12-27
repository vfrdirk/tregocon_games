import React, { useEffect, useId, useRef, useState } from 'react';
import { api } from './api.js';

// Game title box with BoardGameGeek suggestions. Any text is allowed: if the
// list is empty or the lookup fails, it is just a text box.
export default function GameTitleInput({ value, onChange, onPick }) {
  const id = useId();
  const [games, setGames] = useState([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const settled = useRef(''); // the text last picked or dismissed: don't suggest for it again

  useEffect(() => {
    const q = value.trim();
    if (q.length < 2 || q === settled.current) { setGames([]); setOpen(false); return undefined; }
    let stale = false;
    const t = setTimeout(async () => {
      let found = [];
      try { found = (await api(`/api/bgg/search?q=${encodeURIComponent(q)}`)).games; } catch { /* plain text box */ }
      if (stale) return;
      setGames(found); setActive(-1); setOpen(found.length > 0);
    }, 150);
    return () => { stale = true; clearTimeout(t); };
  }, [value]);

  const pick = (g) => { settled.current = g.name.trim(); setOpen(false); onPick(g); };
  const onKeyDown = (e) => {
    if (!open) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const step = e.key === 'ArrowDown' ? 1 : -1;
      setActive((a) => (a < 0 && step < 0 ? games.length - 1 : (a + step + games.length) % games.length));
    } else if (e.key === 'Enter' && active >= 0) {
      e.preventDefault(); pick(games[active]);
    } else if (e.key === 'Escape') {
      e.preventDefault(); settled.current = value.trim(); setOpen(false);
    }
  };

  return (
    <div className="suggest">
      <label htmlFor={id}>Game</label>
      <input id={id} value={value} onChange={(e) => onChange(e.target.value)} onKeyDown={onKeyDown}
        onFocus={() => { if (games.length && value.trim() !== settled.current) setOpen(true); }} onBlur={() => setOpen(false)}
        placeholder="Wingspan" autoComplete="off" role="combobox" aria-autocomplete="list" aria-expanded={open}
        aria-controls={`${id}-list`} aria-activedescendant={open && active >= 0 ? `${id}-${active}` : undefined} />
      {open && (
        <ul id={`${id}-list`} role="listbox" aria-label="Matching games">
          {games.map((g, i) => (
            // mousedown would blur the box and close the list before the click lands
            <li key={g.id} id={`${id}-${i}`} role="option" aria-selected={i === active} className={i === active ? 'active' : ''}
              onMouseDown={(e) => e.preventDefault()} onClick={() => pick(g)}>
              {g.name} {g.year && <span className="muted small">{g.year}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
