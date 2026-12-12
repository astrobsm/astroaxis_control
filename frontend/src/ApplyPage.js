import React, { useEffect, useMemo, useState } from 'react';
import { PublicShell, Field, Notice, FEE_LINE, publicGet, publicPost } from './ui/publicKit';

/**
 * The advert, and the form -- /apply/<token>.
 *
 * WHO IS ON THIS PAGE
 * -------------------
 * Somebody who saw a WhatsApp message. They have no account here and never
 * will unless they are hired. So: rendered before App.js reaches its auth
 * gate, no part of the ERP imported beyond the API base URL, and no login
 * screen anywhere on the path.
 *
 * THE ONE THING THIS PAGE MUST NOT LOSE
 * -------------------------------------
 * On success the server returns the candidate's own link ONCE. It is not
 * recoverable -- only a fingerprint of it is stored. That link is how they
 * sit a test, read the outcome and accept an offer, so the confirmation
 * screen is built around it: large, copyable, with a plain instruction to
 * save it. If a candidate closes this tab without copying it, somebody at
 * the office has to reissue, which invalidates the old one.
 *
 * The fee notice is on the advert AND on the confirmation, because the
 * people most likely to be asked for money are the ones most likely to
 * have been sent the link by somebody they trust.
 *
 * SEVERAL POSITIONS, ONE LINK
 * ---------------------------
 * An advert may cover more than one position, and positions can be added to
 * it after the link has gone out -- that is deliberate, because reissuing a
 * link destroys the copy already in somebody's phone. So this page reads
 * `positions_offered` from the server rather than assuming one job: with
 * one position it asks nothing, and with several it asks which, as a
 * REQUIRED choice with no pre-selected option.
 *
 * It is required and unselected on purpose. The answer decides which
 * thresholds the application is screened against and which written paper
 * the candidate is given, so a default would quietly assess somebody
 * against a job they never applied for.
 */

const QUALIFICATIONS = [
  ['', 'Select...'],
  ['fslc', 'First School Leaving Certificate'],
  ['ssce', 'SSCE / WAEC / NECO'],
  ['trade_test', 'Trade test'],
  ['nd', 'National Diploma (ND)'],
  ['nce', 'NCE'],
  ['hnd', 'Higher National Diploma (HND)'],
  ['bsc', "Bachelor's degree"],
  ['pgd', 'Postgraduate Diploma'],
  ['msc', "Master's degree"],
  ['phd', 'Doctorate'],
];

const NYSC = [
  ['', 'Select...'],
  ['completed', 'Completed'],
  ['serving', 'Currently serving'],
  ['exempted', 'Exempted'],
  ['not_applicable', 'Not applicable'],
];

const GENDERS = [['', 'Select...'], ['female', 'Female'], ['male', 'Male']];

