import React, { useCallback, useEffect, useState } from 'react';
import { authedFetch } from './utils/api';
import { color, naira, radius, space } from './ui/theme';
import { Banner, Btn } from './ui/kit';
import SetTransactionPin from './SetTransactionPin';

/**
 * The factory supervisor's screen: orders waiting, packed, and handed over.
 *
 * Three steps, in order, and the app will not let them be skipped:
 *
 *   1. ASSEMBLE   say how many parcels are packed
 *   2. HAND OVER  the supervisor AND the marketer each enter their own staff
 *                 code on this one screen, standing together
 *   3. the marketer confirms delivery at the customer, with the customer's
 *      own code -- that part happens on their phone, not here
 *
 * The handover needs two codes because a single person signing for goods
 * they are also carrying is not a handover, it is a note to self.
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
  ...input, fontSize: 26, letterSpacing: 6, textAlign: 'center',
  fontWeight: 700, padding: '12px',
};
const th = { textAlign: 'left', padding: '9px 10px', fontSize: 11.5,
             color: color.textSecondary, fontWeight: 600, whiteSpace: 'nowrap',
             borderBottom: `1px solid ${color.border}` };
const td = { padding: '9px 10px', fontSize: 13, verticalAlign: 'top',
             borderBottom: `1px solid ${color.border}` };

const STAGE_TONE = {
  awaiting_assembly: color.textMuted,
  assembled: color.info || '#2b6cb0',
  handed_over: color.warning || '#b26a00',
  delivered: color.success || '#2f855a',
  failed: color.danger,
  returned: color.danger,
};
const STAGE_LABEL = {
  awaiting_assembly: 'To pack', assembled: 'Packed',
  handed_over: 'With marketer', delivered: 'Delivered',
  failed: 'Failed', returned: 'Returned',
};

function Chip({ stage }) {
  return (
    <span style={{ background: STAGE_TONE[stage] || color.textMuted,
                   color: '#fff', padding: '3px 9px', borderRadius: 11,
                   fontSize: 10.5, fontWeight: 700, whiteSpace: 'nowrap' }}>
      {(STAGE_LABEL[stage] || stage).toUpperCase()}
    </span>
  );
}

/** Shown once, and never again — so it says so, loudly. */
function CodeDialog({ data, onClose }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" style={{ maxWidth: 560, width: '94%' }}
           onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3 style={{ margin: 0 }}>Delivery code for {data.order_number}</h3>
        </div>
        <div className="modal-body">
          <Banner tone="warning" title="Send this now">
            {data.warning}
          </Banner>

          <div style={{ textAlign: 'center', margin: `${space(2)} 0` }}>
            <div style={{ fontSize: 12, color: color.textSecondary }}>
              {data.customer}&rsquo;s four-digit code
            </div>
            <div style={{ fontSize: 52, fontWeight: 800, letterSpacing: 10,
                          color: color.royal, lineHeight: 1.2 }}>
              {data.pin}
            </div>
            <div style={{ fontSize: 11.5, color: color.textMuted }}>
              expires {String(data.expires_at).slice(0, 10)}
            </div>
          </div>

          {data.sent
            ? <Banner tone="success" title="Sent on WhatsApp">{data.note}</Banner>
            : <Banner tone="info" title="Not sent automatically">{data.note}</Banner>}

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap',
                        marginTop: space(1.5) }}>
            {data.whatsapp_url && (
              <a href={data.whatsapp_url} target="_blank" rel="noreferrer"
                 style={{ background: '#25D366', color: '#fff', padding: '10px 16px',
                          borderRadius: radius.sm, fontWeight: 600, fontSize: 13.5,
                          textDecoration: 'none' }}>
                Send on WhatsApp
              </a>)}
            <Btn size="sm" variant="secondary"
                 onClick={() => {
                   try {
                     navigator.clipboard.writeText(data.message);
                     setCopied(true);
                   } catch { /* clipboard blocked; the text is on screen */ }
                 }}>
              {copied ? 'Copied' : 'Copy the message'}
            </Btn>
            <Btn size="sm" variant="secondary" onClick={onClose}>Done</Btn>
          </div>

          <div style={{ marginTop: space(1.5), fontSize: 11.5,
                        color: color.textMuted }}>
            The customer is told in this message not to give the code to
            anybody until the goods are in their hands.
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * The handover: two people, two halves each, one screen.
 *
 * The staff code identifies; the six-digit PIN authorises. The code is
 * four digits that each person types into the attendance screen in front
 * of whoever is standing there, so on its own it cannot mean "and I agree
 * to release these goods".
 */
