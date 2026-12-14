import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Field, Notice, PrimaryButton, PublicShell, SecondaryButton,
  publicGet, publicPost, publicUpload,
} from './ui/publicKit';
import { formatSeconds } from './utils/duration';

/**
 * Accepting an offer of appointment -- the candidate's side.
 *
 * Takes over the whole page, like the test paper does. A person about to
 * commit to a job should be reading the letter, not reading the letter
 * beside a list of other things.
 *
 * THE ORDER IS THE POINT
 * ----------------------
 * Letter, then policy, then signature. Not because the screen is tidier
 * that way, but because an acceptance is the company's only record that
 * this person agreed to these terms having been shown that policy. Accept
 * first and read after, and the record says nothing.
 *
 * WHAT IS RECORDED, AND WHAT IT IS WORTH
 * --------------------------------------
 * Every timer here reports how long something was on this device's screen.
 * That is all it can know. It is not evidence of reading, and both this
 * page and the office's view of it say so in those words -- because a
 * figure labelled "time spent reading" would be quoted back as if it were,
 * by somebody who was not here.
 *
 * The typed name is the signature. A drawing is supporting evidence and a
 * scan is supporting evidence; neither is what binds, and the page says
 * so rather than letting somebody believe the drawing was the commitment.
 *
 * WHY THE ONE-CLICK ACCEPT IS GONE
 * --------------------------------
 * There used to be an "Accept this offer" button on the candidate's home
 * page that recorded a response immediately. The server still has that
 * route and still refuses a second answer through either door -- but a
 * button that accepts employment in one click, with no letter read and no
 * policy shown, produced exactly the record this feature exists to stop.
 */

const TIMER_TICK = 1000;

