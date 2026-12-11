import React, { useCallback, useEffect, useState } from 'react';
import {
  Field, Notice, Pill, PrimaryButton, PublicShell, SecondaryButton,
  publicGet, publicPost,
} from './ui/publicKit';

/**
 * Read the handbook, pass the assessment, sign -- /onboarding/<token>.
 *
 * Reached by somebody who has accepted a job and has not started it. They
 * have no account here yet, so this sits outside the auth gate with the
 * other token pages.
 *
 * THE ORDER IS THE POINT
 * ----------------------
 * Read, then be examined, then sign. The server enforces it -- signing is
 * refused until the assessment is passed -- and this page shows the three
 * steps in that order with the signature disabled until the one before it
 * is done. A signature saying "I have read and understood" sitting on top
 * of a failed assessment is a contradiction the company would have to
 * explain in front of somebody.
 *
 * The assessment can be retaken. It is not a filter -- they already have
 * the job. Its purpose is that they actually learn the handbook, so failing
 * sends them back to the sections they got wrong rather than to a dead end.
 *
 * WHAT THE SIGNATURE HAS TO CARRY
 * -------------------------------
 * The typed name must match the name on the offer: initials are not a
 * signature. The exact section versions issued are recorded against the
 * row, so a revision tomorrow does not change what this person signed
 * today, and the row cannot be edited or deleted afterwards -- the
 * database refuses, not the application.
 */

