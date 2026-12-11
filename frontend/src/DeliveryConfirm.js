import React, { useCallback, useEffect, useRef, useState } from 'react';
import { authedFetch } from './utils/api';
import { color, naira, radius, space } from './ui/theme';
import { Banner, Btn } from './ui/kit';

/**
 * The marketer's screen, used standing at the customer's door.
 *
 * It shows only what is signed out to THIS person, and confirms a delivery
 * with something only the customer has: the QR code sent to them, or the
 * four digits that came with it.
 *
 * WHY NOT A SIGNATURE OR A PHOTO
 * ==============================
 * Both can be produced anywhere by the person delivering. A code the
 * customer was sent can only be obtained by reaching the customer. That is
 * the entire reason this screen exists.
 *
 * SCANNING IS THE CONVENIENCE, THE PIN IS THE GUARANTEE
 * =====================================================
 * The camera is used where the browser supports it. Where it does not --
 * an older phone, a denied camera, a cracked screen the customer cannot
 * show -- the four digits always work. The scanner is never the only way in,
 * so a delivery is never blocked by a device.
 */

async function req(url, opts) {
  const res = await authedFetch(url, opts);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = body.detail;
    throw new Error(typeof d === 'string' ? d : (d?.message || `Failed (${res.status})`));
  }
  return body;
}

const input = {
  width: '100%', padding: '10px 12px', borderRadius: radius.sm,
  border: `1px solid ${color.border}`, fontSize: 14,
};
const pinInput = {
  ...input, fontSize: 34, letterSpacing: 12, textAlign: 'center',
  fontWeight: 800, padding: '14px',
};

/**
 * Pull the token out of whatever the camera read.
 *
 * The customer's QR encodes the full link, so a scan returns a URL. Older
 * codes, or a pasted value, may be the bare token. Accept both rather than
 * failing on a trailing slash at somebody's doorstep.
 */
function tokenFrom(text) {
  const raw = (text || '').trim();
  if (!raw) return null;
  const m = raw.match(/\/d\/([A-Za-z0-9_-]{10,})/);
  if (m) return m[1];
  return /^[A-Za-z0-9_-]{10,}$/.test(raw) ? raw : null;
}

function Scanner({ onToken, onError, onClose }) {
  const boxRef = useRef(null);
  const [state, setState] = useState('starting');

  useEffect(() => {
    let stop = () => {};
    let cancelled = false;

    (async () => {
      try {
        // Loaded only when somebody taps Scan. It is a camera library of
        // some size, and most of the time nobody opens it -- making every
        // page load carry it would be paid by people who never scan.
        const mod = await import('html5-qrcode');
        if (cancelled) return;
        const { Html5Qrcode } = mod;
        const id = 'qr-reader-box';
        const scanner = new Html5Qrcode(id);
        stop = () => { try { scanner.stop(); } catch { /* already stopped */ } };
        await scanner.start(
          { facingMode: 'environment' },
          { fps: 10, qrbox: { width: 240, height: 240 } },
          (decoded) => {
            const t = tokenFrom(decoded);
            if (t) { stop(); onToken(t); }
          },
          () => { /* a frame without a code; not an error */ },
        );
        if (!cancelled) setState('running');
      } catch (e) {
        if (!cancelled) {
          setState('failed');
          onError?.(e?.message || 'The camera could not be opened.');
        }
      }
    })();

    return () => { cancelled = true; stop(); };
  }, [onToken, onError]);

  return (
    <div style={{ marginTop: space(1.5) }}>
      <div id="qr-reader-box" ref={boxRef}
           style={{ width: '100%', maxWidth: 320, margin: '0 auto',
                    borderRadius: radius.md, overflow: 'hidden' }} />
      {state === 'starting' && (
        <p style={{ fontSize: 12.5, color: color.textSecondary,
                    textAlign: 'center' }}>Opening the camera…</p>)}
      {state === 'failed' && (
        <Banner tone="warning" title="The camera is not available">
          Ask the customer to read you the four digits instead — that always
          works.
        </Banner>)}
      <div style={{ textAlign: 'center', marginTop: space(1) }}>
        <Btn size="sm" variant="secondary" onClick={onClose}>Stop scanning</Btn>
      </div>
    </div>
  );
}