export function OfferFlow({ token, onLeave, onDone }) {
  const [offer, setOffer] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [reading, setReading] = useState(null);     // the open policy
  const [typed, setTyped] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [signed, setSigned] = useState(null);
  const [drawn, setDrawn] = useState(null);         // PNG data URL
  const [uploaded, setUploaded] = useState(null);
  const [confirming, setConfirming] = useState(null);

  const base = `/candidate/${encodeURIComponent(token)}/offer`;

  // How long the letter itself has been on screen. A ref, not state: it
  // ticks every second and nothing on the page needs to re-render for it.
  const letterSeconds = useRef(0);

  const load = useCallback(async () => {
    try {
      // Deliberately does not touch `typed`: a reload after confirming a
      // policy must not wipe what somebody has half-typed into the
      // signature box.
      setOffer(await publicGet(base));
      setError('');
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [base]);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    const id = setInterval(() => { letterSeconds.current += 1; }, TIMER_TICK);
    return () => clearInterval(id);
  }, []);

  if (loading) {
    return (
      <PublicShell title="Your letter" wide>
        <p style={{ color: '#64748B' }}>Loading your letter...</p>
      </PublicShell>
    );
  }

  if (!offer) {
    return (
      <PublicShell title="Your letter" wide>
        <Notice tone="danger">{error || 'That letter could not be loaded.'}</Notice>
        <SecondaryButton onClick={onLeave}>Back</SecondaryButton>
      </PublicShell>
    );
  }

  // Reading one policy takes over the page too, with its own timer.
  if (reading) {
    return (
      <PolicyReader
        policy={reading}
        token={token}
        onClose={async () => { setReading(null); await load(); }}
        onError={setError}
      />
    );
  }

  const done = signed || offer.already_responded;
  const outstanding = offer.policies_outstanding || [];

  const sign = async (response) => {
    if (busy) return;
    setBusy(true);
    try {
      const out = await publicPost(`${base}/sign`, {
        response,
        typed_name: typed,
        note: note || null,
        letter_seconds: Math.min(letterSeconds.current, 86400),
        drawn_signature: drawn || null,
      });
      setSigned(out);
      setConfirming(null);
      setError('');
      if (onDone) onDone();
    } catch (e) {
      setError(e.message);
      setConfirming(null);
    } finally {
      setBusy(false);
    }
  };

  return (
    <PublicShell
      title={offer.position || 'Offer of appointment'}
      subtitle={`${offer.letter_ref || ''} · ${offer.full_name}`}
      wide
    >
      {error && <Notice tone="danger">{error}</Notice>}

      {signed && (
        <Notice tone={signed.response === 'accepted' ? 'success' : 'info'}>
          <strong>
            {signed.response === 'accepted'
              ? 'Your acceptance is recorded.'
              : 'Your decision is recorded.'}
          </strong>
          <div style={{ marginTop: 6 }}>{signed.next}</div>
          <div style={{ marginTop: 6, fontSize: 13 }}>{signed.note}</div>
        </Notice>
      )}

      {!signed && offer.already_responded && (
        <Notice tone="info">
          This offer was already {offer.already_responded}. An offer is
          answered once. If that is wrong, speak to the office -- it is not
          something to change from here.
        </Notice>
      )}

      {/* ---------------------------------------------------- the letter */}
      <Step n={1} title="Read your letter" />
      <div style={{
        whiteSpace: 'pre-wrap', fontSize: 14, lineHeight: 1.65,
        color: '#0F172A', background: '#fff', border: '1px solid #E2E8F0',
        borderRadius: 10, padding: 16, maxHeight: 520, overflow: 'auto',
        marginBottom: 6,
      }}>
        {offer.letter_body || 'Your letter has no text on it. Tell the office.'}
      </div>
      <p style={{ fontSize: 12, color: '#94A3B8', margin: '0 0 18px' }}>
        {offer.respond_by && <>Please reply by {offer.respond_by}. </>}
        {offer.resumption_date && <>Resumption date: {offer.resumption_date}. </>}
        Keep this page open while you read; the time it is on your screen is
        recorded.
      </p>

      {/* ---------------------------------------------------- the policy */}
      <Step n={2} title="Read the company policy" />
      {offer.no_policy_issued ? (
        <Notice tone="warning">{offer.policy_note}</Notice>
      ) : (
        <>
          <p style={{ fontSize: 13, color: '#475569', margin: '0 0 10px' }}>
            {offer.policy_note}
          </p>
          {(offer.policies || []).map((p) => (
            <div key={p.code} style={{
              border: '1px solid #E2E8F0', borderRadius: 10,
              padding: '11px 13px', marginBottom: 8,
              background: p.confirmed ? '#F0FDF4' : '#fff',
              display: 'flex', alignItems: 'center', gap: 12,
              flexWrap: 'wrap',
            }}>
              <span style={{ fontSize: 18, lineHeight: 1 }}>
                {p.confirmed ? '✓' : '○'}
              </span>
              <div style={{ flex: '1 1 220px', minWidth: 0 }}>
                <div style={{ fontWeight: 700, fontSize: 14 }}>{p.title}</div>
                <div style={{ fontSize: 12, color: '#64748B' }}>
                  {p.code} · v{p.version}
                  {p.opens > 0 && ` · opened ${p.opens} time${p.opens === 1 ? '' : 's'}`}
                  {p.seconds_on_screen > 0
                    && ` · ${formatSeconds(p.seconds_on_screen)} on screen`}
                </div>
              </div>
              <SecondaryButton onClick={() => setReading(p)}>
                {p.confirmed ? 'Read again' : 'Open and read'}
              </SecondaryButton>
            </div>
          ))}
          {outstanding.length > 0 && !done && (
            <Notice tone="warning" style={{ marginTop: 10 }}>
              {outstanding.length} still to confirm. You can decline without
              reading them; accepting needs all of them.
            </Notice>
          )}
        </>
      )}
      <p style={{ fontSize: 12, color: '#94A3B8', margin: '10px 0 18px' }}>
        {offer.timing_note}
      </p>

      {/* ------------------------------------------------- the signature */}
      {offer.decision !== 'offer' ? (
        <Notice tone="info">
          This letter is not an offer of appointment, so there is nothing
          here to accept.
        </Notice>
      ) : done ? null : (
        <>
          <Step n={3} title="Sign" />
          <div style={{
            background: '#F8FAFF', border: '2px solid #2E3192',
            borderRadius: 12, padding: 16, marginBottom: 16,
          }}>
            <p style={{
              fontSize: 13.5, lineHeight: 1.6, color: '#1B2170',
              margin: '0 0 14px', whiteSpace: 'pre-wrap',
            }}>
              {offer.declaration}
            </p>

            <Field
              label="Type your full name as your signature"
              required
              hint={`Exactly as it appears on your application: ${offer.full_name}. `
                + 'Initials are not a signature.'}
            >
              <input
                value={typed}
                onChange={(e) => setTyped(e.target.value)}
                placeholder={offer.full_name}
                autoComplete="off"
                style={{
                  width: '100%', boxSizing: 'border-box', padding: '11px 12px',
                  border: '1px solid #CBD5E1', borderRadius: 8, fontSize: 16,
                  fontFamily: 'inherit',
                }} />
            </Field>

            <SignaturePad value={drawn} onChange={setDrawn} />

            <Field label="Anything you want to add (optional)">
              <textarea
                value={note}
                onChange={(e) => setNote(e.target.value)}
                maxLength={2000}
                style={{
                  width: '100%', boxSizing: 'border-box', minHeight: 70,
                  padding: '10px 12px', border: '1px solid #CBD5E1',
                  borderRadius: 8, fontSize: 14, fontFamily: 'inherit',
                  resize: 'vertical',
                }} />
            </Field>

            <Notice tone="warning" style={{ marginBottom: 12 }}>
              An offer is answered <strong>once</strong>. Whichever you
              choose is recorded with the date, the time and this letter, and
              cannot be changed from here afterwards.
            </Notice>

            {confirming ? (
              <div style={{
                border: '2px solid #B45309', background: '#FFFBEB',
                borderRadius: 10, padding: 14,
              }}>
                <div style={{ fontWeight: 700, marginBottom: 8 }}>
                  {confirming === 'accepted'
                    ? `Accept this offer as ${typed.trim()}?`
                    : `Decline this offer as ${typed.trim()}?`}
                </div>
                <div style={{ fontSize: 13, color: '#78350F', marginBottom: 12 }}>
                  This is the last step. It cannot be undone from this page.
                </div>
                <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                  <PrimaryButton disabled={busy} onClick={() => sign(confirming)}>
                    {busy ? 'Recording...' : 'Yes, record it'}
                  </PrimaryButton>
                  <SecondaryButton disabled={busy} onClick={() => setConfirming(null)}>
                    Go back
                  </SecondaryButton>
                </div>
              </div>
            ) : (
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                <PrimaryButton
                  disabled={busy || !typed.trim() || outstanding.length > 0}
                  onClick={() => setConfirming('accepted')}
                >
                  Accept this offer
                </PrimaryButton>
                <SecondaryButton
                  disabled={busy || !typed.trim()}
                  onClick={() => setConfirming('declined')}
                >
                  Decline
                </SecondaryButton>
              </div>
            )}
            {outstanding.length > 0 && (
              <p style={{ fontSize: 12.5, color: '#B45309', margin: '10px 0 0' }}>
                Accepting is not available until every policy above is
                confirmed read.
              </p>
            )}
          </div>
        </>
      )}

      {/* ---------------------------------------------- the signed scan */}
      {(signed?.response === 'accepted'
        || offer.already_responded === 'accepted') && (
        <>
          <Step n={4} title="Upload a signed copy (optional)" />
          <ScanUpload
            token={token}
            uploaded={uploaded}
            onUploaded={setUploaded}
            onError={setError}
          />
        </>
      )}

      <div style={{ marginTop: 20 }}>
        <SecondaryButton onClick={onLeave}>
          {done ? 'Back to my application' : 'Leave without answering'}
        </SecondaryButton>
      </div>
    </PublicShell>
  );
}