function HandoverDialog({ order, notify, onClose, onDone }) {
  const [releaser, setReleaser] = useState('');
  const [releaserPin, setReleaserPin] = useState('');
  const [receiver, setReceiver] = useState('');
  const [receiverPin, setReceiverPin] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const digits = (v, n) => v.replace(/\D/g, '').slice(0, n);

  const go = async () => {
    setBusy(true); setError(null);
    try {
      const r = await req(
        `/api/fulfilment/order/${order.sales_order_id}/handover`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ releaser_code: releaser.trim(),
                                 receiver_code: receiver.trim(),
                                 releaser_pin: releaserPin,
                                 receiver_pin: receiverPin }),
        });
      notify?.(r.note, 'success');
      onDone?.();
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  };

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" style={{ maxWidth: 560, width: '94%' }}
           onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3 style={{ margin: 0 }}>Hand over {order.order_number}</h3>
          <Btn size="sm" variant="secondary" onClick={onClose}>Cancel</Btn>
        </div>
        <div className="modal-body">
          <div style={{ fontSize: 13.5, marginBottom: space(1.5) }}>
            <strong>{order.parcels || '?'} parcel(s)</strong> for{' '}
            <strong>{order.customer}</strong>
            <div style={{ color: color.textSecondary, fontSize: 12.5 }}>
              {order.address || 'no address recorded'}
            </div>
          </div>

          {error && <Banner tone="danger" title="Not recorded">{error}</Banner>}

          <Banner tone="info" title="Both people, standing here, now">
            Each person enters their staff code — the four digits they clock
            in with — and then their own six-digit PIN, which nobody else
            knows. The time and the place are recorded with it.
          </Banner>

          <div style={{ display: 'grid', gap: space(1.5),
                        gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))',
                        marginTop: space(1.5) }}>
            <div>
              <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 5 }}>
                Releasing it — store
              </div>
              <input style={pinInput} inputMode="numeric" maxLength={4}
                     autoFocus value={releaser} placeholder="····"
                     aria-label="Store staff code"
                     onChange={(e) => setReleaser(digits(e.target.value, 4))} />
              <div style={{ fontSize: 11, color: color.textMuted,
                            margin: '4px 0 5px' }}>
                staff code
              </div>
              <input style={{ ...pinInput, letterSpacing: 8 }} type="password"
                     inputMode="numeric" maxLength={6} value={releaserPin}
                     placeholder="······" autoComplete="off"
                     aria-label="Store secret PIN"
                     onChange={(e) => setReleaserPin(digits(e.target.value, 6))} />
              <div style={{ fontSize: 11, color: color.textMuted,
                            marginTop: 4 }}>
                their own 6-digit PIN
              </div>
            </div>
            <div>
              <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 5 }}>
                Receiving it — marketer
              </div>
              <input style={pinInput} inputMode="numeric" maxLength={4}
                     value={receiver} placeholder="····"
                     aria-label="Marketer staff code"
                     onChange={(e) => setReceiver(digits(e.target.value, 4))} />
              <div style={{ fontSize: 11, color: color.textMuted,
                            margin: '4px 0 5px' }}>
                staff code
              </div>
              <input style={{ ...pinInput, letterSpacing: 8 }} type="password"
                     inputMode="numeric" maxLength={6} value={receiverPin}
                     placeholder="······" autoComplete="off"
                     aria-label="Marketer secret PIN"
                     onChange={(e) => setReceiverPin(digits(e.target.value, 6))} />
              <div style={{ fontSize: 11, color: color.textMuted,
                            marginTop: 4 }}>
                their own 6-digit PIN
              </div>
            </div>
          </div>

          <div style={{ marginTop: space(2) }}>
            <Btn disabled={busy || releaser.length < 4 || receiver.length < 4
                           || releaserPin.length !== 6
                           || receiverPin.length !== 6}
                 onClick={go}>
              {busy ? 'Recording…' : 'Confirm the handover'}
            </Btn>
          </div>
          <div style={{ marginTop: space(1), fontSize: 11.5,
                        color: color.textMuted }}>
            From this moment the goods are signed out to the marketer, and
            stay that way until the customer&rsquo;s own code is used.
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * Who can actually sign for goods.
 *
 * Most of the factory has no login: three accounts cover twelve people.
 * So "everybody has set a PIN" is not something that happens on its own
 * at sign-in -- somebody has to see who is still missing one and hand
 * them the device. Finding that out at the loading bay with a lorry
 * waiting is the failure this panel exists to prevent.
 */