function ConfirmDialog({ order, notify, onClose, onDone }) {
  const [mode, setMode] = useState('pin');
  const [pin, setPin] = useState('');
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const submit = useCallback(async ({ token, pinValue }) => {
    setBusy(true); setError(null);
    try {
      const r = await req(`/api/fulfilment/order/${order.sales_order_id}/deliver`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          token: token || null,
          pin: pinValue || null,
          recipient_name: name.trim() || null,
        }),
      });
      notify?.(r.note, 'success');
      onDone?.();
    } catch (e) { setError(e.message); setMode('pin'); }
    finally { setBusy(false); }
  }, [order, name, notify, onDone]);

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" style={{ maxWidth: 520, width: '95%' }}
           onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3 style={{ margin: 0 }}>Confirm delivery</h3>
          <Btn size="sm" variant="secondary" onClick={onClose}>Cancel</Btn>
        </div>
        <div className="modal-body">
          <div style={{ fontSize: 13.5, marginBottom: space(1.5) }}>
            <strong>{order.order_number}</strong> &middot; {order.customer}
            <div style={{ color: color.textSecondary, fontSize: 12.5 }}>
              {order.parcels || '?'} parcel(s) &middot; {order.address || 'no address'}
            </div>
          </div>

          {error && <Banner tone="danger" title="Not confirmed">{error}</Banner>}

          <Banner tone="info" title="Ask the customer for their code">
            They received it when the order was placed. Do not accept it from
            anyone but the person taking the goods.
          </Banner>

          <div style={{ display: 'flex', gap: 8, marginTop: space(1.5),
                        marginBottom: space(1.5) }}>
            {[['pin', 'Four digits'], ['scan', 'Scan their QR']].map(([k, l]) => (
              <button key={k} onClick={() => setMode(k)}
                      style={{ padding: '8px 14px', borderRadius: radius.sm,
                               fontSize: 13, cursor: 'pointer', flex: 1,
                               border: `1px solid ${mode === k ? color.royal : color.border}`,
                               background: mode === k ? color.royal : 'transparent',
                               color: mode === k ? '#fff' : color.text }}>
                {l}
              </button>
            ))}
          </div>

          {mode === 'pin' ? (
            <>
              <input style={pinInput} inputMode="numeric" maxLength={4}
                     autoFocus value={pin} placeholder="····"
                     onChange={(e) => setPin(e.target.value.replace(/\D/g, ''))} />
              <div style={{ marginTop: space(1.5) }}>
                <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 5 }}>
                  Who received it? (optional)
                </div>
                <input style={input} value={name} placeholder="Name of the person"
                       onChange={(e) => setName(e.target.value)} />
              </div>
              <div style={{ marginTop: space(2) }}>
                <Btn disabled={busy || pin.length < 4}
                     onClick={() => submit({ pinValue: pin })}>
                  {busy ? 'Confirming…' : 'Confirm delivery'}
                </Btn>
              </div>
            </>
          ) : (
            <Scanner onToken={(t) => submit({ token: t })}
                     onError={(m) => setError(m)}
                     onClose={() => setMode('pin')} />
          )}

          <div style={{ marginTop: space(1.5), fontSize: 11.5,
                        color: color.textMuted }}>
            Your name, the time and where you are standing are recorded with
            this confirmation.
          </div>
        </div>
      </div>
    </div>
  );
}