/* ------------------------------------------------------------------ policy */

/**
 * One policy, full text, with a timer that reports only while it is open.
 *
 * The timer is reported on close rather than every second: a report per
 * second from every candidate on a phone in Enugu is a lot of requests to
 * buy a number that is not evidence of anything. Reported on close, and on
 * unmount, so navigating away still records the time that was spent.
 */
function PolicyReader({ policy, token, onClose, onError }) {
  const [seconds, setSeconds] = useState(0);
  const [busy, setBusy] = useState(false);
  const [atEnd, setAtEnd] = useState(false);
  const elapsed = useRef(0);
  const reported = useRef(false);
  const base = `/candidate/${encodeURIComponent(token)}/offer/policy-read`;

  useEffect(() => {
    const id = setInterval(() => {
      elapsed.current += 1;
      setSeconds(elapsed.current);
    }, TIMER_TICK);
    return () => clearInterval(id);
  }, []);

  // Record the time even if the component goes away without the button
  // being pressed -- a back gesture on a phone, or a parent re-render.
  useEffect(() => {
    const code = policy.code;
    const spent = elapsed;
    const already = reported;
    return () => {
      if (already.current || spent.current < 1) return;
      already.current = true;
      publicPost(base, {
        policy_code: code,
        seconds: Math.min(spent.current, 3600),
        confirm: false,
      }).catch(() => {});
    };
  }, [base, policy.code]);

  const finish = async (confirm) => {
    setBusy(true);
    reported.current = true;
    try {
      await publicPost(base, {
        policy_code: policy.code,
        seconds: Math.min(elapsed.current, 3600),
        confirm,
      });
      await onClose();
    } catch (e) {
      reported.current = false;
      onError(e.message);
      setBusy(false);
    }
  };

  return (
    <PublicShell title={policy.title} subtitle={`${policy.code} · v${policy.version}`} wide>
      <div style={{
        display: 'flex', justifyContent: 'space-between', alignItems: 'center',
        fontSize: 12.5, color: '#64748B', marginBottom: 10, flexWrap: 'wrap',
        gap: 8,
      }}>
        <span>{policy.category}</span>
        <span>On screen: {formatSeconds(seconds)}</span>
      </div>

      {policy.summary && (
        <Notice tone="info">{policy.summary}</Notice>
      )}

      <div
        onScroll={(e) => {
          const el = e.currentTarget;
          if (el.scrollHeight - el.scrollTop - el.clientHeight < 40) {
            setAtEnd(true);
          }
        }}
        style={{
          whiteSpace: 'pre-wrap', fontSize: 14, lineHeight: 1.7,
          color: '#0F172A', background: '#fff', border: '1px solid #E2E8F0',
          borderRadius: 10, padding: 16, maxHeight: 440, overflow: 'auto',
        }}
      >
        {policy.body || 'This policy has no text. Tell the office.'}
      </div>

      {!atEnd && (
        <p style={{ fontSize: 12.5, color: '#B45309', margin: '10px 0 0' }}>
          Scroll to the end before you confirm.
        </p>
      )}

      <div style={{
        display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 16,
      }}>
        <PrimaryButton disabled={busy || !atEnd} onClick={() => finish(true)}>
          {busy ? 'Saving...' : 'I have read this policy'}
        </PrimaryButton>
        <SecondaryButton disabled={busy} onClick={() => finish(false)}>
          Close without confirming
        </SecondaryButton>
      </div>
      <p style={{ fontSize: 12, color: '#94A3B8', marginTop: 12 }}>
        Confirming records that you say you have read this policy, with the
        date and the version above. The time shown is how long this page was
        open on this device; it is not a measure of reading.
      </p>
    </PublicShell>
  );
}