function PinRoster({ notify, onSetFor }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [resetting, setResetting] = useState(null);
  const [temp, setTemp] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try { setData(await req('/api/auth/transaction-pin/staff')); }
    catch (e) { setError(e.message); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const doReset = async () => {
    setBusy(true);
    try {
      await req('/api/auth/transaction-pin/reset', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ staff_id: resetting.staff_id,
                               temporary_pin: temp }),
      });
      notify?.(`${resetting.name} must change this PIN at next use.`,
               'success');
      setResetting(null); setTemp(''); load();
    } catch (e) { notify?.(e.message, 'error'); }
    finally { setBusy(false); }
  };

  // The button comes first and is never gated. The list is admin-only,
  // but the person who most needs to SET a PIN is the storeman who cannot
  // see the list -- hiding the button behind it would have left exactly
  // the wrong people locked out.
  const setButton = (
    <div style={{ display: 'flex', gap: 8, margin: `${space(2)} 0` }}>
      <Btn size="sm" onClick={onSetFor}>Set a PIN</Btn>
      <Btn size="sm" variant="secondary" onClick={load}>Refresh</Btn>
    </div>
  );

  if (error) {
    return (
      <div>
        <Banner tone="info" title="Setting your own PIN">
          You need your staff code and six digits only you know. The full
          list of who has set one is an administrator's view.
        </Banner>
        {setButton}
      </div>
    );
  }
  if (!data) return <div style={{ fontSize: 13 }}>Loading…</div>;

  const missing = (data.items || []).filter((r) => !r.has_pin);

  return (
    <div>
      {missing.length > 0 ? (
        <Banner tone="warning"
                title={`${missing.length} of ${data.total} cannot sign for goods yet`}>
          A handover needs the staff code AND the six-digit PIN from both
          people. Until these have set one, they cannot release or receive
          anything. Hand them the device and use “Set a PIN”.
        </Banner>
      ) : (
        <Banner tone="success" title="Everybody has a PIN">
          All {data.total} active staff can sign for goods.
        </Banner>
      )}

      {setButton}

      <div style={{ overflowX: 'auto' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead><tr>
            <th style={th}>Name</th>
            <th style={th}>Position</th>
            <th style={th}>PIN</th>
            <th style={th}>Last used</th>
            <th style={th} />
          </tr></thead>
          <tbody>
            {(data.items || []).map((r) => (
              <tr key={r.staff_id}>
                <td style={td}>{r.name}</td>
                <td style={{ ...td, color: color.textSecondary }}>
                  {r.position || '—'}
                </td>
                <td style={td}>
                  {!r.has_pin
                    ? <span style={{ color: color.danger, fontWeight: 600 }}>
                        Not set
                      </span>
                    : r.locked
                      ? <span style={{ color: color.danger }}>Locked</span>
                      : r.must_change
                        ? <span style={{ color: color.warning || '#b26a00' }}>
                            Temporary
                          </span>
                        : <span style={{ color: color.success || '#2f855a' }}>
                            Set
                          </span>}
                </td>
                <td style={{ ...td, color: color.textSecondary }}>
                  {r.last_used_at
                    ? new Date(r.last_used_at).toLocaleDateString()
                    : '—'}
                </td>
                <td style={td}>
                  <Btn size="sm" variant="secondary"
                       onClick={() => { setResetting(r); setTemp(''); }}>
                    {r.has_pin ? 'Reset' : 'Issue temporary'}
                  </Btn>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {resetting && (
        <div style={{ position: 'fixed', inset: 0,
                      background: 'rgba(15,23,42,0.5)', display: 'flex',
                      alignItems: 'center', justifyContent: 'center',
                      zIndex: 4000, padding: 16 }}>
          <div style={{ background: '#fff', borderRadius: radius.lg,
                        width: 'min(400px, 100%)', padding: space(3) }}>
            <h3 style={{ margin: 0, fontSize: 16 }}>
              Temporary PIN for {resetting.name}
            </h3>
            <p style={{ fontSize: 13, color: color.textSecondary,
                        lineHeight: 1.55 }}>
              You are typing this, so it is not a secret. {resetting.name}
              {' '}will be made to change it the first time they sign in.
              Say it to them and to nobody else.
            </p>
            <input style={pinInput} inputMode="numeric" autoFocus
                   value={temp} maxLength={6}
                   onChange={(e) => setTemp(
                     e.target.value.replace(/\D/g, '').slice(0, 6))}
                   placeholder="······" />
            <div style={{ display: 'flex', gap: 8, marginTop: space(2),
                          justifyContent: 'flex-end' }}>
              <Btn variant="secondary" onClick={() => setResetting(null)}>
                Cancel
              </Btn>
              <Btn disabled={busy || temp.length !== 6} onClick={doReset}>
                {busy ? 'Saving…' : 'Issue it'}
              </Btn>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function DispatchDesk({ notify }) {
  const [tab, setTab] = useState('to_pack');
  const [waiting, setWaiting] = useState(null);
  const [flight, setFlight] = useState(null);
  const [error, setError] = useState(null);
  const [packing, setPacking] = useState(null);
  const [parcels, setParcels] = useState('1');
  const [busy, setBusy] = useState(false);
  const [handover, setHandover] = useState(null);
  const [code, setCode] = useState(null);
  const [pinFor, setPinFor] = useState(false);
  // Bumped when the PIN dialog closes, so the roster re-reads rather than
  // showing "Not set" for somebody who just set one in front of you.
  const [pinSeq, setPinSeq] = useState(0);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [a, b] = await Promise.all([
        req('/api/fulfilment/awaiting-assembly'),
        req('/api/fulfilment/board'),
      ]);
      setWaiting(a); setFlight(b);
    } catch (e) { setError(e.message); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const doAssemble = async () => {
    setBusy(true);
    try {
      await req(`/api/fulfilment/order/${packing.sales_order_id}/assemble`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ parcel_count: Number(parcels) || 1 }),
      });
      notify?.(`${packing.order_number} packed.`, 'success');
      setPacking(null); setParcels('1'); load();
    } catch (e) { notify?.(e.message, 'error'); }
    finally { setBusy(false); }
  };

  const issue = async (row) => {
    try {
      setCode(await req(
        `/api/fulfilment/order/${row.sales_order_id}/issue-code`,
        { method: 'POST' }));
      load();
    } catch (e) {
      // A code already exists; offer to replace it rather than dead-end.
      if (/already exists/i.test(e.message)) {
        if (window.confirm('A code was already issued for this order. '
          + 'Reissue it? The old one stops working immediately.')) {
          try {
            setCode(await req(
              `/api/fulfilment/order/${row.sales_order_id}/issue-code?reissue=true`,
              { method: 'POST' }));
            load();
          } catch (e2) { notify?.(e2.message, 'error'); }
        }
      } else { notify?.(e.message, 'error'); }
    }
  };

  const inFlight = (flight?.items || []);

  return (
    <div>
      {error && <Banner tone="danger" title="Could not load">{error}</Banner>}

      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap',
                    marginBottom: space(2), alignItems: 'center' }}>
        {[['to_pack', `To pack${waiting ? ` (${waiting.count})` : ''}`],
          ['in_flight', `In flight${flight ? ` (${flight.count})` : ''}`],
          ['pins', 'Who can sign']
        ].map(([k, label]) => (
          <button key={k} onClick={() => setTab(k)}
                  style={{ padding: '7px 14px', borderRadius: radius.sm,
                           fontSize: 13, cursor: 'pointer',
                           border: `1px solid ${tab === k ? color.royal : color.border}`,
                           background: tab === k ? color.royal : 'transparent',
                           color: tab === k ? '#fff' : color.text }}>
            {label}
          </button>
        ))}
        <Btn size="sm" variant="secondary" onClick={load}>Refresh</Btn>
      </div>

      {tab === 'to_pack' && waiting && (
        <>
          <Banner tone="info" title="Oldest first">
            The queue is a queue. An order placed on Monday is packed before a
            bigger one placed on Tuesday.
          </Banner>
          <div style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse' }}>
              <thead><tr>
                <th style={th}>Order</th><th style={th}>Customer</th>
                <th style={th}>Waiting</th>
                <th style={{ ...th, textAlign: 'right' }}>Value</th>
                <th style={th}>Lines</th><th style={th}>Action</th>
              </tr></thead>
              <tbody>
                {waiting.items.map(r => (
                  <tr key={r.sales_order_id}>
                    <td style={td}><strong>{r.order_number}</strong></td>
                    <td style={td}>
                      {r.customer}
                      <div style={{ fontSize: 11.5, color: color.textMuted }}>
                        {r.address || '—'}
                      </div>
                    </td>
                    <td style={{ ...td, color: r.waiting_days > 7 ? color.danger : color.text }}>
                      {r.waiting_days}d
                    </td>
                    <td style={{ ...td, textAlign: 'right' }}>{naira(r.total)}</td>
                    <td style={td}>{r.lines}</td>
                    <td style={td}>
                      <Btn size="sm" onClick={() => { setPacking(r); setParcels('1'); }}>
                        Pack it
                      </Btn>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {waiting.items.length === 0 && (
            <p style={{ color: color.textSecondary }}>Nothing waiting to be packed.</p>
          )}
        </>
      )}

      {tab === 'in_flight' && flight && (
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead><tr>
              <th style={th}>Order</th><th style={th}>Customer</th>
              <th style={th}>Stage</th><th style={th}>Parcels</th>
              <th style={th}>Who has it</th><th style={th}>Customer code</th>
              <th style={th}>Action</th>
            </tr></thead>
            <tbody>
              {inFlight.map(r => (
                <tr key={r.sales_order_id}>
                  <td style={td}><strong>{r.order_number}</strong></td>
                  <td style={td}>{r.customer}</td>
                  <td style={td}><Chip stage={r.stage} /></td>
                  <td style={td}>{r.parcels || '—'}</td>
                  <td style={td}>
                    {r.received_by || r.assembled_by || '—'}
                    {r.released_by && (
                      <div style={{ fontSize: 11, color: color.textMuted }}>
                        from {r.released_by}
                      </div>)}
                  </td>
                  <td style={td}>
                    {r.code_locked
                      ? <span style={{ color: color.danger, fontSize: 12 }}>locked</span>
                      : r.code_used
                        ? <span style={{ color: color.success, fontSize: 12 }}>used</span>
                        : r.code_issued
                          ? <span style={{ color: color.textSecondary, fontSize: 12 }}>issued</span>
                          : <span style={{ color: color.danger, fontSize: 12 }}>none yet</span>}
                  </td>
                  <td style={td}>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      {r.stage === 'assembled' && (
                        <Btn size="sm" onClick={() => setHandover(r)}>Hand over</Btn>
                      )}
                      {!r.code_used && (
                        <Btn size="sm" variant="secondary" onClick={() => issue(r)}>
                          {r.code_issued ? 'Reissue code' : 'Issue code'}
                        </Btn>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {inFlight.length === 0 && (
            <p style={{ color: color.textSecondary }}>Nothing in flight.</p>
          )}
        </div>
      )}

      {/* ---- pack ---- */}
      {packing && (
        <div className="modal-overlay" onClick={() => setPacking(null)}>
          <div className="modal" style={{ maxWidth: 460, width: '94%' }}
               onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <h3 style={{ margin: 0 }}>Pack {packing.order_number}</h3>
              <Btn size="sm" variant="secondary" onClick={() => setPacking(null)}>
                Cancel
              </Btn>
            </div>
            <div className="modal-body">
              <div style={{ fontSize: 13.5, marginBottom: space(1.5) }}>
                <strong>{packing.customer}</strong> &middot; {naira(packing.total)}
                <div style={{ color: color.textSecondary, fontSize: 12.5 }}>
                  {packing.lines} line(s) on this order
                </div>
              </div>
              <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 5 }}>
                How many parcels?
              </div>
              <input style={input} inputMode="numeric" value={parcels} autoFocus
                     onChange={(e) => setParcels(e.target.value)} />
              <div style={{ fontSize: 11.5, color: color.textMuted,
                            marginTop: 6 }}>
                The marketer signs for this number, so count it before you
                type it.
              </div>
              <div style={{ marginTop: space(2) }}>
                <Btn disabled={busy} onClick={doAssemble}>
                  {busy ? 'Saving…' : 'Mark packed'}
                </Btn>
              </div>
            </div>
          </div>
        </div>
      )}

      {tab === 'pins' && (
        <PinRoster key={pinSeq} notify={notify}
                   onSetFor={() => setPinFor(true)} />
      )}

      {pinFor && (
        <SetTransactionPin
          state={{ needs_staff_code: true, is_set: false }}
          onDefer={() => { setPinFor(false); setPinSeq((n) => n + 1); }}
          onDone={() => { setPinFor(false); setPinSeq((n) => n + 1); }} />
      )}

      {handover && (
        <HandoverDialog order={handover} notify={notify}
                        onClose={() => setHandover(null)}
                        onDone={() => { setHandover(null); load(); }} />
      )}
      {code && <CodeDialog data={code} onClose={() => setCode(null)} />}
    </div>
  );
}