export default function DeliveryConfirm({ notify }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [confirming, setConfirming] = useState(null);
  const [failing, setFailing] = useState(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try { setData(await req('/api/fulfilment/board?mine=me&stage=handed_over')); }
    catch (e) { setError(e.message); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const markFailed = async () => {
    setBusy(true);
    try {
      const r = await req(`/api/fulfilment/order/${failing.sales_order_id}/failed`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: reason.trim() }),
      });
      notify?.(r.note, 'warning');
      setFailing(null); setReason(''); load();
    } catch (e) { notify?.(e.message, 'error'); }
    finally { setBusy(false); }
  };

  const items = data?.items || [];

  return (
    <div>
      {error && <Banner tone="danger" title="Could not load">{error}</Banner>}

      <div style={{ display: 'flex', gap: 8, alignItems: 'center',
                    marginBottom: space(2) }}>
        <div style={{ fontSize: 14 }}>
          <strong>{items.length}</strong> order{items.length === 1 ? '' : 's'} signed out to you
        </div>
        <Btn size="sm" variant="secondary" onClick={load}>Refresh</Btn>
      </div>

      {items.length === 0 && (
        <Banner tone="info" title="Nothing signed out to you">
          An order appears here once the store has handed it to you and you
          both entered your codes.
        </Banner>
      )}

      <div style={{ display: 'grid', gap: space(1.5),
                    gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))' }}>
        {items.map(r => (
          <div key={r.sales_order_id}
               style={{ border: `1px solid ${color.border}`,
                        borderRadius: radius.md, padding: space(1.5) }}>
            <div style={{ fontSize: 15, fontWeight: 700 }}>{r.customer}</div>
            <div style={{ fontSize: 12.5, color: color.textSecondary }}>
              {r.order_number} &middot; {r.parcels || '?'} parcel(s) &middot; {naira(r.total)}
            </div>
            <div style={{ fontSize: 12.5, marginTop: 6 }}>
              {r.address || 'no address recorded'}
            </div>
            {r.phone && (
              <a href={`tel:${r.phone}`}
                 style={{ fontSize: 12.5, color: color.royal }}>{r.phone}</a>
            )}
            {!r.code_issued && (
              <Banner tone="warning" title="No code issued">
                The customer has no delivery code. Ask the store to issue one
                before you set out.
              </Banner>
            )}
            {r.code_locked && (
              <Banner tone="danger" title="Code locked">
                Too many wrong tries. A supervisor must reissue it.
              </Banner>
            )}
            <div style={{ display: 'flex', gap: 8, marginTop: space(1.5),
                          flexWrap: 'wrap' }}>
              <Btn size="sm" onClick={() => setConfirming(r)}>Delivered</Btn>
              <Btn size="sm" variant="secondary"
                   onClick={() => { setFailing(r); setReason(''); }}>
                Could not deliver
              </Btn>
            </div>
          </div>
        ))}
      </div>

      {confirming && (
        <ConfirmDialog order={confirming} notify={notify}
                       onClose={() => setConfirming(null)}
                       onDone={() => { setConfirming(null); load(); }} />
      )}

      {failing && (
        <div className="modal-overlay" onClick={() => setFailing(null)}>
          <div className="modal" style={{ maxWidth: 480, width: '94%' }}
               onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <h3 style={{ margin: 0 }}>Could not deliver</h3>
              <Btn size="sm" variant="secondary" onClick={() => setFailing(null)}>
                Cancel
              </Btn>
            </div>
            <div className="modal-body">
              <Banner tone="warning" title="The goods are still yours">
                Recording a failed delivery does not hand them back. They stay
                signed out to you until the store receives them in.
              </Banner>
              <div style={{ marginTop: space(1.5) }}>
                <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 5 }}>
                  What happened?
                </div>
                <input style={input} value={reason} autoFocus
                       placeholder="Customer not around, refused, wrong address…"
                       onChange={(e) => setReason(e.target.value)} />
              </div>
              <div style={{ marginTop: space(2) }}>
                <Btn disabled={busy || reason.trim().length < 5}
                     onClick={markFailed}>
                  {busy ? 'Saving…' : 'Record it'}
                </Btn>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