export default function ApplyPage({ token }) {
  const [opening, setOpening] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [form, setForm] = useState({ has_licence: false });
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let live = true;
    publicGet(`/apply/${encodeURIComponent(token)}`)
      .then((body) => { if (live) { setOpening(body); setLoading(false); } })
      .catch((e) => { if (live) { setError(e.message); setLoading(false); } });
    return () => { live = false; };
  }, [token]);

  // What this advert actually covers. An older server, or an advert whose
  // categories predate this field, sends nothing -- then there is one
  // position and nothing to ask.
  const offered = useMemo(
    () => (Array.isArray(opening && opening.positions_offered)
      ? opening.positions_offered : []),
    [opening]);
  const mustChoose = offered.length > 1;

  const set = (key) => (event) => {
    const el = event.target;
    setForm((f) => ({
      ...f, [key]: el.type === 'checkbox' ? el.checked : el.value,
    }));
  };

  const missing = useMemo(() => {
    const out = [];
    if (!(form.full_name || '').trim()) out.push('your full name');
    if ((form.phone || '').replace(/[^0-9]/g, '').length < 10) {
      out.push('a phone number we can reach you on');
    }
    if (mustChoose && !form.staff_category) {
      out.push('the position you are applying for');
    }
    return out;
  }, [form, mustChoose]);

  const submit = async () => {
    setBusy(true);
    setError('');
    try {
      const payload = { ...form };
      // Empty strings are not the same as "not answered": the API validates
      // lengths and ranges, and "" fails a number field that was optional.
      Object.keys(payload).forEach((k) => {
        if (payload[k] === '') delete payload[k];
      });
      ['graduation_year', 'years_experience', 'expected_salary'].forEach((k) => {
        if (payload[k] !== undefined) payload[k] = Number(payload[k]);
      });
      const body = await publicPost(`/apply/${encodeURIComponent(token)}`, payload);
      setDone(body);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <PublicShell>Loading this vacancy...</PublicShell>;

  if (error && !opening) {
    return (
      <PublicShell title="This link cannot be used">
        <Notice tone="danger">{error}</Notice>
        <p style={{ color: '#475569', fontSize: 14 }}>
          If somebody sent you this link, ask them for the current one.
          Vacancies are closed once they are filled.
        </p>
      </PublicShell>
    );
  }

  if (done) {
    const link = done.link || '';
    return (
      <PublicShell title="Application received">
        <Notice tone="success">
          <strong>{done.ref}</strong> &mdash; {done.message}
        </Notice>

        <div style={{
          border: '2px solid #2E3192', borderRadius: 12, padding: 16,
          background: '#F5F7FF', marginTop: 16,
        }}>
          <div style={{ fontWeight: 800, fontSize: 15, color: '#1B2170' }}>
            Save this link. It is shown only once.
          </div>
          <div style={{
            fontFamily: 'ui-monospace, Menlo, monospace', fontSize: 13,
            wordBreak: 'break-all', background: '#fff', border: '1px solid #CBD5E1',
            borderRadius: 8, padding: '10px 12px', margin: '10px 0',
          }}>
            {link}
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button
              type="button"
              onClick={() => {
                const copy = navigator.clipboard
                  && navigator.clipboard.writeText(link);
                if (copy) copy.then(() => setCopied(true)).catch(() => setCopied(false));
                else setCopied(false);
              }}
              style={btn('#2E3192', '#fff')}
            >
              {copied ? 'Copied' : 'Copy link'}
            </button>
            <a href={link} style={{ ...btn('#fff', '#1B2170'), border: '1px solid #2E3192', textDecoration: 'none' }}>
              Open my page
            </a>
          </div>
          <div style={{ fontSize: 13, color: '#475569', marginTop: 10 }}>
            This is how you will sit any test, see the outcome and accept an
            offer. If you lose it, contact us and we will issue a new one &mdash;
            the old one stops working when we do.
          </div>
        </div>

        <Notice tone="warning" style={{ marginTop: 16 }}>{FEE_LINE}</Notice>
      </PublicShell>
    );
  }

  const o = opening || {};
  return (
    <PublicShell title={o.title} subtitle={o.category_label}>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 14 }}>
        {[['Reference', o.ref], ['Location', o.location],
          ['Type', (o.employment_type || '').replace(/_/g, ' ')],
          ['Positions', o.positions],
          ['Closes', o.closes_on]].map(([label, value]) => (
            value ? (
              <span key={label} style={{
                background: '#EEF2FB', color: '#1B2170', borderRadius: 999,
                padding: '4px 11px', fontSize: 12, fontWeight: 600,
              }}>
                {label}: {String(value).replace(/^\w/, (c) => c.toUpperCase())}
              </span>
            ) : null
          ))}
      </div>

      {['summary', 'responsibilities', 'requirements', 'remuneration'].map((key) => (
        o[key] ? (
          <section key={key} style={{ marginBottom: 14 }}>
            <h3 style={{ fontSize: 13, textTransform: 'uppercase', letterSpacing: '0.06em', color: '#64748B', margin: '0 0 6px' }}>
              {key === 'remuneration' ? 'Pay' : key}
            </h3>
            <div style={{ whiteSpace: 'pre-wrap', fontSize: 14, color: '#0F172A', lineHeight: 1.55 }}>
              {o[key]}
            </div>
          </section>
        ) : null
      ))}

      <Notice tone="warning">{o.fee_notice || FEE_LINE}</Notice>

      {mustChoose && (
        <section style={{ marginBottom: 14 }}>
          <h3 style={{ fontSize: 13, textTransform: 'uppercase', letterSpacing: '0.06em', color: '#64748B', margin: '0 0 6px' }}>
            Positions open under this advert
          </h3>
          <ul style={{ margin: 0, paddingLeft: 20, fontSize: 14, color: '#0F172A', lineHeight: 1.6 }}>
            {offered.map((p) => (
              <li key={p.staff_category}>
                {p.title || p.label}
                {p.positions > 1 ? ` -- ${p.positions} openings` : ''}
              </li>
            ))}
          </ul>
        </section>
      )}

      <h2 style={{ fontSize: 17, margin: '22px 0 4px', color: '#1B2170' }}>Apply</h2>
      <p style={{ fontSize: 13, color: '#64748B', margin: '0 0 14px' }}>
        Only your name and a phone number are required. Everything else helps
        us assess you fairly, so fill in what applies to you.
      </p>

      {error && <Notice tone="danger">{error}</Notice>}

      {mustChoose && (
        <Field label="Which position are you applying for?" required>
          <select style={input} value={form.staff_category || ''}
            onChange={set('staff_category')}>
            <option value="">Select...</option>
            {offered.map((p) => (
              <option key={p.staff_category} value={p.staff_category}>
                {p.title || p.label}
              </option>
            ))}
          </select>
          <div style={{ fontSize: 12, color: '#64748B', marginTop: 5 }}>
            Choose one. You can apply for only one position under this
            advert, and it is the one you will be assessed for.
          </div>
        </Field>
      )}

      <Field label="Full name" required>
        <input style={input} value={form.full_name || ''} onChange={set('full_name')}
          autoComplete="name" />
      </Field>
      <Row>
        <Field label="Phone number" required>
          <input style={input} value={form.phone || ''} onChange={set('phone')}
            inputMode="tel" autoComplete="tel" placeholder="08030000000" />
        </Field>
        <Field label="Email address">
          <input style={input} type="email" value={form.email || ''}
            onChange={set('email')} autoComplete="email" />
        </Field>
      </Row>
      <Row>
        <Field label="Gender">
          <select style={input} value={form.gender || ''} onChange={set('gender')}>
            {GENDERS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </Field>
        <Field label="Date of birth">
          <input style={input} type="date" value={form.date_of_birth || ''}
            onChange={set('date_of_birth')} />
        </Field>
      </Row>
      <Row>
        <Field label="State of origin">
          <input style={input} value={form.state_of_origin || ''} onChange={set('state_of_origin')} />
        </Field>
        <Field label="Address">
          <input style={input} value={form.address || ''} onChange={set('address')} />
        </Field>
      </Row>

      <Row>
        <Field label="Highest qualification">
          <select style={input} value={form.highest_qualification || ''}
            onChange={set('highest_qualification')}>
            {QUALIFICATIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </Field>
        <Field label="Course of study">
          <input style={input} value={form.course_of_study || ''} onChange={set('course_of_study')} />
        </Field>
      </Row>
      <Row>
        <Field label="Institution">
          <input style={input} value={form.institution || ''} onChange={set('institution')} />
        </Field>
        <Field label="Year of graduation">
          <input style={input} type="number" value={form.graduation_year || ''}
            onChange={set('graduation_year')} min="1950" max="2100" />
        </Field>
      </Row>
      <Row>
        <Field label="NYSC status">
          <select style={input} value={form.nysc_status || ''} onChange={set('nysc_status')}>
            {NYSC.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </Field>
        <Field label="Years of relevant experience">
          <input style={input} type="number" step="0.5" min="0" max="70"
            value={form.years_experience || ''} onChange={set('years_experience')} />
        </Field>
      </Row>
      <Row>
        <Field label="Current employer">
          <input style={input} value={form.current_employer || ''} onChange={set('current_employer')} />
        </Field>
        <Field label="Current position">
          <input style={input} value={form.current_position || ''} onChange={set('current_position')} />
        </Field>
      </Row>
      <Row>
        <Field label="Salary expectation (per month, naira)">
          <input style={input} type="number" min="0" value={form.expected_salary || ''}
            onChange={set('expected_salary')} />
        </Field>
        <Field label="Who told you about this role?">
          <input style={input} value={form.referred_by || ''} onChange={set('referred_by')} />
        </Field>
      </Row>

      <Field label="Do you hold a valid driver's licence?">
        <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 14 }}>
          <input type="checkbox" checked={!!form.has_licence} onChange={set('has_licence')} />
          Yes, I hold a current licence
        </label>
      </Field>

      <Field label="Anything you would like us to know">
        <textarea style={{ ...input, minHeight: 92, resize: 'vertical' }}
          value={form.cover_note || ''} onChange={set('cover_note')}
          maxLength={4000} />
      </Field>

      {missing.length > 0 && (
        <div style={{ fontSize: 13, color: '#B45309', marginBottom: 10 }}>
          Still needed: {missing.join(' and ')}.
        </div>
      )}

      <button type="button" onClick={submit}
        disabled={busy || missing.length > 0}
        style={{
          ...btn('#2E3192', '#fff'), width: '100%', padding: '13px 18px',
          fontSize: 15, opacity: (busy || missing.length > 0) ? 0.55 : 1,
          cursor: (busy || missing.length > 0) ? 'not-allowed' : 'pointer',
        }}>
        {busy ? 'Submitting...' : 'Submit my application'}
      </button>
      <div style={{ fontSize: 12, color: '#64748B', marginTop: 10, textAlign: 'center' }}>
        Submitting once is enough. A second application under this advert is
        refused, even for a different position.
      </div>
    </PublicShell>
  );
}

function Row({ children }) {
  return (
    <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
      {React.Children.map(children, (c) => (
        <div style={{ flex: '1 1 220px', minWidth: 0 }}>{c}</div>
      ))}
    </div>
  );
}

const input = {
  width: '100%', boxSizing: 'border-box', padding: '10px 12px',
  border: '1px solid #CBD5E1', borderRadius: 8, fontSize: 14,
  fontFamily: 'inherit', background: '#fff', color: '#0F172A',
};

function btn(bg, fg) {
  return {
    background: bg, color: fg, border: 'none', borderRadius: 8,
    padding: '10px 16px', fontSize: 14, fontWeight: 700, cursor: 'pointer',
    fontFamily: 'inherit',
  };
}
