import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Banner, Btn, Card, Chip, DataTable, ErrorBox, SectionTitle, Skeleton } from './ui/kit';
import { color, radius, space } from './ui/theme';
import { authedFetch, openAuthed } from './utils/api';
import PhotoCapture from './PhotoCapture';

/**
 * Issuing, printing and withdrawing staff ID cards.
 *
 * The desk is arranged around the two questions a supervisor actually
 * arrives with: "who still has no card" and "is this card still good".
 * So the first tab is the roster with what is missing from each person,
 * not a list of cards -- a list of cards cannot tell you about the driver
 * who has never had one.
 */

const TABS = [
  ['roster', 'Staff & issue'],
  ['cards', 'Issued cards'],
  ['settings', 'Card settings'],
];

const STATUS_TONE = {
  valid: 'success', revoked: 'danger', expired: 'warning', none: 'neutral',
};

async function api(path, options) {
  const res = await authedFetch(`/api/idcards${path}`, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `Request failed (${res.status})`);
  return body;
}

function post(path, payload) {
  return api(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload || {}),
  });
}

/** A photo behind a bearer token cannot go in an <img src>, so fetch it. */
function Avatar({ staffId, size = 34, has }) {
  const [url, setUrl] = useState(null);
  useEffect(() => {
    if (!has || !staffId) return undefined;
    let revoked = false;
    let objectUrl = null;
    authedFetch(`/api/idcards/staff/${staffId}/photo?thumb=true`)
      .then((r) => (r.ok ? r.blob() : null))
      .then((b) => {
        if (!b || revoked) return;
        objectUrl = URL.createObjectURL(b);
        setUrl(objectUrl);
      })
      .catch(() => {});
    return () => { revoked = true; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [staffId, has]);

  return (
    <div style={{
      width: size, height: Math.round((size * 4) / 3), borderRadius: 5,
      background: url ? 'transparent' : color.bg, overflow: 'hidden',
      border: `1px solid ${color.border}`, flex: '0 0 auto',
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      fontSize: 9, color: color.textMuted,
    }}>
      {url ? <img src={url} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} /> : '—'}
    </div>
  );
}

export default function IdCards({ notify, currentUser }) {
  const [tab, setTab] = useState('roster');
  const [roster, setRoster] = useState(null);
  const [cards, setCards] = useState(null);
  const [groups, setGroups] = useState([]);
  const [settings, setSettings] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [issuing, setIssuing] = useState(null);
  const [photoFor, setPhotoFor] = useState(null);
  const [phoneFor, setPhoneFor] = useState(null);
  const [picked, setPicked] = useState({});

  const say = useCallback((msg, tone) => {
    if (notify) notify(msg, tone || 'success');
  }, [notify]);

  const load = useCallback(async () => {
    setError('');
    try {
      const [r, c, g, s] = await Promise.all([
        api('/roster'), api('/cards'), api('/groups'), api('/settings'),
      ]);
      setRoster(r); setCards(c); setGroups(g); setSettings(s);
    } catch (e) {
      setError(e.message);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const act = async (fn, okMsg) => {
    setBusy(true);
    setError('');
    try {
      await fn();
      if (okMsg) say(okMsg);
      await load();
    } catch (e) {
      setError(e.message);
      say(e.message, 'error');
    } finally {
      setBusy(false);
    }
  };

  const withoutPhoto = useMemo(
    () => (roster || []).filter((p) => !p.has_photo).length, [roster],
  );
  const withoutCard = useMemo(
    () => (roster || []).filter((p) => p.card_status === 'none').length, [roster],
  );
  const chosen = Object.keys(picked).filter((k) => picked[k]);

  return (
    <div>
      <div style={{ display: 'flex', gap: space(1), marginBottom: space(2), flexWrap: 'wrap' }}>
        {TABS.map(([key, label]) => (
          <Btn key={key} size="sm" variant={tab === key ? 'primary' : 'secondary'}
            onClick={() => setTab(key)}>{label}</Btn>
        ))}
        <div style={{ flex: 1 }} />
        <Btn size="sm" variant="ghost" icon="refresh" onClick={load}>Refresh</Btn>
      </div>

      {error && <div style={{ marginBottom: space(2) }}><ErrorBox msg={error} /></div>}

      {tab === 'roster' && (
        <>
          {(withoutPhoto > 0 || withoutCard > 0) && (
            <div style={{ marginBottom: space(2) }}>
              <Banner tone="info" title="Before a card can be printed">
                {withoutPhoto > 0 && <div>{withoutPhoto} {withoutPhoto === 1 ? 'person has' : 'people have'} no photograph. A card without a face is not an ID card, so issuing is blocked until one is taken.</div>}
                {withoutCard > 0 && <div>{withoutCard} {withoutCard === 1 ? 'person has' : 'people have'} no card yet.</div>}
                <div style={{ marginTop: 6, color: color.textSecondary }}>
                  Issuing a card allocates a permanent staff number, so it needs a live connection. It will not work offline.
                </div>
              </Banner>
            </div>
          )}

          <Card>
            <SectionTitle>Staff</SectionTitle>
            {!roster ? <Skeleton h={160} /> : (
              <DataTable
                cols={[
                  { key: 'photo', label: '' },
                  { key: 'name', label: 'Name' },
                  { key: 'position', label: 'Position' },
                  { key: 'phone', label: 'Contact' },
                  { key: 'staff_no', label: 'Staff ID' },
                  { key: 'card', label: 'Card' },
                  { key: 'do', label: '', align: 'right' },
                ]}
                rows={roster}
                empty="No active staff records."
                render={(r, c) => {
                  if (c.key === 'photo') return <Avatar staffId={r.id} has={r.has_photo} />;
                  if (c.key === 'phone') return (
                    (r.phone || '').trim()
                      ? <span style={{ fontSize: 13 }}>{r.phone}</span>
                      : (
                        <Btn size="sm" variant="ghost"
                          onClick={() => setPhoneFor(r)}>
                          Add phone
                        </Btn>
                      )
                  );
                  if (c.key === 'name') return <strong>{r.full_name}</strong>;
                  if (c.key === 'position') return r.position || '—';
                  if (c.key === 'staff_no') return r.staff_no || <span style={{ color: color.textMuted }}>not allocated</span>;
                  if (c.key === 'card') return <Chip tone={STATUS_TONE[r.card_status]}>{r.card_status === 'none' ? 'no card' : r.card_status}</Chip>;
                  return (
                    <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                      <Btn size="sm" variant="secondary" onClick={() => setPhotoFor(r)}>
                        {r.has_photo ? 'Photo' : 'Add photo'}
                      </Btn>
                      <Btn size="sm" disabled={!r.has_photo}
                        onClick={() => setIssuing({ ...r, group: r.suggested_group, role_label: r.position || '' })}>
                        {r.card_status === 'none' ? 'Issue card' : 'Re-issue'}
                      </Btn>
                    </div>
                  );
                }}
              />
            )}
          </Card>
        </>
      )}

      {tab === 'cards' && (
        <Card>
          <SectionTitle right={chosen.length > 0 && (
            <Btn size="sm" variant="accent" disabled={busy} onClick={async () => {
              setBusy(true);
              try {
                const res = await authedFetch('/api/idcards/sheet', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ card_ids: chosen }),
                });
                if (!res.ok) {
                  const b = await res.json().catch(() => ({}));
                  throw new Error(b.detail || 'The sheet could not be made.');
                }
                const url = URL.createObjectURL(await res.blob());
                if (!window.open(url, '_blank')) {
                  URL.revokeObjectURL(url);
                  throw new Error('Popup blocked. Allow popups to view the print sheet.');
                }
              } catch (e) {
                setError(e.message);
              } finally { setBusy(false); }
            }}>Print sheet ({chosen.length})</Btn>
          )}>Issued cards</SectionTitle>
          {cards && cards.some((r) => !r.has_contact) && (
            <Banner tone="warning"
              title={`${cards.filter((r) => !r.has_contact).length} card(s) `
                + 'would print with no contact number'}>
              Those staff have no phone on their record, so the card prints
              a dash where the number goes. Use <strong>Add phone</strong> in
              the Contact column, then print again &mdash; the card does{' '}
              <strong>not</strong> need reissuing, and reissuing would mint a
              new QR and stop any copy already in their wallet from
              verifying.
            </Banner>
          )}
          {!cards ? <Skeleton h={160} /> : (
            <DataTable
              cols={[
                { key: 'pick', label: '' },
                { key: 'staff_no', label: 'Staff ID' },
                { key: 'full_name', label: 'Name' },
                { key: 'role_label', label: 'Role' },
                { key: 'contact', label: 'Contact' },
                { key: 'status', label: 'Status' },
                { key: 'expires_on', label: 'Expires' },
                { key: 'do', label: '', align: 'right' },
              ]}
              rows={cards}
              empty="No cards have been issued yet."
              render={(r, c) => {
                if (c.key === 'pick') return (
                  <input type="checkbox" checked={!!picked[r.id]} disabled={r.status !== 'valid'}
                    onChange={(e) => setPicked({ ...picked, [r.id]: e.target.checked })} />
                );
                if (c.key === 'contact') return (
                  r.has_contact
                    ? <span style={{ fontSize: 13 }}>{r.contact}</span>
                    : (
                      <Btn size="sm" variant="ghost"
                        onClick={() => setPhoneFor({
                          id: r.staff_id, full_name: r.full_name,
                          staff_no: r.staff_no,
                        })}>
                        Add phone
                      </Btn>
                    )
                );
                if (c.key === 'status') return (
                  <div>
                    <Chip tone={STATUS_TONE[r.status]}>{r.status}</Chip>
                    {r.revoked_reason && (
                      <div style={{ fontSize: 11, color: color.textMuted, marginTop: 3 }}>{r.revoked_reason}</div>
                    )}
                  </div>
                );
                if (c.key === 'expires_on') return r.expires_on || '—';
                if (c.key === 'do') return (
                  <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                    <Btn size="sm" variant="secondary" disabled={busy}
                      onClick={() => openAuthed(`/api/idcards/cards/${r.id}/pdf`).catch((e) => setError(e.message))}>
                      Print
                    </Btn>
                    {r.status === 'valid' && (
                      <Btn size="sm" variant="danger" disabled={busy} onClick={() => {
                        const reason = window.prompt(
                          `Why is ${r.full_name}'s card being withdrawn?\n\n`
                          + 'It stops verifying immediately, and the reason is shown in the card history.');
                        if (reason && reason.trim()) {
                          act(() => post(`/cards/${r.id}/revoke`, { reason }), 'Card revoked.');
                        }
                      }}>Revoke</Btn>
                    )}
                  </div>
                );
                return r[c.key] || '—';
              }}
            />
          )}
        </Card>
      )}

      {tab === 'settings' && (
        <SettingsPanel settings={settings} busy={busy}
          onSave={(payload) => act(
            () => api('/settings', {
              method: 'PUT',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(payload),
            }),
            'Card settings saved.',
          )} />
      )}

      {phoneFor && (
        <PhoneDialog
          person={phoneFor}
          busy={busy}
          onClose={() => setPhoneFor(null)}
          onSave={async (phone) => {
            setBusy(true);
            try {
              const out = await api(`/staff/${phoneFor.id}/phone`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ phone }),
              });
              say(out.note, out.shared_with ? 'warning' : 'success');
              setPhoneFor(null);
              await load();
              return null;
            } catch (e) {
              return e.message;
            } finally {
              setBusy(false);
            }
          }} />
      )}

      {photoFor && (
        <Modal title={`Photograph — ${photoFor.full_name}`} onClose={() => setPhotoFor(null)}>
          <PhotoCapture
            onSave={async (payload) => {
              await post(`/staff/${photoFor.id}/photo`, { ...payload, source: 'admin' });
              setPhotoFor(null);
              say('Photograph saved.');
              load();
            }}
          />
        </Modal>
      )}

      {issuing && (
        <IssueDialog person={issuing} groups={groups} busy={busy}
          onClose={() => setIssuing(null)}
          onIssue={async (payload) => {
            const existing = issuing.card_status !== 'none';
            await act(async () => {
              const out = existing
                ? await post('/cards/reissue', { staff_id: issuing.id, reason: payload.reason })
                : await post('/cards/issue', {
                  staff_id: issuing.id, group: payload.group, role_label: payload.role_label,
                });
              setIssuing(null);
              say(`Card ${out.staff_no} issued.`);
            });
          }} />
      )}
    </div>
  );
}

