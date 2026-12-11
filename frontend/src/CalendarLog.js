/**
 * Company Calendar -- recording what actually happened.
 *
 * DRAFT, THEN SUBMIT, THEN APPROVE
 * ================================
 * A draft is the author's own working copy and can be saved half-finished as
 * many times as they like. Submitting moves it into an append-only table,
 * after which it cannot be edited by anybody -- so the form says so above the
 * button, and the button says "Submit" rather than "Save".
 *
 * THE FORM COMES FROM THE SERVER
 * ==============================
 * Which figures a board meeting records and which an outreach records is
 * decided in calendar_logs.py and arrives as `form.fields`. Nothing about any
 * of the fourteen forms is written here. If the field list were duplicated in
 * this file, the screen would collect figures the server then refuses, and
 * the person typing would be the one who found out.
 *
 * WHAT IS NOT COLLECTED ABOUT PATIENTS
 * ====================================
 * The outreach form counts people. There is no field for a patient's name,
 * age, phone number or diagnosis, and the attendee list is for the STAFF who
 * went -- which is what its label says on the screen. That is the Nigeria
 * Data Protection Act 2023 position the module was built to: counts by
 * default, and no quiet box that a name fits in.
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { authedFetch } from './utils/api';
import { Banner, Btn, Card, Chip, DataTable, ErrorBox, Icon, KpiCard, SectionTitle, SkeletonCards } from './ui/kit';
import { color, font, radius, space } from './ui/theme';
import { Field, categoryColour, inputStyle, linkStyle, pretty, selectStyle, sentence, timeRange } from './CalendarBits';

const OUTCOME_LABEL = {
  held_as_planned: 'Held as planned',
  held_with_changes: 'Held, with changes',
  postponed: 'Postponed',
  cancelled: 'Did not happen',
};

const OUTCOME_TONE = {
  held_as_planned: 'success',
  held_with_changes: 'info',
  postponed: 'warning',
  cancelled: 'danger',
};

/**
 * One place where a failed call becomes a sentence.
 *
 * The API writes its refusals for the person reading them -- "Quorum met is
 * required", "That is a Saturday" -- so the detail is shown as it arrives
 * rather than replaced with a generic failure message.
 */