/* --------------------------------------------------------------- signature */

/**
 * A signature drawn with a finger or a mouse.
 *
 * Supporting evidence, and labelled as such. The typed name is what binds,
 * so this is never required and an empty pad is never an error.
 */
function SignaturePad({ value, onChange }) {
  const canvasRef = useRef(null);
  const drawing = useRef(false);
  const marked = useRef(false);
  const [open, setOpen] = useState(false);

  const point = (e) => {
    const canvas = canvasRef.current;
    const rect = canvas.getBoundingClientRect();
    const t = e.touches ? e.touches[0] : e;
    return {
      x: (t.clientX - rect.left) * (canvas.width / rect.width),
      y: (t.clientY - rect.top) * (canvas.height / rect.height),
    };
  };

  const start = (e) => {
    e.preventDefault();
    const ctx = canvasRef.current.getContext('2d');
    const p = point(e);
    ctx.beginPath();
    ctx.moveTo(p.x, p.y);
    drawing.current = true;
  };

  const move = (e) => {
    if (!drawing.current) return;
    e.preventDefault();
    const ctx = canvasRef.current.getContext('2d');
    ctx.lineWidth = 2.5;
    ctx.lineCap = 'round';
    ctx.strokeStyle = '#0F172A';
    const p = point(e);
    ctx.lineTo(p.x, p.y);
    ctx.stroke();
    marked.current = true;
  };

  const end = () => {
    if (!drawing.current) return;
    drawing.current = false;
    if (marked.current) onChange(canvasRef.current.toDataURL('image/png'));
  };

  const clear = () => {
    const canvas = canvasRef.current;
    canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height);
    marked.current = false;
    onChange(null);
  };

  if (!open) {
    return (
      <div style={{ marginBottom: 14 }}>
        <SecondaryButton onClick={() => setOpen(true)}>
          Draw my signature as well (optional)
        </SecondaryButton>
        <p style={{ fontSize: 12, color: '#94A3B8', margin: '6px 0 0' }}>
          Not required. Your typed name above is the signature.
        </p>
      </div>
    );
  }

  return (
    <div style={{ marginBottom: 14 }}>
      <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 6 }}>
        Draw your signature (optional)
      </div>
      <canvas
        ref={canvasRef}
        width={600}
        height={180}
        onMouseDown={start}
        onMouseMove={move}
        onMouseUp={end}
        onMouseLeave={end}
        onTouchStart={start}
        onTouchMove={move}
        onTouchEnd={end}
        style={{
          width: '100%', height: 150, border: '1px dashed #94A3B8',
          borderRadius: 8, background: '#fff', touchAction: 'none',
          display: 'block',
        }}
      />
      <div style={{ display: 'flex', gap: 10, marginTop: 8, flexWrap: 'wrap' }}>
        <SecondaryButton onClick={clear}>Clear</SecondaryButton>
        <SecondaryButton onClick={() => { clear(); setOpen(false); }}>
          I will not draw one
        </SecondaryButton>
        {value && (
          <span style={{ fontSize: 12.5, color: '#15803D', alignSelf: 'center' }}>
            Drawing captured.
          </span>
        )}
      </div>
    </div>
  );
}