function Modal({ title, children, onClose }) {
  return (
    <div style={{
      position: 'fixed', inset: 0, zIndex: 3000, background: 'rgba(15,23,42,0.5)',
      display: 'flex', alignItems: 'center', justifyContent: 'center', padding: space(2),
    }} onClick={onClose}>
      <div onClick={(e) => e.stopPropagation()} style={{
        background: '#fff', borderRadius: radius.lg, padding: space(3),
        width: '100%', maxWidth: 560, maxHeight: '88vh', overflow: 'auto',
      }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: space(2) }}>
          <div style={{ fontWeight: 700, fontSize: 16 }}>{title}</div>
          <Btn size="sm" variant="ghost" onClick={onClose}>Close</Btn>
        </div>
        {children}
      </div>
    </div>
  );
}

/**
 * The phone box.
 *
 * On this screen because this is the screen that reports the number
 * missing. Sending somebody to another module to fix a field this screen
 * complains about is how a complaint gets ignored -- nine of the fourteen
 * staff had no phone, and every one of their cards printed a dash.
 *
 * Saving does NOT reissue the card. The card prints the live number, so
 * the next print carries it; reissuing would derive a new QR and stop the
 * printed copy in their wallet from verifying, which is a serious thing to
 * do over a phone number. The dialog says so, because "update and reprint"
 * reads like it might need a new card.
 */