export default function OnboardPage({ token }) {
  const [pack, setPack] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [open, setOpen] = useState({});
  const [exam, setExam] = useState(null);
  const [saving, setSaving] = useState(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [typed, setTyped] = useState('');
  const [agreed, setAgreed] = useState(false);
  const [read, setRead] = useState(false);

  const base = `/onboarding/${encodeURIComponent(token)}`;

  const load = useCallback(async () => {
    try {
      const body = await publicGet(base);
      setPack(body);
      setError('');
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [base]);

  useEffect(() => { load(); }, [load]);

  if (loading) return <PublicShell>Loading your handbook...</PublicShell>;

  if (!pack) {
    return (
      <PublicShell title="This link cannot be used">
        <Notice tone="danger">{error || 'That link is not valid.'}</Notice>
        <p style={{ fontSize: 14, color: '#475569' }}>
          Contact Human Resources and they will issue a new one. The old link
          stops working as soon as a new one is made.
        </p>
      </PublicShell>
    );
  }

  // Already signed: show the receipt and nothing to act on.
  if (pack.signed_at) {
    return (
      <PublicShell title="Thank you" subtitle={pack.ref} wide>
        <Notice tone="success">
          You signed the staff handbook on{' '}
          {new Date(pack.signed_at).toLocaleString()}. Human Resources holds a
          copy of exactly what you signed, down to the version of each
          section.
        </Notice>
        <p style={{ fontSize: 14, color: '#475569', lineHeight: 1.6 }}>
          Keep reading it: the sections below are the ones you signed for, and
          they remain available on this link. If anything in them is changed,
          you will be told and asked to read the change.
        </p>
        <Sections sections={pack.sections} open={open} setOpen={setOpen} />
      </PublicShell>
    );
  }

  // Sitting the assessment takes over the page.
  if (exam) {
    const answered = (exam.questions || []).filter((q) => q.chosen_option).length;
    const total = (exam.questions || []).length;
    return (
      <PublicShell title="Handbook assessment" wide
        subtitle={`${answered} of ${total} answered`}>
        {error && <Notice tone="danger">{error}</Notice>}
        {exam.instructions && <Notice tone="info">{exam.instructions}</Notice>}
        <Notice tone="warning">
          You need {pack.exam ? pack.exam.pass_mark : 80}% to pass. If you do
          not pass you may sit it again &mdash; it is here so that you know the
          handbook, not to catch you out.
        </Notice>

        {(exam.questions || []).map((q, index) => (
          <div key={q.id} style={qBox}>
            <div style={{ fontSize: 12, color: '#64748B', fontWeight: 700 }}>
              Question {index + 1}{q.competency ? ` · ${q.competency}` : ''}
            </div>
            <div style={{ fontSize: 15, margin: '6px 0 10px', lineHeight: 1.5 }}>
              {q.prompt}
            </div>
            {(q.options || []).map((opt) => {
              const chosen = q.chosen_option === opt.key;
              return (
                <label key={opt.key} style={{
                  display: 'flex', gap: 10, alignItems: 'flex-start',
                  padding: '9px 11px', marginBottom: 6, borderRadius: 8,
                  border: `1px solid ${chosen ? '#2E3192' : '#E2E8F0'}`,
                  background: chosen ? '#F0F4FF' : '#fff', fontSize: 14,
                  cursor: saving === q.id ? 'wait' : 'pointer',
                }}>
                  <input type="radio" name={q.id} checked={chosen}
                    disabled={saving === q.id}
                    onChange={async () => {
                      setSaving(q.id);
                      try {
                        await publicPost(
                          `${base}/exam/${exam.attempt_id}/answer`,
                          { question_id: q.id, chosen_option: opt.key });
                        setExam((p) => ({
                          ...p,
                          questions: p.questions.map((x) => (
                            x.id === q.id
                              ? { ...x, chosen_option: opt.key } : x)),
                        }));
                        setError('');
                      } catch (e) {
                        setError(`${e.message} That answer was not saved.`);
                      } finally {
                        setSaving(null);
                      }
                    }}
                    style={{ marginTop: 3 }} />
                  <span>
                    <strong style={{ marginRight: 6 }}>
                      {(opt.key || '').toUpperCase()}.
                    </strong>
                    {opt.text}
                  </span>
                </label>
              );
            })}
          </div>
        ))}

        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <PrimaryButton disabled={busy} onClick={async () => {
            setBusy(true);
            setError('');
            try {
              const out = await publicPost(
                `${base}/exam/${exam.attempt_id}/submit`);
              setResult(out);
              setExam(null);
              await load();
            } catch (e) {
              setError(e.message);
            } finally {
              setBusy(false);
            }
          }}>
            Submit my answers
          </PrimaryButton>
          <SecondaryButton disabled={busy} onClick={() => setExam(null)}>
            Back to the handbook
          </SecondaryButton>
        </div>
      </PublicShell>
    );
  }

  const examState = pack.exam || {};
  const passed = !!examState.passed;
  const steps = pack.steps || [];

  return (
    <PublicShell title="Before you resume" wide
      subtitle={`${pack.person_name} · ${pack.ref}`}>
      {error && <Notice tone="danger">{error}</Notice>}

      {result && (
        <Notice tone={result.passed ? 'success' : 'warning'}>
          <div style={{ fontWeight: 700, marginBottom: 4 }}>
            {result.percent}% &mdash; {result.passed ? 'passed' : 'not yet a pass'}
            {result.pass_mark ? ` (${result.pass_mark}% needed)` : ''}
          </div>
          <div>{result.message}</div>
          {(result.revisit || []).length > 0 && (
            <div style={{ marginTop: 8 }}>
              Worth re-reading: {result.revisit.join(', ')}.
            </div>
          )}
        </Notice>
      )}

      {pack.due_on && !passed && (
        <Notice tone="info">
          Please finish this by {pack.due_on}. It takes most people about an
          hour.
        </Notice>
      )}

      {/* The three steps, in the order the server enforces. */}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 18 }}>
        {steps.map((s, i) => (
          <Pill key={s.key} tone={s.done ? 'success' : 'info'}>
            {i + 1}. {s.label}{s.done ? ' ✓' : ''}
          </Pill>
        ))}
      </div>

      {/* Step 1: read. */}
      <h2 style={h2}>The staff handbook</h2>
      <Sections sections={pack.sections} open={open} setOpen={setOpen} />
      <label style={{
        display: 'flex', gap: 9, alignItems: 'flex-start', fontSize: 14,
        margin: '12px 0 20px', color: '#334155',
      }}>
        <input type="checkbox" checked={read}
          onChange={(e) => setRead(e.target.checked)} style={{ marginTop: 3 }} />
        I have opened and read every section above.
      </label>

      {/* Step 2: the assessment. */}
      <h2 style={h2}>The assessment</h2>
      {!examState.bank_id ? (
        <Notice tone="warning">
          The assessment has not been published yet. Contact Human Resources
          &mdash; you cannot complete this step until they publish it.
        </Notice>
      ) : (
        <div style={qBox}>
          <div style={{ fontWeight: 700, fontSize: 14.5 }}>{examState.title}</div>
          <div style={{ fontSize: 13, color: '#64748B', margin: '4px 0 10px' }}>
            Pass mark {examState.pass_mark}%
            {examState.duration_minutes ? ` · ${examState.duration_minutes} minutes` : ''}
            {examState.percent !== null && examState.percent !== undefined
              ? ` · your last attempt: ${examState.percent}%` : ''}
          </div>
          {passed ? <Pill tone="success">Passed</Pill> : (
            <PrimaryButton disabled={busy || !read} onClick={async () => {
              setBusy(true);
              setError('');
              try {
                setExam(await publicPost(`${base}/exam/start`));
                setResult(null);
              } catch (e) {
                setError(e.message);
              } finally {
                setBusy(false);
              }
            }}>
              {examState.attempt_id && !examState.submitted
                ? 'Continue the assessment'
                : (examState.submitted ? 'Sit it again' : 'Start the assessment')}
            </PrimaryButton>
          )}
          {!read && !passed && (
            <div style={{ fontSize: 12.5, color: '#78350F', marginTop: 8 }}>
              Read the handbook first, then tick the box above.
            </div>
          )}
        </div>
      )}

      {/* Step 3: the signature. */}
      <h2 style={{ ...h2, marginTop: 22 }}>Your signature</h2>
      {!passed ? (
        <Notice tone="info" style={{ marginBottom: 0 }}>
          The declaration appears once you have passed the assessment.
        </Notice>
      ) : (
        <>
          <div style={{
            whiteSpace: 'pre-wrap', fontSize: 14, lineHeight: 1.6,
            background: '#F8FAFF', border: '1px solid #CBD5E1',
            borderRadius: 10, padding: 15, marginBottom: 14, color: '#0F172A',
          }}>
            {pack.declaration}
          </div>
          <Field label="Type your full name, as it appears on your offer"
            required
            hint={`Exactly as written: ${pack.person_name}. Initials are not a signature.`}>
            <input value={typed} onChange={(e) => setTyped(e.target.value)}
              autoComplete="off"
              style={{
                width: '100%', boxSizing: 'border-box', padding: '11px 13px',
                border: '1px solid #CBD5E1', borderRadius: 8, fontSize: 16,
                fontFamily: 'inherit',
              }} />
          </Field>
          <label style={{
            display: 'flex', gap: 9, alignItems: 'flex-start', fontSize: 14,
            marginBottom: 14, color: '#334155',
          }}>
            <input type="checkbox" checked={agreed}
              onChange={(e) => setAgreed(e.target.checked)}
              style={{ marginTop: 3 }} />
            I agree to the declaration above.
          </label>
          <Notice tone="warning">
            Signing is final and cannot be undone or edited afterwards.
          </Notice>
          <PrimaryButton
            disabled={busy || !agreed || typed.trim().length < 3}
            onClick={async () => {
              setBusy(true);
              setError('');
              try {
                await publicPost(`${base}/sign`,
                  { typed_name: typed, agreed });
                await load();
              } catch (e) {
                setError(e.message);
              } finally {
                setBusy(false);
              }
            }}>
            Sign the handbook
          </PrimaryButton>
        </>
      )}

      {/* The training they will be given, if a memo has been attached. */}
      {pack.memo && (
        <section style={{ marginTop: 26 }}>
          <h2 style={h2}>Training arranged for you</h2>
          <div style={{
            whiteSpace: 'pre-wrap', fontSize: 14, lineHeight: 1.6,
            border: '1px solid #E2E8F0', borderRadius: 10, padding: 14,
          }}>
            {pack.memo.body || pack.memo.summary}
          </div>
        </section>
      )}
    </PublicShell>
  );
}

function Sections({ sections, open, setOpen }) {
  if (!sections || sections.length === 0) {
    return (
      <Notice tone="warning">
        No handbook sections were issued with this pack. Contact Human
        Resources &mdash; do not sign for a document that cannot be shown to
        you.
      </Notice>
    );
  }
  return (
    <div>
      {sections.map((s) => {
        const isOpen = !!open[s.code];
        return (
          <div key={`${s.code}@${s.version}`} style={{
            border: '1px solid #E2E8F0', borderRadius: 10, marginBottom: 8,
            overflow: 'hidden',
          }}>
            <button type="button"
              onClick={() => setOpen((o) => ({ ...o, [s.code]: !o[s.code] }))}
              style={{
                width: '100%', textAlign: 'left', background: isOpen ? '#F5F7FF' : '#fff',
                border: 'none', padding: '12px 14px', cursor: 'pointer',
                fontFamily: 'inherit', display: 'flex', gap: 10,
                alignItems: 'center',
              }}>
              <span style={{
                fontFamily: 'ui-monospace, Menlo, monospace', fontSize: 12,
                color: '#64748B', flex: '0 0 auto',
              }}>
                {s.code}
              </span>
              <span style={{ fontWeight: 700, fontSize: 14.5, color: '#1B2170', flex: 1 }}>
                {s.title}
              </span>
              <span style={{ fontSize: 12, color: '#94A3B8' }}>
                v{s.version} {isOpen ? '−' : '+'}
              </span>
            </button>
            {isOpen && (
              <div style={{
                whiteSpace: 'pre-wrap', fontSize: 14, lineHeight: 1.65,
                padding: '0 14px 14px', color: '#0F172A',
              }}>
                {s.body}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

const h2 = {
  fontSize: 13, textTransform: 'uppercase', letterSpacing: '0.06em',
  color: '#64748B', margin: '0 0 8px',
};

const qBox = {
  border: '1px solid #E2E8F0', borderRadius: 10, padding: 14,
  marginBottom: 12,
};
