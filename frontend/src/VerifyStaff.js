import React, { useEffect, useState } from 'react';
import API_BASE_URL from './config';

/**
 * What a guard sees after scanning the QR on the back of a card.
 *
 * NO SIGN-IN, AND NOTHING FROM THE APP
 * ------------------------------------
 * This page is rendered before App.js reaches its auth gate. It imports no
 * part of the ERP beyond the API base URL -- not the UI kit, not the API
 * client, not the theme -- for two reasons. The person opening it is
 * standing at a gate on a phone with one bar, so the page has to be small;
 * and importing the signed-in app's client here is how a public page
 * quietly acquires the ability to call authenticated endpoints.
 *
 * It shows a face, a name, a role, a number and one word in large type.
 * It does not show the phone number that is printed on the card.
 */

const BLUE = '#2E3192';
const NAVY = '#1B2170';
const GREEN = '#17A34A';
const RED = '#C02626';

export default function VerifyStaff({ token }) {
  const [state, setState] = useState({ loading: true });

  useEffect(() => {
    let live = true;
    fetch(`${API_BASE_URL}/api/verify-staff/${encodeURIComponent(token)}`, {
      headers: { Accept: 'application/json' },
      referrerPolicy: 'no-referrer',
      cache: 'no-store',
    })
      .then(async (r) => {
        const body = await r.json().catch(() => ({}));
        if (!live) return;
        if (r.status === 429) {
          setState({ loading: false, throttled: true, message: body.detail });
        } else {
          setState({ loading: false, data: body });
        }
      })
      .catch(() => live && setState({ loading: false, offline: true }));
    return () => { live = false; };
  }, [token]);

  const { loading, data, offline, throttled, message } = state;
  const ok = data && data.valid;

  return (
    <div style={{
      minHeight: '100vh', background: '#EEF2FB', fontFamily:
        '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif',
      display: 'flex', alignItems: 'flex-start', justifyContent: 'center',
      padding: '24px 14px',
    }}>
      <div style={{
        width: '100%', maxWidth: 420, background: '#fff', borderRadius: 16,
        overflow: 'hidden', boxShadow: '0 10px 40px rgba(20,30,80,0.16)',
      }}>
        <div style={{ background: BLUE, padding: '16px 18px', color: '#fff' }}>
          <div style={{ fontSize: 17, fontWeight: 800, letterSpacing: '0.04em' }}>
            ASTRO<span style={{ fontWeight: 900 }}>BSM</span>
          </div>
          <div style={{ fontSize: 12, opacity: 0.85 }}>
            BonneSante Medicals &middot; staff identification
          </div>
        </div>

        <div style={{ padding: 20 }}>
          {loading && <p style={{ color: '#64748B' }}>Checking this card&hellip;</p>}

          {offline && (
            <Verdict tone={RED} word="NO ANSWER" note={
              'This phone could not reach Bonnesante to check the card. '
              + 'Try again when you have a signal. Do not treat this as a '
              + 'pass or a fail.'
            } />
          )}

          {throttled && (
            <Verdict tone={RED} word="TOO MANY CHECKS" note={message
              || 'Wait a minute and scan again.'} />
          )}

          {data && !data.found && (
            <Verdict tone={RED} word="NOT VALID" note={data.message} />
          )}

          {data && data.found && (
            <>
              <Verdict
                tone={ok ? GREEN : RED}
                word={ok ? 'VALID' : 'NOT VALID'}
                note={data.message}
              />
              <div style={{ display: 'flex', gap: 16, marginTop: 18 }}>
                {data.has_photo && (
                  <img
                    alt=""
                    src={`${API_BASE_URL}/api/verify-staff/${encodeURIComponent(token)}/photo`}
                    style={{
                      width: 108, height: 144, objectFit: 'cover',
                      borderRadius: 10, border: `2px solid ${BLUE}`,
                      filter: ok ? 'none' : 'grayscale(1)',
                    }}
                  />
                )}
                <div style={{ flex: 1, minWidth: 0 }}>
                  <Field label="Name" value={data.full_name} strong />
                  <Field label="Role" value={data.role_label} />
                  <Field label="Staff ID" value={data.staff_no} mono />
                  <Field label="Department" value={data.band} />
                  <Field label="Valid until" value={fmt(data.expires_on)} />
                </div>
              </div>
              <p style={{
                marginTop: 18, fontSize: 12, color: '#64748B', lineHeight: 1.6,
                borderTop: '1px solid #E2E8F0', paddingTop: 12,
              }}>
                Check that the face above matches the person in front of you
                and that the Staff ID matches the card. Bonnesante staff never
                ask for payment to a personal account.
              </p>
            </>
          )}
        </div>

        <div style={{
          background: NAVY, color: '#fff', textAlign: 'center',
          padding: '10px 12px', fontSize: 12, fontWeight: 600,
        }}>
          www.bonnesantemedicals.com
        </div>
      </div>
    </div>
  );
}

function Verdict({ tone, word, note }) {
  return (
    <div style={{
      background: tone, color: '#fff', borderRadius: 12, padding: '14px 16px',
    }}>
      <div style={{ fontSize: 26, fontWeight: 900, letterSpacing: '0.04em' }}>{word}</div>
      <div style={{ fontSize: 13, opacity: 0.95, marginTop: 2 }}>{note}</div>
    </div>
  );
}

function Field({ label, value, strong, mono }) {
  if (!value) return null;
  return (
    <div style={{ marginBottom: 8 }}>
      <div style={{
        fontSize: 10.5, textTransform: 'uppercase', letterSpacing: '0.07em',
        color: '#8A93AD', fontWeight: 700,
      }}>{label}</div>
      <div style={{
        fontSize: strong ? 17 : 14, fontWeight: strong ? 800 : 600,
        color: '#16205C', wordBreak: 'break-word',
        fontFamily: mono ? 'ui-monospace, SFMono-Regular, Menlo, monospace' : 'inherit',
      }}>{value}</div>
    </div>
  );
}

function fmt(iso) {
  if (!iso) return '';
  const d = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });
}