function PhoneDialog({ person, busy, onClose, onSave }) {
  const [phone, setPhone] = useState('');
  const [problem, setProblem] = useState('');

  const save = async () => {
    setProblem('');
    const err = await onSave(phone);
    if (err) setProblem(err);
  };

  return (
    <Modal title={`Contact number \u2014 ${person.full_name}`} onClose={onClose}>
      <Banner tone="info" title="This does not replace their card">
        The card prints whatever number is on the record at the time it is
        printed. Save this, print the card again, and the number is on it.
        The card is <strong>not</strong> reissued and its QR keeps working,
        so any copy already in their wallet still verifies.
      </Banner>

      <div style={{ marginTop: space(2) }}>
        <Label>Phone number</Label>
        <input
          value={phone}
          onChange={(e) => { setPhone(e.target.value); setProblem(''); }}
          onKeyDown={(e) => { if (e.key === 'Enter' && phone.trim()) save(); }}
          style={inputStyle}
          placeholder="0803 123 4567"
          inputMode="tel"
          autoComplete="off"
          autoFocus />
        <Note>
          11 digits starting 0, or +234 and 10 digits. Spaces, dashes and
          brackets are fine &mdash; paste it from your contacts if that is
          easier.
        </Note>
        {problem && (
          <div style={{ marginTop: space(1) }}>
            <Banner tone="danger" title="That number was not accepted">
              {problem}
            </Banner>
          </div>
        )}
      </div>

      <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: space(2) }}>
        <Btn variant="ghost" onClick={onClose}>Cancel</Btn>
        <Btn disabled={busy || !phone.trim()} onClick={save}>
          {busy ? 'Saving...' : 'Save the number'}
        </Btn>
      </div>
    </Modal>
  );
}


