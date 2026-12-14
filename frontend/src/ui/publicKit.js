import React from 'react';
import API_BASE_URL from '../config';

/**
 * The small shell the token-credentialed public pages share.
 *
 * WHY THIS IS NOT ui/kit.js
 * -------------------------
 * ui/kit.js is for the signed-in ERP. These pages are rendered BEFORE
 * App.js reaches its auth gate, by people who have no account: a candidate
 * on a phone, a new employee reading a handbook. Two reasons they get their
 * own shell rather than the app's:
 *
 *   1. Weight. The ERP's kit pulls in the theme and the icon set for a page
 *      that needs a heading and a box.
 *   2. Reach. The signed-in kit sits next to utils/api's authedFetch. A
 *      public page that imports from there is one careless line away from
 *      being able to call an authenticated endpoint. Nothing here can: the
 *      fetches below send no Authorization header and read no token from
 *      storage, and there is no code path that adds one.
 *
 * The token in the URL is the whole credential, so every request is sent
 * with no-store and no referrer -- a referrer header would hand the token
 * to any third party the page ever links to.
 */

export const FEE_LINE = (
  'Bonnesante Medicals does not charge any fee at any stage of recruitment. '
  + 'If anybody asks you for money in connection with this, it is not from us.'
);

const SAFE = {
  headers: { Accept: 'application/json' },
  cache: 'no-store',
  referrerPolicy: 'no-referrer',
  credentials: 'omit',
};

// FastAPI sends a 422 as `detail: [{loc, msg, type}, ...]`. Interpolated
// straight into a string that reads "[object Object]" -- which tells the
// person nothing and tells us nothing either when they report it. So the
// list is turned into the sentences it actually contains.
function readDetail(detail) {
  if (!detail) return '';
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const lines = detail.map((d) => {
      if (typeof d === 'string') return d;
      const field = Array.isArray(d.loc)
        ? d.loc.filter((p) => p !== 'body').join(' ')
        : '';
      return field ? `${field}: ${d.msg || ''}`.trim() : (d.msg || '');
    }).filter(Boolean);
    return lines.join(' ');
  }
  if (typeof detail === 'object') return detail.msg || '';
  return String(detail);
}

async function unwrap(res) {
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(
      readDetail(body.detail) || body.message
      || `Something went wrong (${res.status}).`);
    err.status = res.status;
    throw err;
  }
  return body;
}

export function publicGet(path) {
  return fetch(`${API_BASE_URL}/api${path}`, SAFE).then(unwrap);
}

export function publicPost(path, payload) {
  return fetch(`${API_BASE_URL}/api${path}`, {
    ...SAFE,
    method: 'POST',
    headers: { ...SAFE.headers, 'Content-Type': 'application/json' },
    body: JSON.stringify(payload === undefined ? {} : payload),
  }).then(unwrap);
}

// A file, as multipart. Content-Type is deliberately NOT set: the browser
// has to write it itself, because only the browser knows the boundary it
// generated. Setting it by hand is the classic way an upload arrives at the
// server as an unparseable body.
export function publicUpload(path, file, field = 'file') {
  const form = new FormData();
  form.append(field, file, file.name || 'upload');
  return fetch(`${API_BASE_URL}/api${path}`, {
    ...SAFE,
    method: 'POST',
    body: form,
  }).then(unwrap);
}

const FAMILY = '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';

export function PublicShell({ title, subtitle, children, wide }) {
  return (
    <div style={{
      minHeight: '100vh', background: '#EEF2FB', fontFamily: FAMILY,
      padding: '20px 12px 56px',
    }}>
      <div style={{
        width: '100%', maxWidth: wide ? 820 : 620, margin: '0 auto',
        background: '#fff', borderRadius: 16, overflow: 'hidden',
        boxShadow: '0 10px 40px rgba(20,30,80,0.14)',
      }}>
        <div style={{ background: '#2E3192', padding: '15px 20px', color: '#fff' }}>
          <div style={{ fontSize: 17, fontWeight: 800, letterSpacing: '0.04em' }}>
            ASTRO<span style={{ fontWeight: 900 }}>BSM</span>
          </div>
          <div style={{ fontSize: 12, opacity: 0.85 }}>
            BonneSante Medicals &middot; Enugu, Nigeria
          </div>
        </div>
        <div style={{ padding: '20px' }}>
          {title && (
            <h1 style={{
              margin: '0 0 2px', fontSize: 21, color: '#1B2170',
              lineHeight: 1.25,
            }}>
              {title}
            </h1>
          )}
          {subtitle && (
            <div style={{ fontSize: 14, color: '#64748B', marginBottom: 14 }}>
              {subtitle}
            </div>
          )}
          {children}
        </div>
      </div>
      <div style={{
        textAlign: 'center', fontSize: 12, color: '#64748B', marginTop: 14,
      }}>
        www.bonnesantemedicals.com
      </div>
    </div>
  );
}

const TONES = {
  info: ['#EFF4FE', '#1F4E9E', '#1E3A5F'],
  success: ['#ECFDF5', '#16A34A', '#065F46'],
  warning: ['#FFFBEB', '#F59E0B', '#78350F'],
  danger: ['#FEF2F2', '#DC2626', '#7F1D1D'],
};

export function Notice({ tone = 'info', children, style }) {
  const [bg, bd, fg] = TONES[tone] || TONES.info;
  return (
    <div style={{
      background: bg, borderLeft: `4px solid ${bd}`, color: fg,
      borderRadius: 8, padding: '11px 14px', fontSize: 13.5,
      lineHeight: 1.5, margin: '0 0 14px', ...style,
    }}>
      {children}
    </div>
  );
}

export function Field({ label, required, hint, children }) {
  return (
    <label style={{ display: 'block', marginBottom: 13 }}>
      <span style={{
        display: 'block', fontSize: 12.5, fontWeight: 700, color: '#334155',
        marginBottom: 5,
      }}>
        {label}
        {required && <span style={{ color: '#DC2626' }}> *</span>}
      </span>
      {children}
      {hint && (
        <span style={{ display: 'block', fontSize: 12, color: '#64748B', marginTop: 4 }}>
          {hint}
        </span>
      )}
    </label>
  );
}

export function Pill({ children, tone = 'info' }) {
  const [bg, , fg] = TONES[tone] || TONES.info;
  return (
    <span style={{
      background: bg, color: fg, borderRadius: 999, padding: '3px 10px',
      fontSize: 12, fontWeight: 700, display: 'inline-block',
    }}>
      {children}
    </span>
  );
}

export function PrimaryButton({ children, onClick, disabled, style }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} style={{
      background: '#2E3192', color: '#fff', border: 'none', borderRadius: 8,
      padding: '11px 18px', fontSize: 14.5, fontWeight: 700,
      fontFamily: 'inherit', cursor: disabled ? 'not-allowed' : 'pointer',
      opacity: disabled ? 0.55 : 1, ...style,
    }}>
      {children}
    </button>
  );
}

export function SecondaryButton({ children, onClick, disabled, style }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} style={{
      background: '#fff', color: '#1B2170', border: '1px solid #2E3192',
      borderRadius: 8, padding: '11px 18px', fontSize: 14.5, fontWeight: 700,
      fontFamily: 'inherit', cursor: disabled ? 'not-allowed' : 'pointer',
      opacity: disabled ? 0.55 : 1, ...style,
    }}>
      {children}
    </button>
  );
}
