import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  FEE_LINE, Field, Notice, Pill, PrimaryButton, PublicShell, SecondaryButton,
  publicGet, publicPost,
} from './ui/publicKit';

/**
 * The candidate's own page -- /candidate/<token>.
 *
 * One link, four things: where their application stands, any interview they
 * have been invited to, any written test they have to sit, and -- once it
 * has been published and not before -- the letter.
 *
 * NO SCORE IS SHOWN HERE, EVER
 * ----------------------------
 * Submitting the test returns "submitted" and nothing else. The server does
 * not send a mark and this page has nowhere to put one. A candidate who
 * learns their written score before the panel has interviewed them knows
 * whether the interview is a formality, and the panel's questions stop
 * being worth asking.
 *
 * ANSWERS ARE SAVED AS THEY GO
 * ----------------------------
 * Each selection is POSTed on its own. Somebody sitting this on mobile data
 * in Enugu will lose the connection mid-paper; losing one answer is a
 * nuisance, losing the paper is the company's fault. A refresh returns the
 * same questions in the same order, so resuming is safe.
 */

const STATUS_WORDS = {
  received: ['Received', 'info'],
  screened: ['Screened', 'info'],
  shortlisted: ['Shortlisted', 'success'],
  invited: ['Invited to interview', 'success'],
  tested: ['Test submitted', 'info'],
  interviewed: ['Interviewed', 'info'],
  offered: ['Offer made', 'success'],
  accepted: ['Offer accepted', 'success'],
  declined: ['Offer declined', 'warning'],
  rejected: ['Not successful', 'warning'],
  withdrawn: ['Withdrawn', 'warning'],
  unsuitable: ['Not successful', 'warning'],
};