async function call(url, { method = 'GET', body } = {}) {
  const res = await authedFetch(url, {
    method,
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  let data = null;
  try { data = await res.json(); } catch { data = null; }
  if (!res.ok) {
    throw new Error((data && (data.detail || data.message))
      || `That did not work (${res.status}).`);
  }
  return data;
}

const numOrNull = (value) => {
  if (value === '' || value === null || value === undefined) return null;
  const n = Number(String(value).replace(/,/g, '').trim());
  return Number.isFinite(n) ? n : null;
};

/* ------------------------------------------------------------------------ */
/* Log an outcome                                                            */
/* ------------------------------------------------------------------------ */

const BLANK = {
  held_on: '', actual_start: '', actual_end: '', outcome: '',
  attendance_count: '', attendees: '', summary: '', decisions: '',
};

export function LogOutcome({ eventId, onChanged }) {
  const [state, setState] = useState(null);
  const [roles, setRoles] = useState([]);
  const [v, setV] = useState(BLANK);
  const [kpi, setKpi] = useState({});
  const [items, setItems] = useState([]);
  const [files, setFiles] = useState([]);
  const [busy, setBusy] = useState('');
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [approveNote, setApproveNote] = useState('');

  const load = useCallback(async () => {
    setErr(''); setMsg('');
    try {
      const data = await call(`/api/calendar/events/${eventId}/log`);
      setState(data);
      const source = data.draft || null;
      setV({
        held_on: (source?.held_on || data.event?.on_date || '').slice(0, 10),
        actual_start: (source?.actual_start || data.event?.start_time || '').slice(0, 5),
        actual_end: (source?.actual_end || data.event?.end_time || '').slice(0, 5),
        outcome: source?.outcome || '',
        attendance_count: source?.attendance_count ?? '',
        attendees: (source?.attendees || []).join('\n'),
        summary: source?.summary || '',
        decisions: source?.decisions || '',
      });
      setKpi(source?.kpi_values || {});
      setItems((source?.action_items || []).map((it) => ({
        description: it.description || '', owner_role: it.owner_role || '',
        owner_user_id: it.owner_user_id || '', due_on: it.due_on || '',
      })));
      setFiles([]);
    } catch (e) { setErr(e.message); }
  }, [eventId]);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const data = await call('/api/calendar/roles');
        if (alive) setRoles(data || []);
      } catch { /* the owner select degrades to a free list; not worth a banner */ }
    })();
    return () => { alive = false; };
  }, []);

  const payload = useMemo(() => ({
    held_on: v.held_on || null,
    actual_start: v.actual_start || null,
    actual_end: v.actual_end || null,
    outcome: v.outcome || null,
    attendance_count: numOrNull(v.attendance_count),
    attendees: v.attendees,
    summary: v.summary || null,
    decisions: v.decisions || null,
    action_items: items.filter((it) => (it.description || '').trim()),
    kpi_values: kpi,
  }), [v, items, kpi]);

  if (err && !state) return <ErrorBox msg={err} />;
  if (!state) return <SkeletonCards n={2} />;

  const { event, form, log } = state;
  const locked = !!log;

  const run = async (label, fn) => {
    setBusy(label); setErr(''); setMsg('');
    try {
      const out = await fn();
      setMsg(out);
      await load();
      if (onChanged) onChanged();
    } catch (e) { setErr(e.message); }
    setBusy('');
  };

  const saveDraft = () => run('draft', async () => {
    const out = await call(`/api/calendar/events/${eventId}/log/draft`,
      { method: 'PUT', body: payload });
    return `Draft saved at ${out.saved_at ? new Date(out.saved_at).toLocaleTimeString() : 'now'}`
      + ` — ${out.fields_kept} figure${out.fields_kept === 1 ? '' : 's'} and `
      + `${out.action_items} action item${out.action_items === 1 ? '' : 's'} kept.`;
  });

  const discard = () => run('discard', async () => {
    await call(`/api/calendar/events/${eventId}/log/draft`, { method: 'DELETE' });
    return 'Draft discarded.';
  });

  const submit = () => run('submit', async () => {
    const out = await call(`/api/calendar/events/${eventId}/log`,
      { method: 'POST', body: { ...payload, attachments: files } });
    return `Logged. ${out.figures_recorded} figure${out.figures_recorded === 1 ? '' : 's'} `
      + `recorded and ${out.action_items_created} action item`
      + `${out.action_items_created === 1 ? '' : 's'} created. This record cannot be edited.`;
  });

  const approve = () => run('approve', async () => {
    await call(`/api/calendar/events/${eventId}/log/approve`,
      { method: 'POST', body: { note: approveNote || null } });
    setApproveNote('');
    return 'Approved.';
  });

  return (
    <div>
      {err && <ErrorBox msg={err} />}
      {msg && <Banner tone="success" title="Done">{msg}</Banner>}

      {state.log_overdue && !locked && (
        <Banner tone="danger" title="This log is overdue">
          The event has been over for more than a day and nothing has been
          recorded against it. Three days late and it appears on the Managing
          Director&apos;s list.
        </Banner>
      )}

      {locked ? (
        <SubmittedLog log={log} form={form} actions={state.action_items}
          eventId={eventId} note={approveNote} setNote={setApproveNote}
          onApprove={approve} busy={busy} onChanged={onChanged} />
      ) : (
        <>
          <Card pad={3} style={{ marginBottom: space(2) }}>
            <SectionTitle right={<Chip tone="neutral">{form.title}</Chip>}>
              What happened
            </SectionTitle>
            <div style={{ fontSize: 12.5, color: color.textSecondary, marginBottom: space(2), lineHeight: 1.6 }}>
              {form.intro}
            </div>

            <Row>
              <Input label="Date it was actually held" type="date" required
                value={v.held_on} onChange={(x) => setV({ ...v, held_on: x })}
                help={event.on_date && v.held_on && v.held_on !== String(event.on_date).slice(0, 10)
                  ? `Scheduled for ${pretty(event.on_date)}.` : ''} />
              <Input label="Started" type="time" value={v.actual_start}
                onChange={(x) => setV({ ...v, actual_start: x })} />
              <Input label="Ended" type="time" value={v.actual_end}
                onChange={(x) => setV({ ...v, actual_end: x })} />
            </Row>

            <Row>
              <div style={{ flex: '1 1 240px' }}>
                <Label required>Outcome</Label>
                <select value={v.outcome} style={{ ...inputStyle }}
                  onChange={(e) => setV({ ...v, outcome: e.target.value })}>
                  <option value="">Choose one…</option>
                  {form.outcomes.map((o) => (
                    <option key={o} value={o}>{OUTCOME_LABEL[o] || sentence(o)}</option>
                  ))}
                </select>
              </div>
              <Input label="People present" type="number" min="0"
                value={v.attendance_count}
                onChange={(x) => setV({ ...v, attendance_count: x })}
                help="The head count. The names below are optional." />
            </Row>

            {(v.outcome === 'postponed' || v.outcome === 'cancelled') && (
              <Banner tone="warning" title="Say why">
                The figures are not demanded for something that did not happen,
                but the reason is — and it has to be a sentence, not a word.
              </Banner>
            )}

            <Input label="Summary" required textarea rows={4} value={v.summary}
              onChange={(x) => setV({ ...v, summary: x })}
              help="What happened, in words somebody will understand in a year." />

            <Input label="Decisions taken" textarea rows={3} value={v.decisions}
              onChange={(x) => setV({ ...v, decisions: x })} />

            <Input label="Staff present, by name" textarea rows={3}
              value={v.attendees}
              onChange={(x) => setV({ ...v, attendees: x })}
              help={event.category === 'Outreach'
                ? 'One per line. STAFF who went, not the people seen — patients are counted on the form below and never named here.'
                : 'One per line. Optional.'} />
          </Card>

          {!!form.fields.length && (
            <Card pad={3} style={{ marginBottom: space(2) }}>
              <SectionTitle>Figures</SectionTitle>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: space(2) }}>
                {form.fields.map((f) => (
                  <KpiField key={f.key} field={f} value={kpi[f.key]}
                    onChange={(val) => setKpi({ ...kpi, [f.key]: val })} />
                ))}
              </div>
            </Card>
          )}

          <Card pad={3} style={{ marginBottom: space(2) }}>
            <SectionTitle right={(
              <Btn size="sm" variant="secondary" onClick={() => setItems([...items,
                { description: '', owner_role: '', owner_user_id: '', due_on: '' }])}>
                Add an action
              </Btn>
            )}>
              Actions arising
            </SectionTitle>
            <div style={{ fontSize: 12.5, color: color.textSecondary, marginBottom: space(2), lineHeight: 1.6 }}>
              Each one becomes a row of its own on its owner&apos;s list, so it can
              be found by who owes it rather than only by reading this log.
            </div>
            <ActionRows items={items} setItems={setItems} roles={roles} />
          </Card>

          <Card pad={3} style={{ marginBottom: space(2) }}>
            <SectionTitle>
              Documents{form.requires_attachment ? ' — required' : ''}
            </SectionTitle>
            <Attachments eventId={eventId} files={files} setFiles={setFiles}
              label={form.attachment_label} required={form.requires_attachment} />
          </Card>

          <Card pad={3}>
            <div style={{ fontSize: 12.5, color: color.textSecondary, lineHeight: 1.7, marginBottom: space(2) }}>
              A draft is yours and can be saved as often as you like. Submitting
              writes the record permanently: it cannot be edited afterwards,
              only approved.
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <Btn variant="primary" onClick={submit} disabled={!!busy}>
                {busy === 'submit' ? 'Submitting…' : 'Submit the log'}
              </Btn>
              <Btn variant="secondary" onClick={saveDraft} disabled={!!busy}>
                {busy === 'draft' ? 'Saving…' : 'Save draft'}
              </Btn>
              {state.draft && (
                <Btn variant="ghost" onClick={discard} disabled={!!busy}>
                  {busy === 'discard' ? 'Discarding…' : 'Discard my draft'}
                </Btn>
              )}
            </div>
            {state.draft?.updated_at && (
              <div style={{ fontSize: 11.5, color: color.textMuted, marginTop: space(1) }}>
                Your draft was last saved {new Date(state.draft.updated_at).toLocaleString()}.
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* The record, once it is submitted                                          */
/* ------------------------------------------------------------------------ */

function SubmittedLog({ log, form, actions, eventId, note, setNote, onApprove, busy, onChanged }) {
  const fields = form.fields.filter((f) => log.kpi_values
    && log.kpi_values[f.key] !== undefined && log.kpi_values[f.key] !== null);

  return (
    <>
      <Card pad={3} style={{ marginBottom: space(2) }}>
        <SectionTitle right={<Chip tone={OUTCOME_TONE[log.outcome] || 'neutral'}>
          {OUTCOME_LABEL[log.outcome] || sentence(log.outcome)}
        </Chip>}>
          Logged
        </SectionTitle>
        <div style={{ fontSize: 12.5, color: color.textSecondary, lineHeight: 1.9 }}>
          <Field label="Held on">{pretty(log.held_on)}</Field>
          {(log.actual_start || log.actual_end) && (
            <Field label="Time">{timeRange(log.actual_start, log.actual_end)}</Field>
          )}
          <Field label="Present">{log.attendance_count ?? '—'}</Field>
          <Field label="Logged by">
            {log.logged_by_full_name || log.logged_by_name || '—'}
            {log.logged_at ? ` on ${new Date(log.logged_at).toLocaleDateString()}` : ''}
          </Field>
          <Field label="Approved">
            {log.approved_at
              ? `yes, ${new Date(log.approved_at).toLocaleDateString()}`
              : <span style={{ color: color.warning, fontWeight: 600 }}>not yet</span>}
          </Field>
          <Field label="Summary">{log.summary || '—'}</Field>
          {log.decisions && <Field label="Decisions">{log.decisions}</Field>}
          {!!(log.attendees || []).length && (
            <Field label="Staff present">{log.attendees.join(', ')}</Field>
          )}
        </div>
      </Card>

      {!!fields.length && (
        <Card pad={3} style={{ marginBottom: space(2) }}>
          <SectionTitle>Figures</SectionTitle>
          <div style={{ fontSize: 12.5, color: color.textSecondary, lineHeight: 1.9 }}>
            {fields.map((f) => (
              <Field key={f.key} label={f.label}>
                {readValue(f, log.kpi_values[f.key])}
              </Field>
            ))}
          </div>
        </Card>
      )}

      {!!(log.attachments || []).length && (
        <Card pad={3} style={{ marginBottom: space(2) }}>
          <SectionTitle>Documents</SectionTitle>
          {log.attachments.map((a) => (
            <div key={a.token} style={{ fontSize: 12.5, marginTop: 6 }}>
              <a href={`/api/calendar/events/${eventId}/log/attachment/${a.token}`}
                onClick={(e) => { e.preventDefault(); downloadAttachment(eventId, a); }}
                style={{ ...linkStyle, cursor: 'pointer' }}>
                {a.filename}
              </a>
              <span style={{ color: color.textMuted, marginLeft: 8 }}>
                {a.size ? `${Math.max(1, Math.round(a.size / 1024))} KB` : ''}
              </span>
            </div>
          ))}
        </Card>
      )}

      {!!actions?.length && (
        <Card pad={3} style={{ marginBottom: space(2) }}>
          <SectionTitle>Actions arising</SectionTitle>
          <ActionItemList items={actions} onChanged={onChanged} />
        </Card>
      )}

      {!log.approved_at && (
        <Card pad={3}>
          <SectionTitle>Approval</SectionTitle>
          <div style={{ fontSize: 12.5, color: color.textSecondary, lineHeight: 1.7, marginBottom: space(2) }}>
            An administrator or the Managing Director approves this. Never its
            author — the same separation this application applies to a payment.
          </div>
          <Input label="Note" value={note} onChange={setNote} />
          <Btn variant="primary" onClick={onApprove} disabled={!!busy}>
            {busy === 'approve' ? 'Approving…' : 'Approve this log'}
          </Btn>
        </Card>
      )}
    </>
  );
}

function readValue(field, raw) {
  if (field.type === 'boolean') return raw ? 'Yes' : 'No';
  if (field.type === 'percent') return `${raw}%`;
  if (field.type === 'naira') return `₦${Number(raw).toLocaleString()}`;
  if (field.type === 'rating') return `${raw} out of 5`;
  return String(raw);
}

async function downloadAttachment(eventId, a) {
  try {
    const res = await authedFetch(
      `/api/calendar/events/${eventId}/log/attachment/${a.token}`);
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || 'That file could not be read.');
    }
    const url = URL.createObjectURL(await res.blob());
    const link = document.createElement('a');
    link.href = url; link.download = a.filename || a.token;
    document.body.appendChild(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (e) { window.alert(e.message); }
}

/* ------------------------------------------------------------------------ */
/* One KPI field                                                             */
/* ------------------------------------------------------------------------ */

function KpiField({ field, value, onChange }) {
  const wide = field.type === 'textarea';
  const common = { flex: wide ? '1 1 100%' : '1 1 220px' };

  if (field.type === 'boolean') {
    return (
      <label style={{ ...common, display: 'flex', gap: 10, alignItems: 'flex-start', cursor: 'pointer', fontSize: 12.5, color: color.text, lineHeight: 1.6 }}>
        <input type="checkbox" checked={value === true}
          onChange={(e) => onChange(e.target.checked)}
          style={{ marginTop: 3, width: 16, height: 16 }} />
        <span>
          {field.label}{field.required ? ' *' : ''}
          {field.help && (
            <span style={{ display: 'block', color: color.textMuted, fontSize: 11.5 }}>
              {field.help}
            </span>
          )}
        </span>
      </label>
    );
  }

  if (field.type === 'select') {
    return (
      <div style={common}>
        <Label required={field.required}>{field.label}</Label>
        <select value={value ?? ''} style={inputStyle}
          onChange={(e) => onChange(e.target.value || undefined)}>
          <option value="">Choose one…</option>
          {(field.options || []).map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
        {field.help && <Help>{field.help}</Help>}
      </div>
    );
  }

  if (field.type === 'textarea') {
    return (
      <div style={common}>
        <Label required={field.required}>{field.label}</Label>
        <textarea rows={3} value={value ?? ''} style={{ ...inputStyle, resize: 'vertical' }}
          onChange={(e) => onChange(e.target.value)} />
        {field.help && <Help>{field.help}</Help>}
      </div>
    );
  }

  const numeric = ['integer', 'decimal', 'percent', 'naira', 'rating'].includes(field.type);
  const suffix = { percent: '%', naira: '₦', rating: 'of 5' }[field.type];

  return (
    <div style={common}>
      <Label required={field.required}>
        {field.label}{suffix && field.type !== 'naira' ? ` (${suffix})` : ''}
      </Label>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        {field.type === 'naira' && <span style={{ color: color.textMuted, fontSize: 13 }}>₦</span>}
        <input
          type={numeric ? 'number' : 'text'}
          value={value ?? ''}
          min={field.min ?? (field.type === 'rating' ? 1 : undefined)}
          max={field.max ?? (field.type === 'rating' ? 5 : (field.type === 'percent' ? 100 : undefined))}
          step={field.type === 'integer' ? 1 : 'any'}
          style={inputStyle}
          onChange={(e) => onChange(e.target.value)} />
      </div>
      {field.help && <Help>{field.help}</Help>}
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Action item rows on the form                                              */
/* ------------------------------------------------------------------------ */

function ActionRows({ items, setItems, roles }) {
  const named = roles.filter((r) => !r.is_external);
  const set = (i, patch) => setItems(items.map((it, n) => (n === i ? { ...it, ...patch } : it)));
  const members = (roleName) => (named.find((r) => r.name === roleName)?.members || []);

  if (!items.length) {
    return (
      <div style={{ fontSize: 12.5, color: color.textMuted }}>
        Nothing yet. A meeting that decided nothing is a real outcome, so this
        can be left empty.
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: space(2) }}>
      {items.map((it, i) => (
        <div key={i} style={{ border: `1px solid ${color.border}`, borderRadius: radius.md, padding: space(2) }}>
          <Input label={`Action ${i + 1}`} required value={it.description}
            onChange={(x) => set(i, { description: x })} />
          <Row>
            <div style={{ flex: '1 1 200px' }}>
              <Label>Owner, by role</Label>
              <select value={it.owner_role} style={inputStyle}
                onChange={(e) => set(i, { owner_role: e.target.value, owner_user_id: '' })}>
                <option value="">Nobody named</option>
                {named.map((r) => (
                  <option key={r.id} value={r.name}>
                    {r.name}{r.members.length ? '' : ' (nobody holds this)'}
                  </option>
                ))}
              </select>
            </div>
            <div style={{ flex: '1 1 200px' }}>
              <Label>Owner, by person</Label>
              <select value={it.owner_user_id} style={inputStyle}
                disabled={!members(it.owner_role).length}
                onChange={(e) => set(i, { owner_user_id: e.target.value })}>
                <option value="">
                  {it.owner_role
                    ? (members(it.owner_role).length ? 'Whoever holds the role' : 'Nobody holds that role')
                    : 'Choose a role first'}
                </option>
                {members(it.owner_role).map((m) => (
                  <option key={m.user_id} value={m.user_id}>{m.full_name || m.email}</option>
                ))}
              </select>
            </div>
            <Input label="Due" type="date" value={it.due_on}
              onChange={(x) => set(i, { due_on: x })} />
          </Row>
          <Btn size="sm" variant="ghost"
            onClick={() => setItems(items.filter((_, n) => n !== i))}>
            Remove this action
          </Btn>
        </div>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Attachments                                                               */
/* ------------------------------------------------------------------------ */

function Attachments({ eventId, files, setFiles, label, required }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  const pick = async (event) => {
    const chosen = event.target.files?.[0];
    event.target.value = '';
    if (!chosen) return;
    setBusy(true); setErr('');
    try {
      const body = new FormData();
      body.append('file', chosen);
      const res = await authedFetch(
        `/api/calendar/events/${eventId}/log/attachment`, { method: 'POST', body });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'That file was not accepted.');
      setFiles([...files, data]);
    } catch (e) { setErr(e.message); }
    setBusy(false);
  };

  return (
    <div>
      {err && <ErrorBox msg={err} />}
      {required && (
        <div style={{ fontSize: 12.5, color: color.text, marginBottom: space(1), lineHeight: 1.6 }}>
          <strong>{label}</strong> has to be attached before this can be
          submitted as held.
        </div>
      )}
      <div style={{ fontSize: 12, color: color.textMuted, marginBottom: space(2), lineHeight: 1.6 }}>
        Photographs, PDFs, Word, Excel and plain text, up to 15MB each. A
        photograph of an identifiable patient needs written consent, and the
        outreach form has a box that records whether it was given.
      </div>
      <input type="file" onChange={pick} disabled={busy}
        style={{ fontSize: 12.5, marginBottom: space(2) }} />
      {busy && <div style={{ fontSize: 12, color: color.textMuted }}>Uploading…</div>}
      {files.map((f) => (
        <div key={f.token} style={{ display: 'flex', gap: 10, alignItems: 'center', fontSize: 12.5, marginTop: 6 }}>
          <Icon name="check" size={14} color={color.success} />
          <span style={{ flex: 1 }}>{f.filename}</span>
          <span style={{ color: color.textMuted }}>
            {f.size ? `${Math.max(1, Math.round(f.size / 1024))} KB` : ''}
          </span>
          <Btn size="sm" variant="ghost"
            onClick={() => setFiles(files.filter((x) => x.token !== f.token))}>
            Remove
          </Btn>
        </div>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Moving and cancelling                                                     */
/* ------------------------------------------------------------------------ */

export function MoveOrCancel({ event, onChanged }) {
  const [mode, setMode] = useState('');
  const [to, setTo] = useState(String(event.on_date || '').slice(0, 10));
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [result, setResult] = useState(null);

  const go = async (what) => {
    setBusy(true); setErr(''); setResult(null);
    try {
      const out = what === 'move'
        ? await call(`/api/calendar/events/${event.id}/move`,
          { method: 'POST', body: { to, reason } })
        : await call(`/api/calendar/events/${event.id}/cancel`,
          { method: 'POST', body: { reason } });
      setResult({ what, ...out });
      setMode(''); setReason('');
      if (onChanged) onChanged();
    } catch (e) { setErr(e.message); }
    setBusy(false);
  };

  if (event.status === 'cancelled') {
    return (
      <div style={{ fontSize: 12.5, color: color.textSecondary, lineHeight: 1.7 }}>
        This event is cancelled{event.cancel_reason ? `: ${event.cancel_reason}` : '.'}
      </div>
    );
  }

  return (
    <div>
      {err && <ErrorBox msg={err} />}

      {result?.what === 'move' && (
        <Banner tone={result.warnings?.length ? 'warning' : 'success'}
          title={`Moved from ${pretty(result.from)} to ${pretty(result.to)}`}>
          {result.warnings?.length
            ? <>It kept its id, {result.event_id}, and remembers where it came
              from. But: {result.warnings.join(' ')}</>
            : <>It kept its id, {result.event_id}, and remembers where it came from.</>}
        </Banner>
      )}

      {result?.what === 'cancel' && (
        <Banner tone="warning" title={`${result.event_id} is cancelled`}>
          {result.note}
          {!!result.tell_these_people?.length && (
            <div style={{ marginTop: 6 }}>
              {result.tell_these_people
                .map((p) => `${p.full_name || p.email} (${p.role})`).join(', ')}
            </div>
          )}
        </Banner>
      )}

      {!mode ? (
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <Btn size="sm" variant="secondary" onClick={() => setMode('move')}>
            Move this event
          </Btn>
          <Btn size="sm" variant="danger" onClick={() => setMode('cancel')}>
            Cancel this event
          </Btn>
        </div>
      ) : (
        <div>
          {mode === 'move' && (
            <Input label="New date" type="date" required value={to}
              onChange={setTo}
              help="A holiday, a blackout or a weekend is pointed out but not refused — sometimes a thing really does have to happen then." />
          )}
          <Input label="Reason" required textarea rows={2} value={reason}
            onChange={setReason}
            help={mode === 'move'
              ? 'Kept with the event, so the history says why it moved.'
              : 'Kept with the event. At least a few words.'} />
          <div style={{ display: 'flex', gap: 8 }}>
            <Btn size="sm" variant={mode === 'cancel' ? 'danger' : 'primary'}
              onClick={() => go(mode)} disabled={busy}>
              {busy ? 'Working…' : (mode === 'move' ? 'Move it' : 'Cancel it')}
            </Btn>
            <Btn size="sm" variant="ghost" onClick={() => { setMode(''); setErr(''); }}>
              Leave it alone
            </Btn>
          </div>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Action items, across the whole calendar                                   */
/* ------------------------------------------------------------------------ */

export function ActionItemsView({ onOpen }) {
  const [data, setData] = useState(null);
  const [mine, setMine] = useState(false);
  const [status, setStatus] = useState('open');
  const [err, setErr] = useState('');

  const load = useCallback(async () => {
    setErr('');
    try {
      setData(await call(`/api/calendar/action-items?mine=${mine}&status=${status}`));
    } catch (e) { setErr(e.message); setData(null); }
  }, [mine, status]);

  useEffect(() => { load(); }, [load]);

  if (err) return <ErrorBox msg={err} />;
  if (!data) return <SkeletonCards n={2} />;

  return (
    <div>
      <div style={{ display: 'flex', gap: space(2), flexWrap: 'wrap', marginBottom: space(2) }}>
        <KpiCard icon="check" label="Open" value={data.open} tone="info" />
        <KpiCard icon="alert" label="Overdue" value={data.overdue}
          tone={data.overdue ? 'danger' : 'success'}
          sub={`as at ${pretty(data.today)}`} />
        <KpiCard icon="tag" label="Nobody owns them" value={data.unassigned}
          tone={data.unassigned ? 'warning' : 'success'}
          sub="an action with no owner is a note" />
      </div>

      <Card pad={3}>
        <SectionTitle right={(
          <div style={{ display: 'flex', gap: 8 }}>
            <select value={status} onChange={(e) => setStatus(e.target.value)} style={selectStyle}>
              <option value="open">Open</option>
              <option value="done">Done</option>
              <option value="dropped">Dropped</option>
              <option value="all">All</option>
            </select>
            <Btn size="sm" variant={mine ? 'primary' : 'secondary'}
              onClick={() => setMine(!mine)}>
              {mine ? 'Mine' : 'Everyone'}
            </Btn>
          </div>
        )}>
          Actions arising from logged events
        </SectionTitle>

        {mine && !data.my_roles?.length && (
          <Banner tone="warning" title="You hold no calendar roles">
            Filtering to yours will show only items assigned to you by name.
            Ask an administrator to put you in your role on the Roles screen.
          </Banner>
        )}

        <ActionItemList items={data.items} onChanged={load} onOpen={onOpen} showEvent />
      </Card>
    </div>
  );
}

function ActionItemList({ items, onChanged, onOpen, showEvent = false }) {
  const [closing, setClosing] = useState(null);   // item id
  const [how, setHow] = useState('done');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  if (!items?.length) {
    return (
      <div style={{ fontSize: 12.5, color: color.textMuted }}>
        Nothing here.
      </div>
    );
  }

  const close = async (id) => {
    setBusy(true); setErr('');
    try {
      await call(`/api/calendar/action-items/${id}/close`,
        { method: 'POST', body: { status: how, note: note || null } });
      setClosing(null); setNote(''); setHow('done');
      if (onChanged) onChanged();
    } catch (e) { setErr(e.message); }
    setBusy(false);
  };

  return (
    <div>
      {err && <ErrorBox msg={err} />}
      {items.map((it) => (
        <div key={it.id} style={{
          borderTop: `1px solid ${color.border}`, padding: `${space(1.5)} 0`,
          fontSize: 12.5, lineHeight: 1.6,
        }}>
          <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start', flexWrap: 'wrap' }}>
            <div style={{ flex: '1 1 320px' }}>
              <div style={{ color: color.text, fontWeight: 500 }}>{it.description}</div>
              <div style={{ color: color.textMuted, fontSize: 11.5, marginTop: 3 }}>
                {it.owner_name || it.owner_role || 'nobody'}
                {it.due_on ? ` · due ${pretty(it.due_on)}` : ' · no due date'}
                {showEvent && it.event_title ? ` · ${it.event_title}` : ''}
              </div>
            </div>
            <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              {it.overdue && <Chip tone="danger">overdue</Chip>}
              {it.unassigned && <Chip tone="warning">no owner</Chip>}
              {it.status !== 'open'
                ? <Chip tone={it.status === 'done' ? 'success' : 'neutral'}>{it.status}</Chip>
                : (
                  <Btn size="sm" variant="secondary" onClick={() => setClosing(it.id)}>
                    Close
                  </Btn>
                )}
              {showEvent && onOpen && it.event_uuid && (
                <button type="button" style={linkStyle} onClick={() => onOpen(it.event_uuid)}>
                  the event
                </button>
              )}
            </div>
          </div>

          {it.closed_note && (
            <div style={{ color: color.textSecondary, fontSize: 11.5, marginTop: 4 }}>
              {it.closed_note}
            </div>
          )}

          {closing === it.id && (
            <div style={{ marginTop: space(1.5), padding: space(2), background: color.bg, borderRadius: radius.sm }}>
              <Row>
                <div style={{ flex: '1 1 160px' }}>
                  <Label>How</Label>
                  <select value={how} onChange={(e) => setHow(e.target.value)} style={inputStyle}>
                    <option value="done">Done</option>
                    <option value="dropped">Dropped</option>
                  </select>
                </div>
                <Input label={how === 'dropped' ? 'Why it was dropped' : 'Note'}
                  required={how === 'dropped'} value={note} onChange={setNote} />
              </Row>
              <div style={{ display: 'flex', gap: 8 }}>
                <Btn size="sm" variant="primary" onClick={() => close(it.id)} disabled={busy}>
                  {busy ? 'Closing…' : 'Close it'}
                </Btn>
                <Btn size="sm" variant="ghost" onClick={() => { setClosing(null); setErr(''); }}>
                  Leave it open
                </Btn>
              </div>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Needs attention                                                           */
/* ------------------------------------------------------------------------ */

export function AttentionView({ onOpen }) {
  const [data, setData] = useState(null);
  const [days, setDays] = useState(7);
  const [err, setErr] = useState('');

  const load = useCallback(async () => {
    setErr('');
    try {
      setData(await call(`/api/calendar/attention?days=${days}`));
    } catch (e) { setErr(e.message); setData(null); }
  }, [days]);

  useEffect(() => { load(); }, [load]);

  if (err) return <ErrorBox msg={err} />;
  if (!data) return <SkeletonCards n={4} />;

  const c = data.counts;

  return (
    <div>
      <div style={{ display: 'flex', gap: space(2), flexWrap: 'wrap', marginBottom: space(2) }}>
        <KpiCard icon="reports" label={`Due in ${data.horizon_days} days`}
          value={c.due_soon} tone="info" sub={`as at ${pretty(data.today)}`} />
        <KpiCard icon="alert" label="Not logged" value={c.unlogged}
          tone={c.unlogged ? 'danger' : 'success'}
          sub={c.escalate_to_md ? `${c.escalate_to_md} past the MD threshold` : 'nothing overdue'} />
        <KpiCard icon="check" label="Awaiting approval" value={c.awaiting_approval}
          tone={c.awaiting_approval ? 'warning' : 'success'} />
        <KpiCard icon="tag" label="Open actions" value={data.action_items_open}
          tone={data.action_items_overdue ? 'danger' : 'info'}
          sub={`${data.action_items_overdue} overdue`} />
      </div>

      <Banner tone="info" title="Nothing here can be out of date">
        {data.note}
      </Banner>

      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: space(2) }}>
        <select value={days} onChange={(e) => setDays(Number(e.target.value))} style={selectStyle}>
          {[7, 14, 30, 60, 90].map((n) => (
            <option key={n} value={n}>Looking {n} days ahead</option>
          ))}
        </select>
      </div>

      {!!data.escalate_to_md?.length && (
        <Card pad={3} style={{ marginBottom: space(2), borderColor: color.danger }}>
          <SectionTitle right={<Chip tone="danger">{data.escalate_to_md.length}</Chip>}>
            Three days late or more — the MD is told
          </SectionTitle>
          <div style={{ fontSize: 12.5, color: color.textSecondary, marginBottom: space(2), lineHeight: 1.6 }}>
            Nothing sends that message. This application has no scheduler, so
            the list is here for whoever opens the screen.
          </div>
          <EventRows rows={data.escalate_to_md} onOpen={onOpen} late />
        </Card>
      )}

      <Card pad={3} style={{ marginBottom: space(2) }}>
        <SectionTitle right={<Chip tone={c.unlogged ? 'danger' : 'success'}>{c.unlogged}</Chip>}>
          Over and not logged
        </SectionTitle>
        <EventRows rows={data.unlogged} onOpen={onOpen} late />
      </Card>

      <Card pad={3} style={{ marginBottom: space(2) }}>
        <SectionTitle right={<Chip tone="info">{c.due_soon}</Chip>}>
          Coming up
        </SectionTitle>
        <EventRows rows={data.due_soon} onOpen={onOpen} />
      </Card>

      <Card pad={3}>
        <SectionTitle right={<Chip tone={c.awaiting_approval ? 'warning' : 'success'}>
          {c.awaiting_approval}
        </Chip>}>
          Logged, waiting to be approved
        </SectionTitle>
        {data.awaiting_approval?.length ? (
          <DataTable
            cols={[
              { key: 'event_id', label: 'ID', width: 110 },
              { key: 'title', label: 'Event' },
              { key: 'held_on', label: 'Held' },
              { key: 'outcome', label: 'Outcome' },
              { key: 'logged_by_name', label: 'Logged by' },
            ]}
            rows={data.awaiting_approval}
            render={(r, col) => {
              if (col.key === 'event_id') {
                return <span style={{ fontFamily: font.mono, fontSize: 11 }}>{r.event_id}</span>;
              }
              if (col.key === 'held_on') return pretty(r.held_on);
              if (col.key === 'outcome') {
                return <Chip tone={OUTCOME_TONE[r.outcome] || 'neutral'}>
                  {OUTCOME_LABEL[r.outcome] || sentence(r.outcome)}
                </Chip>;
              }
              return r[col.key] || '—';
            }}
            empty="Nothing is waiting."
          />
        ) : (
          <div style={{ fontSize: 12.5, color: color.textMuted }}>
            Nothing is waiting for an approval.
          </div>
        )}
      </Card>
    </div>
  );
}

function EventRows({ rows, onOpen, late = false }) {
  if (!rows?.length) {
    return <div style={{ fontSize: 12.5, color: color.textMuted }}>Nothing.</div>;
  }
  return (
    <div>
      {rows.slice(0, 60).map((e) => (
        <div key={e.id} style={{
          borderTop: `1px solid ${color.border}`, padding: `${space(1.5)} 0`,
          display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', fontSize: 12.5,
        }}>
          <span style={{ width: 9, height: 9, borderRadius: '50%', background: categoryColour(e.category), flex: '0 0 auto' }} />
          <span style={{ fontFamily: font.mono, fontSize: 11, color: color.textMuted, flex: '0 0 96px' }}>
            {e.event_id}
          </span>
          <button type="button" onClick={() => onOpen && onOpen(e.id)}
            style={{ ...linkStyle, flex: '1 1 260px', textAlign: 'left', fontSize: 12.5, textDecoration: 'none', color: color.text, fontWeight: 500 }}>
            {e.title}
          </button>
          <span style={{ color: color.textSecondary, flex: '0 0 auto' }}>
            {pretty(e.on_date)}
          </span>
          {late && e.days_late != null && (
            <Chip tone={e.days_late >= 3 ? 'danger' : 'warning'}>
              {e.days_late} day{e.days_late === 1 ? '' : 's'} late
            </Chip>
          )}
          {e.is_major && <Chip tone="info">major</Chip>}
          <span style={{ color: color.textMuted, flex: '0 0 auto', fontSize: 11.5 }}>
            {e.lead_role || 'no lead'}
          </span>
        </div>
      ))}
      {rows.length > 60 && (
        <div style={{ fontSize: 11.5, color: color.textMuted, paddingTop: space(1.5) }}>
          and {rows.length - 60} more.
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Small form pieces                                                         */
/* ------------------------------------------------------------------------ */

function Row({ children }) {
  return (
    <div style={{ display: 'flex', gap: space(2), flexWrap: 'wrap', marginBottom: space(2) }}>
      {children}
    </div>
  );
}

function Label({ children, required }) {
  return (
    <div style={{ fontSize: 11.5, color: color.textMuted, textTransform: 'uppercase', letterSpacing: '0.03em', marginBottom: 4 }}>
      {children}{required ? ' *' : ''}
    </div>
  );
}

function Help({ children }) {
  return (
    <div style={{ fontSize: 11.5, color: color.textMuted, marginTop: 4, lineHeight: 1.5 }}>
      {children}
    </div>
  );
}

function Input({ label, value, onChange, type = 'text', textarea = false,
  rows = 3, required = false, help, min, max }) {
  return (
    <div style={{ flex: '1 1 200px', marginBottom: space(2) }}>
      <Label required={required}>{label}</Label>
      {textarea ? (
        <textarea rows={rows} value={value || ''} style={{ ...inputStyle, resize: 'vertical' }}
          onChange={(e) => onChange(e.target.value)} />
      ) : (
        <input type={type} value={value || ''} min={min} max={max} style={inputStyle}
          onChange={(e) => onChange(e.target.value)} />
      )}
      {help && <Help>{help}</Help>}
    </div>
  );
}
