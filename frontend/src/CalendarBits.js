/**
 * Shared pieces of the Company Calendar.
 *
 * WHY THIS FILE EXISTS
 * ====================
 * Calendar.js draws the year, month, week and list. CalendarLog.js records
 * what happened. Both need the same date formatting, the same category
 * colours and the same status chip, and the two screens sit next to each
 * other on the page -- so a second copy of any of it would be visible as a
 * disagreement the first time one copy changed.
 *
 * The dependency runs one way: Calendar.js and CalendarLog.js both import
 * from here, and this file imports from neither.
 */
import React from 'react';
import { Chip } from './ui/kit';
import { color, font, radius } from './ui/theme';

export const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December'];
export const DOW = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

// A colour per category. Academic and Outreach are given the two most
// distinct accents on purpose: they are the only events that bring outsiders
// in or take staff off site, so they must be findable at a glance in the
// year view where every event is a 6px dot.
export const CATEGORY_COLOUR = {
  Governance: '#0B1F4A',
  Quality: '#0E7490',
  Inventory: '#92400E',
  Training: '#6D28D9',
  Sales: '#15803D',
  Marketing: '#BE185D',
  Logistics: '#1F4E9E',
  Finance: '#115E59',
  People: '#7C2D12',
  Safety: '#B91C1C',
  Customers: '#A16207',
  Facility: '#44403C',
  Academic: '#C2410C',
  Outreach: '#059669',
  Planning: '#64748B',
};
export const categoryColour = (c) => CATEGORY_COLOUR[c] || color.textMuted;

export const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

export const parse = (s) => {
  if (!s) return null;
  const [y, m, d] = String(s).slice(0, 10).split('-').map(Number);
  return new Date(y, m - 1, d);
};

export const pretty = (s) => {
  const d = parse(s);
  if (!d) return '';
  return `${DOW[(d.getDay() + 6) % 7]} ${d.getDate()} ${MONTHS[d.getMonth()].slice(0, 3)} ${d.getFullYear()}`;
};

export const hhmm = (t) => (t ? String(t).slice(0, 5) : '');
export const timeRange = (a, b) => (a ? `${hhmm(a)}${b ? `-${hhmm(b)}` : ''}` : 'All day');

// Monday-first, which is how a Nigerian working week is read and how the
// seed's own weekday column is written.
export const mondayOf = (d) => {
  const out = new Date(d);
  out.setDate(out.getDate() - ((out.getDay() + 6) % 7));
  return out;
};

// An outcome is stored as held_as_planned and read as "held as planned".
export const sentence = (s) => String(s || '').replace(/_/g, ' ');

export const selectStyle = {
  padding: '7px 10px', border: `1px solid ${color.border}`, borderRadius: radius.sm,
  fontSize: 12.5, fontFamily: font.family, color: color.text, background: color.card,
};

export const inputStyle = {
  ...selectStyle, width: '100%', boxSizing: 'border-box',
};

export const linkStyle = {
  border: 'none', background: 'none', padding: 0, cursor: 'pointer',
  color: color.medical, fontSize: 12, fontFamily: font.family, textDecoration: 'underline',
};

export function Field({ label, children }) {
  return (
    <div style={{ display: 'flex', gap: 10 }}>
      <span style={{ minWidth: 112, color: color.textMuted, fontSize: 11.5, textTransform: 'uppercase', letterSpacing: '0.03em', paddingTop: 2 }}>{label}</span>
      <span style={{ flex: 1, color: color.text }}>{children}</span>
    </div>
  );
}

export function StatusChip({ e }) {
  const tone = { scheduled: 'info', held: 'success', moved: 'warning', cancelled: 'danger', overdue_log: 'danger' }[e.status] || 'neutral';
  return <Chip tone={tone}>{e.status === 'overdue_log' ? 'log overdue' : e.status}</Chip>;
}