function IssueDialog({ person, groups, busy, onClose, onIssue }) {
  const replacing = person.card_status !== 'none';
  const [group, setGroup] = useState(person.group || 'ADM');
  const [role, setRole] = useState(person.role_label || '');
  const [reason, setReason] = useState('');
  const locked = !!person.staff_no;

  return (
    <Modal title={replacing ? `Replace card — ${person.full_name}` : `Issue card — ${person.full_name}`} onClose={onClose}>
      {replacing ? (
        <Banner tone="warning" title="This replaces the card they hold">
          {person.full_name} keeps staff number <strong>{person.staff_no}</strong>. The card
          they are carrying stops verifying the moment this one is issued, and its QR will
          read NOT VALID at any gate.
        </Banner>
      ) : (
        <Banner tone="info" title="The number is permanent">
          The staff number allocated now stays with this person through every replacement
          card. Choose the group carefully: it is the middle part of the number, and it is
          what other people will write in their gate books.
        </Banner>
      )}

      <div style={{ marginTop: space(2) }}>
        {!replacing && (
          <>
            <Label>Group</Label>
            <select value={group} disabled={locked} onChange={(e) => setGroup(e.target.value)} style={inputStyle}>
              {groups.map((g) => <option key={g.code} value={g.code}>{g.code} — {g.label}</option>)}
            </select>
            {locked && (
              <Note>Already allocated as {person.staff_no}; the group cannot change.</Note>
            )}

            <Label>Role as printed on the card</Label>
            <input value={role} onChange={(e) => setRole(e.target.value)} style={inputStyle}
              placeholder={person.position || 'e.g. Production Operator'} />
            <Note>Long titles shrink to fit. This is a snapshot: promoting them later does not rewrite a card already printed.</Note>
          </>
        )}

        {replacing && (
          <>
            <Label>Why is the card being replaced?</Label>
            <input value={reason} onChange={(e) => setReason(e.target.value)} style={inputStyle}
              placeholder="e.g. lost on site, damaged, name changed" />
            <Note>Recorded against the old card, and shown in its history.</Note>
          </>
        )}
      </div>

      <div style={{ display: 'flex', gap: space(1), marginTop: space(3), justifyContent: 'flex-end' }}>
        <Btn variant="secondary" onClick={onClose}>Cancel</Btn>
        <Btn disabled={busy || (replacing && !reason.trim())}
          onClick={() => onIssue({ group, role_label: role, reason })}>
          {replacing ? 'Replace card' : 'Issue card'}
        </Btn>
      </div>
    </Modal>
  );
}

