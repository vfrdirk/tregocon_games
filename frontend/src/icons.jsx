import React from 'react';

// Simple line icons drawn for this site (consistent on every phone, unlike emoji).
const S = { fill: 'none', stroke: 'currentColor', strokeWidth: 1.9, strokeLinecap: 'round', strokeLinejoin: 'round' };

export const Meeple = (props) => (
  <svg viewBox="0 0 64 64" aria-hidden="true" {...props}>
    <circle cx="32" cy="16" r="8" fill="currentColor" />
    <path fill="currentColor" stroke="currentColor" strokeWidth="2" strokeLinejoin="round"
      d="M26 24 L13 28 Q8 30 9.5 34.5 Q11 38.5 16 37.5 L22 36.5 L15 54 Q14 57 17 57 L27 57 L32 48 L37 57 L47 57 Q50 57 49 54 L42 36.5 L48 37.5 Q53 38.5 54.5 34.5 Q56 30 51 28 L38 24 Z" />
  </svg>
);
export const Bed = () => (
  <svg viewBox="0 0 24 24" aria-hidden="true" {...S}><path d="M3 18V7" /><path d="M3 14h18v4" /><path d="M21 14v-2a3 3 0 0 0-3-3h-7v5" /><circle cx="7" cy="11" r="2" /></svg>
);
export const Plate = () => (
  <svg viewBox="0 0 24 24" aria-hidden="true" {...S}><circle cx="12" cy="12" r="6" /><path d="M3 4v6a2 2 0 0 0 2 2v8" /><path d="M5 4v4" /><path d="M21 4c-1.5 1-2 3-2 5s1 3 2 3v8" /></svg>
);
export const Die = () => (
  <svg viewBox="0 0 24 24" aria-hidden="true" {...S}><rect x="4" y="4" width="16" height="16" rx="3" />
    <circle cx="9" cy="9" r="1.2" fill="currentColor" /><circle cx="15" cy="15" r="1.2" fill="currentColor" /><circle cx="15" cy="9" r="1.2" fill="currentColor" /><circle cx="9" cy="15" r="1.2" fill="currentColor" /></svg>
);
export const Camera = () => (
  <svg viewBox="0 0 24 24" aria-hidden="true" {...S}><path d="M4 8h3l2-3h6l2 3h3v11H4z" /><circle cx="12" cy="13" r="3.5" /></svg>
);
export const Menu = () => (
  <svg viewBox="0 0 24 24" aria-hidden="true" {...S}><path d="M4 7h16" /><path d="M4 12h16" /><path d="M4 17h16" /></svg>
);
