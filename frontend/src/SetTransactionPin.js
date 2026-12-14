import React, { useEffect, useRef, useState } from 'react';
import { authedFetch } from './utils/api';
import { color, radius, space } from './ui/theme';
import { Banner, Btn } from './ui/kit';

/**
 * Choosing the six digits that authorise a transaction.
 *
 * WHY THIS IS NOT THE STAFF CODE
 * The staff code is four digits, unique across the company, and typed into
 * the attendance screen in front of whoever is standing there. It says WHO
 * somebody is. It cannot also say "and I agree to release these goods",
 * because anyone who has watched that person clock in can produce it.
 *
 * Shown at sign-in until it is set. "Not now" defers to the next sign-in
 * rather than hiding it for good — somebody who never sets one cannot
 * release goods, and finding that out at the loading bay is worse than
 * being asked twice.
 */
export default function SetTransactionPin({ state, onDone, onDefer }) {
  const [pin, setPin] = useState('');
  const [confirm, setConfirm] = useState('');
  const [current, setCurrent] = useState('');
  const [staffCode, setStaffCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [done, setDone] = useState(null);
  const [waiting, setWaiting] = useState(null);
  const first = useRef(null);

  const changing = state?.is_set && !state?.must_change;
  // Most of the factory has no login of its own: three accounts cover
  // twelve people. So the account cannot say whose PIN this is -- the
  // staff code has to.
  const needsCode = !!state?.needs_staff_code;

  useEffect(() => { first.current?.focus(); }, []);

  const digits = (v) => v.replace(/\D/g, '').slice(0, 6);

  const submit = async (e) => {
    e?.preventDefault();
    setError(null);
    if (needsCode && staffCode.length < 4) {
      return setError('Enter the staff code this PIN is for — the four '
                      + 'digits you clock in with.');
    }
    if (pin.length !== 6) return setError('The PIN is exactly six digits.');
    if (pin !== confirm) return setError('The two PINs do not match.');
    setBusy(true);
    try {
      const res = await authedFetch('/api/auth/transaction-pin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          pin, confirm, current_pin: changing ? current : null,
          staff_code: needsCode ? staffCode : null,
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(
          typeof body.detail === 'string' ? body.detail
            : (body.detail?.[0]?.msg || 'That PIN was not accepted.'));
      }
      if (needsCode) {
        // One person at the terminal often sets PINs for the whole
        // shift queued behind them. Clear the form, keep the dialog.
        setDone(body.staff_name || body.name || 'That staff member');
        if (typeof body.staff_without_pin === 'number') {
          setWaiting(body.staff_without_pin);
        }
        setPin(''); setConfirm(''); setStaffCode(''); setCurrent('');
        first.current?.focus();
      } else {
        onDone?.(body);
      }
    } catch (err) {
      setError(err.message);
      setPin(''); setConfirm('');
      first.current?.focus();
    } finally {
      setBusy(false);
    }
  };

  const box = {
    width: '100%', fontSize: 26, letterSpacing: 12, textAlign: 'center',
    padding: '11px 10px', borderRadius: radius.sm,
    border: `1px solid ${color.border}`, fontVariantNumeric: 'tabular-nums',
    boxSizing: 'border-box',
  };
  const label = {
    display: 'block', fontSize: 12.5, color: color.textSecondary,
    marginBottom: 5, letterSpacing: 0.2,
  };

  return (
    <div style={{
      position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.55)',
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      zIndex: 4000, padding: 16,
    }}>
      <form onSubmit={submit} style={{
        background: '#fff', borderRadius: radius.lg, width: 'min(440px, 100%)',
        maxHeight: '92vh', overflowY: 'auto',
        boxShadow: '0 18px 50px rgba(15,23,42,0.3)',
      }}>
        <div style={{ padding: `${space(3)} ${space(3)} ${space(2)}` }}>
          <h2 style={{ margin: 0, fontSize: 18 }}>
            {state?.must_change ? 'Change your transaction PIN'
              : changing ? 'Change your transaction PIN'
                : 'Set your transaction PIN'}
          </h2>
          <p style={{ margin: '8px 0 0', fontSize: 13.5, color: color.textSecondary,
                      lineHeight: 1.55 }}>
            Your staff code says who you are — and everyone who has watched
            you clock in knows it. These six digits are the part only you
            know. You will be asked for both whenever you release or
            receive goods.
            {needsCode && ' This login is shared, so say which staff code '
              + 'the PIN belongs to. Type your own code and let nobody '
              + 'watch the six digits.'}
          </p>
        </div>

        <div style={{ padding: `0 ${space(3)} ${space(3)}` }}>
          {state?.must_change && (
            <Banner tone="warning" title="This PIN was issued to you">
              An administrator set the PIN you have been using, so it is not
              a secret. Choose your own now.
            </Banner>
          )}
          {error && <Banner tone="danger" title="Not accepted">{error}</Banner>}
          {done && (
            <Banner tone="success" title="PIN set">
              {done} can now release and receive goods.
              {waiting > 0 && ` ${waiting} ${waiting === 1 ? 'person is'
                : 'people are'} still without one — hand the device over `
                + 'and do theirs.'}
            </Banner>
          )}

          {needsCode && (
            <div style={{ marginBottom: space(2) }}>
              <label style={label}>Staff code — the four digits you clock
                in with</label>
              <input ref={first} inputMode="numeric" autoComplete="off"
                     value={staffCode}
                     onChange={(e) => setStaffCode(
                       e.target.value.replace(/\D/g, '').slice(0, 8))}
                     style={{ ...box, letterSpacing: 10, fontSize: 22 }}
                     placeholder="····" />
            </div>
          )}

          {changing && (
            <div style={{ marginBottom: space(2) }}>
              <label style={label}>Your current PIN</label>
              <input ref={needsCode ? undefined : first} type="password"
                     inputMode="numeric"
                     autoComplete="off" value={current}
                     onChange={(e) => setCurrent(digits(e.target.value))}
                     style={box} placeholder="······" />
            </div>
          )}

          <div style={{ marginBottom: space(2) }}>
            <label style={label}>New PIN — six digits</label>
            <input ref={changing || needsCode ? undefined : first}
                   type="password"
                   inputMode="numeric" autoComplete="new-password"
                   value={pin}
                   onChange={(e) => setPin(digits(e.target.value))}
                   style={box} placeholder="······" />
          </div>

          <div style={{ marginBottom: space(2) }}>
            <label style={label}>Type it again</label>
            <input type="password" inputMode="numeric"
                   autoComplete="new-password" value={confirm}
                   onChange={(e) => setConfirm(digits(e.target.value))}
                   style={box} placeholder="······" />
          </div>

          <div style={{ fontSize: 12.5, color: color.textSecondary,
                        background: '#f8fafc', borderRadius: radius.sm,
                        padding: '10px 12px', lineHeight: 1.6 }}>
            Not your staff code, not your date of birth, not six of the same
            digit and not a run like 123456. Those are the ones that get
            guessed. <strong>Do not write it down and do not tell anybody,
            including a manager.</strong>
          </div>

          <div style={{ display: 'flex', gap: 8, marginTop: space(3),
                        justifyContent: 'flex-end' }}>
            {!state?.must_change && onDefer && (
              <Btn variant="secondary" type="button" onClick={onDefer}
                   disabled={busy}>
                {done ? 'Done for now' : 'Not now'}
              </Btn>
            )}
            <Btn type="submit" disabled={busy || pin.length !== 6
                                         || confirm.length !== 6
                                         || (needsCode
                                             && staffCode.length < 4)}>
              {busy ? 'Saving…'
                : needsCode ? 'Set this PIN' : 'Set my PIN'}
            </Btn>
          </div>

          {!state?.must_change && onDefer && (
            <p style={{ fontSize: 12, color: color.textSecondary, margin: '10px 0 0',
                        textAlign: 'right' }}>
              You will be asked again next time you sign in, and you cannot
              release goods until it is set.
            </p>
          )}
        </div>
      </form>
    </div>
  );
}