/* -------------------------------------------------------------------- scan */

function ScanUpload({ token, uploaded, onUploaded, onError }) {
  const [busy, setBusy] = useState(false);
  const inputRef = useRef(null);
  const base = `/candidate/${encodeURIComponent(token)}/offer/signed-copy`;

  if (uploaded) {
    return (
      <Notice tone="success">
        <strong>{uploaded.filename}</strong> received
        {` (${Math.round(uploaded.bytes / 1024)} KB).`}
        <div style={{ marginTop: 6, fontSize: 13 }}>{uploaded.note}</div>
      </Notice>
    );
  }

  return (
    <div style={{
      border: '1px solid #E2E8F0', borderRadius: 10, padding: 14,
      marginBottom: 16,
    }}>
      <p style={{ fontSize: 13.5, color: '#475569', margin: '0 0 12px' }}>
        If you would like to, print the letter, sign it by hand and upload a
        photograph or a scan. This is <strong>not required</strong> -- your
        typed signature has already accepted the offer. A photograph taken
        with your phone is fine, up to 12 MB.
      </p>
      <input
        ref={inputRef}
        type="file"
        accept="image/jpeg,image/png,image/heic,image/webp,application/pdf"
        style={{ fontSize: 14, marginBottom: 10, display: 'block' }}
      />
      <PrimaryButton
        disabled={busy}
        onClick={async () => {
          const file = inputRef.current?.files?.[0];
          if (!file) {
            onError('Choose a photograph or a PDF first.');
            return;
          }
          setBusy(true);
          try {
            onUploaded(await publicUpload(base, file));
            onError('');
          } catch (e) {
            onError(e.message);
          } finally {
            setBusy(false);
          }
        }}
      >
        {busy ? 'Uploading...' : 'Upload the signed copy'}
      </PrimaryButton>
    </div>
  );
}

/* ------------------------------------------------------------------ pieces */

function Step({ n, title }) {
  return (
    <h2 style={{
      fontSize: 13, textTransform: 'uppercase', letterSpacing: '0.06em',
      color: '#64748B', margin: '0 0 10px', display: 'flex',
      alignItems: 'center', gap: 8,
    }}>
      <span style={{
        display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
        width: 20, height: 20, borderRadius: 10, background: '#2E3192',
        color: '#fff', fontSize: 11.5, fontWeight: 800,
      }}>
        {n}
      </span>
      {title}
    </h2>
  );
}

export default OfferFlow;