function SettingsPanel({ settings, busy, onSave }) {
  const [form, setForm] = useState(settings || {});
  useEffect(() => { setForm(settings || {}); }, [settings]);
  if (!settings) return <Skeleton h={220} />;
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  return (
    <Card>
      <SectionTitle>What is printed on every card</SectionTitle>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(240px,1fr))', gap: space(2) }}>
        <div>
          <Label>Company name</Label>
          <input value={form.company_name || ''} onChange={set('company_name')} style={inputStyle} />
          <Label>Staff number prefix</Label>
          <input value={form.prefix || ''} onChange={set('prefix')} style={inputStyle} />
          <Note>Changing this does not renumber anybody. It only affects numbers allocated from now on.</Note>
          <Label>Signatory name</Label>
          <input value={form.signatory_name || ''} onChange={set('signatory_name')} style={inputStyle} />
          <Label>Signatory title</Label>
          <input value={form.signatory_title || ''} onChange={set('signatory_title')} style={inputStyle} />
        </div>
        <div>
          <Label>Tagline (back of the card)</Label>
          <textarea value={form.tagline || ''} onChange={set('tagline')} rows={3} style={inputStyle} />
          <Note>Three lines at most fit. Anything longer is cut, because the fourth line would run into the QR code.</Note>
          <Label>Footer line</Label>
          <input value={form.footer_line || ''} onChange={set('footer_line')} style={inputStyle} />
          <Label>How long a card is valid (months)</Label>
          <input type="number" min="1" max="120" value={form.validity_months || 12}
            onChange={(e) => setForm({ ...form, validity_months: Number(e.target.value) })} style={inputStyle} />
        </div>
      </div>

      <div style={{ marginTop: space(2), fontSize: 12.5, color: color.textSecondary }}>
        Logo: {settings.has_logo ? 'a custom logo is stored' : 'using the AstroBSM letterhead logo shipped with the app'}.
        {' '}Signature: {settings.has_signature ? 'stored' : 'using the signature image shipped with the app'}.
      </div>

      <div style={{ marginTop: space(3) }}>
        <Btn disabled={busy} onClick={() => onSave(form)}>Save card settings</Btn>
      </div>
    </Card>
  );
}

const inputStyle = {
  width: '100%', padding: '10px 12px', borderRadius: radius.md,
  border: `1px solid ${color.borderStrong}`, fontSize: 14,
  fontFamily: 'inherit', marginBottom: space(1), boxSizing: 'border-box',
};

function Label({ children }) {
  return (
    <div style={{
      fontSize: 11.5, fontWeight: 700, textTransform: 'uppercase',
      letterSpacing: '0.05em', color: color.textSecondary, marginBottom: 5, marginTop: space(1),
    }}>{children}</div>
  );
}

function Note({ children }) {
  return (
    <div style={{ fontSize: 11.5, color: color.textMuted, marginTop: -2, marginBottom: space(1) }}>{children}</div>
  );
}