export default function CandidatePage({ token }) {
  const [home, setHome] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [paper, setPaper] = useState(null);
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(null);
  const [respondNote, setRespondNote] = useState('');
  const [flash, setFlash] = useState('');

  const base = `/candidate/${encodeURIComponent(token)}`;

  const load = useCallback(async () => {
    try {
      setHome(await publicGet(base));
      setError('');
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [base]);

  useEffect(() => { load(); }, [load]);

  const act = async (fn, okMsg) => {
    setBusy(true);
    setError('');
    try {
      const out = await fn();
      if (okMsg) setFlash(okMsg);
      await load();
      return out;
    } catch (e) {
      setError(e.message);
      return null;
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <PublicShell>Loading your application...</PublicShell>;

  if (!home) {
    return (
      <PublicShell title="This link cannot be used">
        <Notice tone="danger">{error || 'That link is not valid.'}</Notice>
        <p style={{ fontSize: 14, color: '#475569' }}>
          If your link has stopped working, contact us and we will issue a new
          one. Links are reissued, never recovered &mdash; the old one stops
          working as soon as a new one is made.
        </p>
      </PublicShell>
    );
  }

  // Sitting the paper takes over the whole page. Half a test beside a list
  // of other things is how a candidate misreads a question.
  if (paper) {
    return (
      <TestPaper
        paper={paper}
        base={base}
        busy={busy}
        error={error}
        onSave={async (questionId, patch) => {
          setSaving(questionId);
          try {
            await publicPost(`${base}/test/${paper.attempt_id}/answer`,
              { question_id: questionId, ...patch });
            setPaper((p) => ({
              ...p,
              questions: p.questions.map((q) => (
                q.id === questionId ? { ...q, ...patch } : q)),
            }));
            setError('');
            return true;
          } catch (e) {
            setError(`${e.message} That answer was not saved -- try again.`);
            return false;
          } finally {
            setSaving(null);
          }
        }}
        saving={saving}
        onSubmit={async () => {
          const out = await act(
            () => publicPost(`${base}/test/${paper.attempt_id}/submit`),
            'Your test has been submitted.');
          if (out) setPaper(null);
        }}
        onLeave={() => setPaper(null)}
      />
    );
  }

  const [word, tone] = STATUS_WORDS[home.status] || [home.status, 'info'];
  const outcome = home.outcome;

  return (
    <PublicShell title={home.position} subtitle={`${home.ref} · ${home.full_name}`}>
      {flash && <Notice tone="success">{flash}</Notice>}
      {error && <Notice tone="danger">{error}</Notice>}

      <div style={{ marginBottom: 18 }}>
        <Pill tone={tone}>{word}</Pill>
        {home.location && (
          <span style={{ fontSize: 13, color: '#64748B', marginLeft: 10 }}>
            {home.location}
          </span>
        )}
      </div>

      {/* The letter, once it has been published. */}
      {outcome && (
        <section style={{
          border: '2px solid #2E3192', borderRadius: 12, padding: 16,
          marginBottom: 18, background: '#F8FAFF',
        }}>
          <h2 style={{ margin: '0 0 8px', fontSize: 16, color: '#1B2170' }}>
            {outcome.letter_ref || 'Our decision'}
          </h2>
          <div style={{
            whiteSpace: 'pre-wrap', fontSize: 14, lineHeight: 1.6,
            color: '#0F172A', background: '#fff', border: '1px solid #E2E8F0',
            borderRadius: 8, padding: 14, maxHeight: 460, overflow: 'auto',
          }}>
            {outcome.letter}
          </div>

          {outcome.decision === 'offer' && !outcome.response && (
            <div style={{ marginTop: 14 }}>
              <Notice tone="warning">
                Answering is final: an offer can be accepted or declined once.
                {outcome.respond_by && ` Please reply by ${outcome.respond_by}.`}
              </Notice>
              <Field label="Anything you want to add (optional)">
                <textarea
                  value={respondNote}
                  onChange={(e) => setRespondNote(e.target.value)}
                  style={{
                    width: '100%', boxSizing: 'border-box', minHeight: 70,
                    padding: '10px 12px', border: '1px solid #CBD5E1',
                    borderRadius: 8, fontSize: 14, fontFamily: 'inherit',
                    resize: 'vertical',
                  }} />
              </Field>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                <PrimaryButton
                  disabled={busy}
                  onClick={() => act(
                    () => publicPost(`${base}/respond`,
                      { response: 'accepted', note: respondNote || null }),
                    'You have accepted the offer. We will be in touch about '
                    + 'what happens before you resume.')}>
                  Accept this offer
                </PrimaryButton>
                <SecondaryButton
                  disabled={busy}
                  onClick={() => act(
                    () => publicPost(`${base}/respond`,
                      { response: 'declined', note: respondNote || null }),
                    'You have declined the offer. Thank you for letting us '
                    + 'know.')}>
                  Decline
                </SecondaryButton>
              </div>
            </div>
          )}
          {outcome.response && (
            <Notice tone={outcome.response === 'accepted' ? 'success' : 'info'}
              style={{ marginTop: 14, marginBottom: 0 }}>
              You {outcome.response} this offer.
              {outcome.response === 'accepted'
                && ' We will send you a separate link to read and sign the '
                   + 'staff handbook before you resume.'}
            </Notice>
          )}
        </section>
      )}

      {/* Written tests. */}
      <section style={{ marginBottom: 18 }}>
        <h2 style={h2}>Written test</h2>
        {(home.tests || []).length === 0 ? (
          <Empty>No written test has been set for you.</Empty>
        ) : home.tests.map((t) => (
          <div key={t.bank_id} style={box}>
            <div style={{ fontWeight: 700, fontSize: 14.5 }}>{t.title}</div>
            <div style={{ fontSize: 13, color: '#64748B', margin: '4px 0 8px' }}>
              {t.question_count} questions
              {t.duration_minutes ? ` · ${t.duration_minutes} minutes` : ''}
            </div>
            {t.submitted ? (
              <Pill tone="success">Submitted</Pill>
            ) : (
              <PrimaryButton
                disabled={busy}
                onClick={async () => {
                  const out = await act(
                    () => publicPost(`${base}/test/${t.bank_id}/start`));
                  if (out) { setPaper(out); setFlash(''); }
                }}>
                {t.attempt_id ? 'Continue the test' : 'Start the test'}
              </PrimaryButton>
            )}
          </div>
        ))}
      </section>

      {/* Interviews. */}
      <section style={{ marginBottom: 18 }}>
        <h2 style={h2}>Interviews</h2>
        {(home.invitations || []).length === 0 ? (
          <Empty>Nothing scheduled yet.</Empty>
        ) : home.invitations.map((i) => (
          <div key={i.id} style={box}>
            <div style={{ fontWeight: 700, fontSize: 14.5 }}>
              {(i.stage || '').replace(/_/g, ' ')} interview
              {i.mode ? ` · ${(i.mode || '').replace(/_/g, ' ')}` : ''}
            </div>
            {i.scheduled_for && (
              <div style={{ fontSize: 14, color: '#0F172A', marginTop: 4 }}>
                {new Date(i.scheduled_for).toLocaleString()}
              </div>
            )}
            {i.venue && (
              <div style={{ fontSize: 13, color: '#475569', marginTop: 2 }}>
                {i.venue}
              </div>
            )}
            {i.instructions && (
              <div style={{ fontSize: 13, color: '#475569', marginTop: 6, whiteSpace: 'pre-wrap' }}>
                {i.instructions}
              </div>
            )}
            <div style={{ marginTop: 10 }}>
              {i.confirmed_at ? <Pill tone="success">You confirmed</Pill> : (
                <PrimaryButton
                  disabled={busy}
                  onClick={() => act(
                    () => publicPost(`${base}/invitations/${i.id}/confirm`),
                    'Thank you -- your attendance is confirmed.')}>
                  I will attend
                </PrimaryButton>
              )}
            </div>
          </div>
        ))}
      </section>

      <Notice tone="warning" style={{ marginBottom: 0 }}>
        {home.notice || FEE_LINE}
      </Notice>
    </PublicShell>
  );
}

function TestPaper({ paper, busy, error, onSave, saving, onSubmit, onLeave }) {
  // A question is answered if a box was ticked OR something was written.
  // Counting only ticks would have told a candidate who wrote three essays
  // that they had answered nothing.
  const questions = paper.questions || [];
  const answered = questions.filter(
    (q) => q.chosen_option || (q.answer_text || '').trim()).length;
  const total = questions.length;
  const essays = questions.filter((q) => q.kind === 'essay').length;
  const [confirming, setConfirming] = useState(false);

  return (
    <PublicShell title={paper.title} wide
      subtitle={`${answered} of ${total} answered`}>
      {error && <Notice tone="danger">{error}</Notice>}

      {paper.instructions && (
        <Notice tone="info">{paper.instructions}</Notice>
      )}
      {paper.expires_at && (
        <Notice tone="warning">
          This paper closes at {new Date(paper.expires_at).toLocaleTimeString()}.
          Your answers are saved as you choose them, so you may lose
          connection without losing the paper.
        </Notice>
      )}
      {essays > 0 && (
        <Notice tone="info">
          {essays} of these {total} question{total === 1 ? '' : 's'} ask you
          to write an answer in your own words. Those are worth more marks
          than the tick-box questions, and they are read by a person rather
          than scored by the computer. What you type is saved a moment after
          you stop typing &mdash; you will see it say so.
        </Notice>
      )}

      {(paper.questions || []).map((q, index) => (
        <div key={q.id} style={{
          border: '1px solid #E2E8F0', borderRadius: 10, padding: 14,
          marginBottom: 12,
        }}>
          <div style={{ fontSize: 12, color: '#64748B', fontWeight: 700 }}>
            Question {index + 1}
            {q.competency ? ` · ${q.competency}` : ''}
            {q.max_marks ? ` · ${q.max_marks} mark${q.max_marks === 1 ? '' : 's'}` : ''}
            {q.kind === 'essay' ? ' · written answer' : ''}
          </div>
          <div style={{ fontSize: 15, color: '#0F172A', margin: '6px 0 10px', lineHeight: 1.5 }}>
            {q.prompt}
          </div>
          {q.kind === 'essay' ? (
            <EssayAnswer q={q} saving={saving === q.id} onSave={onSave} />
          ) : (q.options || []).map((opt) => {
            const chosen = q.chosen_option === opt.key;
            return (
              <label key={opt.key} style={{
                display: 'flex', gap: 10, alignItems: 'flex-start',
                padding: '9px 11px', marginBottom: 6, borderRadius: 8,
                border: `1px solid ${chosen ? '#2E3192' : '#E2E8F0'}`,
                background: chosen ? '#F0F4FF' : '#fff',
                cursor: saving === q.id ? 'wait' : 'pointer', fontSize: 14,
              }}>
                <input
                  type="radio"
                  name={q.id}
                  checked={chosen}
                  disabled={saving === q.id}
                  onChange={() => onSave(q.id, { chosen_option: opt.key })}
                  style={{ marginTop: 3 }} />
                <span>
                  <strong style={{ marginRight: 6 }}>{(opt.key || '').toUpperCase()}.</strong>
                  {opt.text}
                </span>
              </label>
            );
          })}
        </div>
      ))}

      {answered < total && (
        <Notice tone="warning">
          {total - answered} question{total - answered === 1 ? '' : 's'} not yet
          answered. You may still submit, but an unanswered question scores
          nothing.
        </Notice>
      )}

      {confirming ? (
        <Notice tone="danger">
          <div style={{ marginBottom: 10 }}>
            Submitting is final &mdash; this test cannot be taken twice. Your
            result is not shown here; we will contact you about the outcome.
          </div>
          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
            <PrimaryButton disabled={busy} onClick={onSubmit}>
              Yes, submit my test
            </PrimaryButton>
            <SecondaryButton disabled={busy} onClick={() => setConfirming(false)}>
              Go back
            </SecondaryButton>
          </div>
        </Notice>
      ) : (
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <PrimaryButton disabled={busy} onClick={() => setConfirming(true)}>
            Submit my test
          </PrimaryButton>
          <SecondaryButton disabled={busy} onClick={onLeave}>
            Save and come back later
          </SecondaryButton>
        </div>
      )}
    </PublicShell>
  );
}

/**
 * A box to write an answer in, saved shortly after typing stops.
 *
 * WHY IT SAVES ON A DELAY RATHER THAN ON EVERY KEYSTROKE
 * A request per character on Enugu mobile data is a request per character
 * that can fail. A pause is the natural unit: somebody who has stopped
 * typing has finished a thought, and that is the thing worth not losing.
 *
 * WHY IT KEEPS ITS OWN COPY OF THE TEXT
 * The textarea has to stay responsive while a save is in flight. Driving
 * it from the saved value would make the cursor jump back whenever a save
 * landed mid-sentence.
 */
function EssayAnswer({ q, saving, onSave }) {
  const [value, setValue] = useState(q.answer_text || '');
  const [state, setState] = useState('saved');
  const timer = useRef(null);
  const latest = useRef(value);

  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);

  const change = (text) => {
    setValue(text);
    latest.current = text;
    setState('typing');
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      setState('saving');
      // onSave reports rather than throws: the radio path does not await
      // it, and a rejected promise nobody caught would be an unhandled
      // rejection in the middle of somebody's exam.
      const ok = await onSave(q.id, { answer_text: latest.current });
      // The page banner carries the reason. This line says the words are
      // still only on this device, which is what the candidate needs to
      // know before they close the tab.
      setState(ok ? 'saved' : 'failed');
    }, 1200);
  };

  const words = value.trim() ? value.trim().split(/\s+/).length : 0;

  return (
    <div>
      <textarea
        value={value}
        onChange={(e) => change(e.target.value)}
        disabled={saving && state !== 'typing'}
        maxLength={20000}
        placeholder="Write your answer here, in your own words."
        style={{
          width: '100%', boxSizing: 'border-box', minHeight: 160,
          padding: '11px 13px', border: '1px solid #CBD5E1',
          borderRadius: 8, fontSize: 14.5, fontFamily: 'inherit',
          lineHeight: 1.6, resize: 'vertical', background: '#fff',
          color: '#0F172A',
        }} />
      <div style={{
        display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap',
        fontSize: 12.5, marginTop: 5,
        color: state === 'failed' ? '#B91C1C' : '#64748B',
      }}>
        <span>{words} word{words === 1 ? '' : 's'}</span>
        <span>
          {state === 'typing' && 'Not saved yet...'}
          {state === 'saving' && 'Saving...'}
          {state === 'saved' && (value.trim()
            ? 'Saved. You may close this and come back.'
            : 'Nothing written yet.')}
          {state === 'failed' && (
            'NOT SAVED. Your answer is only on this device. Check your '
            + 'connection and type a character to try again.')}
        </span>
      </div>
    </div>
  );
}

function Empty({ children }) {
  return (
    <div style={{
      fontSize: 13.5, color: '#64748B', border: '1px dashed #CBD5E1',
      borderRadius: 8, padding: '12px 14px',
    }}>
      {children}
    </div>
  );
}

const h2 = {
  fontSize: 13, textTransform: 'uppercase', letterSpacing: '0.06em',
  color: '#64748B', margin: '0 0 8px',
};

const box = {
  border: '1px solid #E2E8F0', borderRadius: 10, padding: 14,
  marginBottom: 10,
};
