import React, { useCallback, useEffect, useRef, useState } from 'react';
import { authedFetch, openAuthed } from './utils/api';
import { color, radius, space } from './ui/theme';
import { Banner, Btn } from './ui/kit';

/**
 * Duties given out, requests sent up, and the evidence behind both.
 *
 *   My work        what I have been assigned — the first thing staff see
 *   My requests    what I asked for, and who is dealing with it
 *   Everything     the manager's board, with the unassigned queue first
 *
 * An update is append-only once filed: what somebody reported on Monday
 * cannot be quietly rewritten on Friday when the work turns out late.
 */

async function req(url, opts) {
  const res = await authedFetch(url, opts);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = body.detail;
    throw new Error(typeof d === 'string' ? d
      : Array.isArray(d) ? d.map(x => x.msg).join('; ')
      : (d?.message || `Failed (${res.status})`));
  }
  return body;
}

const input = {
  width: '100%', padding: '9px 11px', borderRadius: radius.sm,
  border: `1px solid ${color.border}`, fontSize: 13.5,
};
const label = { fontSize: 11.5, fontWeight: 600, color: color.textSecondary,
                marginBottom: 4 };

const PRIORITY = {
  urgent: { tone: '#A8322A', label: 'URGENT' },
  high: { tone: '#D98324', label: 'HIGH' },
  normal: { tone: '#5B7B8A', label: 'NORMAL' },
  low: { tone: '#9AA8AE', label: 'LOW' },
};
const STATUS = {
  open: { tone: '#5B7B8A', label: 'Open' },
  in_progress: { tone: '#0E7C86', label: 'In progress' },
  blocked: { tone: '#A8322A', label: 'Blocked' },
  done: { tone: '#3F9E7C', label: 'Done' },
  cancelled: { tone: '#9AA8AE', label: 'Cancelled' },
};

function Pill({ map, k }) {
  const m = map[k] || { tone: color.textMuted, label: k };
  return (
    <span style={{ background: m.tone, color: '#fff', padding: '2px 8px',
                   borderRadius: 10, fontSize: 10, fontWeight: 700,
                   whiteSpace: 'nowrap' }}>{m.label}</span>
  );
}

function when(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  return d.toLocaleString(undefined, { day: '2-digit', month: 'short',
                                       hour: '2-digit', minute: '2-digit' });
}

/* ---------------------------------------------------------------- detail */

function Detail({ id, me, notify, onClose, onChanged }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [body, setBody] = useState('');
  const [percent, setPercent] = useState('');
  const [busy, setBusy] = useState(false);
  const [doneNote, setDoneNote] = useState('');
  const [people, setPeople] = useState([]);
  const [assignTo, setAssignTo] = useState('');
  const fileRef = useRef(null);
  const [pending, setPending] = useState([]);

  const load = useCallback(async () => {
    try { setData(await req(`/api/work/${id}`)); }
    catch (e) { setError(e.message); }
  }, [id]);
  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    req('/api/work/assignable').then(r => setPeople(r.items || []))
      .catch(() => { /* not a manager; the picker simply does not appear */ });
  }, []);

  const post = async (fn) => {
    setBusy(true);
    try { await fn(); await load(); onChanged?.(); }
    catch (e) { notify?.(e.message, 'error'); }
    finally { setBusy(false); }
  };

  const sendUpdate = () => post(async () => {
    const r = await req(`/api/work/${id}/update`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ body: body.trim() || null,
                             percent: percent === '' ? null : Number(percent) }),
    });
    // Files are attached to the update they belong to, so they are uploaded
    // after it exists and carry its id.
    for (const f of pending) {
      const fd = new FormData();
      fd.append('file', f);
      fd.append('work_update_id', r.update_id);
      const res = await authedFetch(`/api/work/${id}/attach`, {
        method: 'POST', body: fd });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        notify?.(`${f.name}: ${b.detail || 'upload failed'}`, 'error');
      }
    }
    setBody(''); setPercent(''); setPending([]);
    if (fileRef.current) fileRef.current.value = '';
    notify?.('Update filed.', 'success');
  });

  const item = data?.item;
  const isMine = item && me && item.assigned_to === String(me);

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" style={{ maxWidth: 720, width: '96%' }}
           onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3 style={{ margin: 0, fontSize: 17 }}>
            {item ? item.title : 'Loading…'}
          </h3>
          <Btn size="sm" variant="secondary" onClick={onClose}>Close</Btn>
        </div>
        <div className="modal-body" style={{ maxHeight: '72vh', overflowY: 'auto' }}>
          {error && <Banner tone="danger" title="Could not load">{error}</Banner>}

          {item && (
            <>
              <div style={{ display: 'flex', gap: 7, flexWrap: 'wrap',
                            alignItems: 'center', marginBottom: space(1) }}>
                <Pill map={STATUS} k={item.status} />
                <Pill map={PRIORITY} k={item.priority} />
                <span style={{ fontSize: 11.5, color: color.textMuted }}>
                  {item.ref}
                </span>
                {item.overdue && (
                  <span style={{ color: '#A8322A', fontSize: 11.5,
                                 fontWeight: 700 }}>OVERDUE</span>)}
              </div>

              {item.details && (
                <p style={{ fontSize: 13.5, whiteSpace: 'pre-wrap',
                            margin: `0 0 ${space(1.5)}` }}>{item.details}</p>)}

              <div style={{ fontSize: 12, color: color.textSecondary,
                            marginBottom: space(2) }}>
                {item.origin === 'request'
                  ? <>Raised by <strong>{item.raised_by_name || '—'}</strong></>
                  : <>Created by <strong>{item.assigned_by_name || item.raised_by_name || '—'}</strong></>}
                {' · '}
                {item.assigned_to_name
                  ? <>Assigned to <strong>{item.assigned_to_name}</strong></>
                  : <strong style={{ color: '#D98324' }}>Nobody assigned yet</strong>}
                {item.due_at && <> · due {when(item.due_at)}</>}
              </div>

              {people.length > 0 && item.status !== 'done' && (
                <div style={{ display: 'flex', gap: 8, alignItems: 'flex-end',
                              marginBottom: space(2), flexWrap: 'wrap' }}>
                  <div style={{ flex: '1 1 220px' }}>
                    <div style={label}>
                      {item.assigned_to_name ? 'Reassign to' : 'Assign to'}
                    </div>
                    <select style={input} value={assignTo}
                            onChange={(e) => setAssignTo(e.target.value)}>
                      <option value="">Choose a person…</option>
                      {people.map(p => (
                        <option key={p.id} value={p.id}>
                          {p.name}{p.role ? ` — ${p.role}` : ''}
                        </option>))}
                    </select>
                  </div>
                  <Btn size="sm" disabled={busy || !assignTo}
                       onClick={() => post(async () => {
                         const r = await req(`/api/work/${id}/assign`, {
                           method: 'POST',
                           headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ assigned_to: assignTo }),
                         });
                         setAssignTo(''); notify?.(r.note, 'success');
                       })}>
                    Assign
                  </Btn>
                </div>
              )}

              {/* ---- the story ---- */}
              <h4 style={{ margin: `0 0 ${space(1)}`, fontSize: 13.5 }}>
                Log ({data.updates.length})
              </h4>
              <div style={{ display: 'grid', gap: space(1),
                            marginBottom: space(2) }}>
                {data.updates.map(u => (
                  <div key={u.id}
                       style={{ background: color.surfaceAlt || '#f7f7f9',
                                borderRadius: radius.sm, padding: space(1.25) }}>
                    <div style={{ fontSize: 11.5, color: color.textSecondary }}>
                      <strong>{u.author || 'Someone'}</strong>
                      {u.role ? ` (${u.role})` : ''} · {when(u.at)}
                      {u.percent != null && ` · ${u.percent}%`}
                      {u.lat != null && (
                        <> · <a href={`https://www.google.com/maps?q=${u.lat},${u.lng}`}
                                target="_blank" rel="noreferrer"
                                style={{ color: color.royal }}>location</a></>)}
                    </div>
                    {u.body && (
                      <div style={{ fontSize: 13, marginTop: 4,
                                    whiteSpace: 'pre-wrap' }}>{u.body}</div>)}
                    {u.attachments.length > 0 && (
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap',
                                    marginTop: 7 }}>
                        {u.attachments.map(a => (
                          <button key={a.id} type="button"
                             onClick={() => openAuthed(
                               `/api/work/attachment/${a.id}`,
                               { filename: a.filename }).catch(
                                 e => setError(e.message))}
                             style={{ fontSize: 11.5, color: color.royal,
                                      background: 'transparent',
                                      cursor: 'pointer',
                                      border: `1px solid ${color.border}`,
                                      borderRadius: radius.sm,
                                      padding: '3px 8px' }}>
                            {a.filename}
                          </button>))}
                      </div>)}
                  </div>
                ))}
                {data.updates.length === 0 && (
                  <p style={{ color: color.textSecondary, fontSize: 13 }}>
                    Nothing logged yet.
                  </p>)}
              </div>

              {/* ---- report ---- */}
              {item.status !== 'done' && item.status !== 'cancelled' && (
                <div style={{ border: `1px solid ${color.border}`,
                              borderRadius: radius.md, padding: space(1.5) }}>
                  <div style={label}>Report progress</div>
                  <textarea style={{ ...input, minHeight: 72 }} value={body}
                            placeholder="What did you do? What is in the way?"
                            onChange={(e) => setBody(e.target.value)} />
                  <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap',
                                alignItems: 'flex-end', marginTop: space(1) }}>
                    <div style={{ width: 120 }}>
                      <div style={label}>Progress %</div>
                      <input style={input} inputMode="numeric" value={percent}
                             placeholder="—"
                             onChange={(e) => setPercent(
                               e.target.value.replace(/\D/g, '').slice(0, 3))} />
                    </div>
                    <div style={{ flex: '1 1 200px' }}>
                      <div style={label}>Photos or files</div>
                      <input ref={fileRef} type="file" multiple
                             style={{ ...input, padding: 7 }}
                             onChange={(e) => setPending(Array.from(e.target.files || []))} />
                    </div>
                  </div>
                  {pending.length > 0 && (
                    <div style={{ fontSize: 11.5, color: color.textSecondary,
                                  marginTop: 6 }}>
                      {pending.length} file(s) will be attached to this update.
                    </div>)}
                  <div style={{ marginTop: space(1.5), display: 'flex',
                                gap: 8, flexWrap: 'wrap' }}>
                    <Btn size="sm" disabled={busy} onClick={sendUpdate}>
                      {busy ? 'Saving…' : 'File update'}
                    </Btn>
                    {item.status !== 'blocked' && (
                      <Btn size="sm" variant="secondary" disabled={busy}
                           onClick={() => {
                             const r = window.prompt('What is blocking it?');
                             if (r && r.trim().length >= 5) {
                               post(() => req(`/api/work/${id}/status`, {
                                 method: 'POST',
                                 headers: { 'Content-Type': 'application/json' },
                                 body: JSON.stringify({ status: 'blocked', note: r }),
                               }));
                             }
                           }}>
                        Blocked
                      </Btn>)}
                  </div>

                  <div style={{ marginTop: space(2),
                                borderTop: `1px solid ${color.border}`,
                                paddingTop: space(1.5) }}>
                    <div style={label}>Finish it</div>
                    <input style={input} value={doneNote}
                           placeholder="What was done? (required)"
                           onChange={(e) => setDoneNote(e.target.value)} />
                    <div style={{ marginTop: space(1) }}>
                      <Btn size="sm" disabled={busy || doneNote.trim().length < 3}
                           onClick={() => post(async () => {
                             await req(`/api/work/${id}/status`, {
                               method: 'POST',
                               headers: { 'Content-Type': 'application/json' },
                               body: JSON.stringify({ status: 'done',
                                                      note: doneNote }),
                             });
                             setDoneNote('');
                             notify?.('Marked done.', 'success');
                           })}>
                        Mark done
                      </Btn>
                    </div>
                  </div>
                </div>
              )}

              {item.status === 'done' && (
                <Banner tone="success" title={`Completed ${when(item.completed_at)}`}>
                  {item.completion_note}
                  {item.closed_by_name && ` — ${item.closed_by_name}`}
                </Banner>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ list */

/**
 * How people are attending to the work they are given.
 *
 * TWO THINGS THIS DELIBERATELY DOES NOT DO.
 *
 * It does not rank anybody on a single score. The two figures that decide
 * how a row reads -- whether the work had a deadline at all, and how long
 * it sat unassigned -- are the manager's doing, not the person's.
 *
 * And it shows "on time" only against work that HAD a due date. A task
 * nobody dated cannot be late, and counting it as on time would flatter
 * whoever is handed vague work while punishing whoever is given deadlines.
 * Where nothing had a date there is no answer, and the column says so
 * rather than showing a zero.
 */
function Performance({ notify }) {
  const [days, setDays] = useState(30);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let gone = false;
    (async () => {
      setError(null);
      try {
        const r = await req(`/api/work/performance?days=${days}`);
        if (!gone) setData(r);
      } catch (e) { if (!gone) { setError(e.message); setData(null); } }
    })();
    return () => { gone = true; };
  }, [days]);

  const pct = (v) => (v === null || v === undefined ? '—' : `${v}%`);
  const hrs = (v) => {
    if (v === null || v === undefined) return '—';
    if (v < 1) return `${Math.round(v * 60)}m`;
    if (v < 48) return `${v}h`;
    return `${(v / 24).toFixed(1)}d`;
  };

  const th = { textAlign: 'left', fontSize: 11, color: color.textSecondary,
               fontWeight: 600, padding: '7px 8px', whiteSpace: 'nowrap',
               borderBottom: `1px solid ${color.border}` };
  const td = { fontSize: 12.5, padding: '8px', whiteSpace: 'nowrap',
               borderBottom: `1px solid ${color.border}` };

  const t = data?.totals;

  return (
    <div>
      {error && <Banner tone="danger" title="Could not load">{error}</Banner>}

      <div style={{ display: 'flex', gap: 8, alignItems: 'center',
                    marginBottom: space(1.5), flexWrap: 'wrap' }}>
        <span style={{ fontSize: 12.5, color: color.textSecondary }}>
          Window
        </span>
        {[7, 30, 90].map(d => (
          <button key={d} onClick={() => setDays(d)}
                  style={{ padding: '5px 11px', fontSize: 12.5,
                           cursor: 'pointer', borderRadius: radius.sm,
                           border: `1px solid ${days === d ? color.royal : color.border}`,
                           background: days === d ? color.royalBg : 'transparent',
                           color: days === d ? color.royal : color.text }}>
            {d} days
          </button>
        ))}
      </div>

      {t && t.unassigned_waiting > 0 && (
        <Banner tone="warning"
                title={`${t.unassigned_waiting} request${t.unassigned_waiting === 1 ? '' : 's'} nobody has been given`}>
          {t.oldest_unassigned_days !== null && (
            <>The oldest has been waiting {t.oldest_unassigned_days} days. </>
          )}
          This is not anybody&rsquo;s performance — it is the first thing
          that explains a bad month.
        </Banner>
      )}

      {t && (
        <div style={{ display: 'grid', gap: 10, marginBottom: space(2),
                      gridTemplateColumns:
                        'repeat(auto-fit, minmax(135px, 1fr))' }}>
          {[['Given out', t.assigned],
            ['Finished', t.completed],
            ['Still open', t.still_open],
            ['Overdue now', t.overdue_now],
            ['On time', pct(t.on_time_rate)],
            ['Sent out undated', t.no_deadline],
            ['Done with nothing said', t.silent_completions],
            ['Reports with a location', pct(t.located_rate)],
          ].map(([k, v]) => (
            <div key={k} style={{ border: `1px solid ${color.border}`,
                                  borderRadius: radius.md, padding: '10px 12px',
                                  background: '#fff' }}>
              <div style={{ fontSize: 11, color: color.textSecondary }}>{k}</div>
              <div style={{ fontSize: 20, fontWeight: 700,
                            color: color.navy }}>{v}</div>
            </div>
          ))}
        </div>
      )}

      {data && data.people.length === 0 && (
        <div style={{ padding: 20, textAlign: 'center',
                      color: color.textSecondary, fontSize: 13 }}>
          Nothing was assigned to anybody in this window.
        </div>
      )}

      {data && data.people.length > 0 && (
        <div style={{ overflowX: 'auto', border: `1px solid ${color.border}`,
                      borderRadius: radius.md, background: '#fff' }}>
          <table style={{ borderCollapse: 'collapse', width: '100%',
                          minWidth: 880 }}>
            <thead><tr>
              <th style={th}>Person</th>
              <th style={th}>Given</th>
              <th style={th}>Done</th>
              <th style={th}>Open</th>
              <th style={th} title="Past its due date right now">Overdue</th>
              <th style={th} title="Blocked, with a reason given">Blocked</th>
              <th style={th} title="Of the work that HAD a due date">On time</th>
              <th style={th} title="Finished after the due date">Late</th>
              <th style={th} title="Given to them with no due date at all">
                Undated
              </th>
              <th style={th} title="Marked done with nothing reported and nothing attached">
                Silent
              </th>
              <th style={th} title="Finished jobs with a photo or file attached">
                Evidence
              </th>
              <th style={th} title="From being assigned to being finished">
                Typical time
              </th>
              <th style={th} title="Reports that carried a location">
                Located
              </th>
            </tr></thead>
            <tbody>
              {data.people.map(p => (
                <tr key={p.user_id}>
                  <td style={{ ...td, fontWeight: 600 }}>{p.name}</td>
                  <td style={td}>{p.assigned}</td>
                  <td style={td}>{p.completed}</td>
                  <td style={td}>{p.still_open}</td>
                  <td style={{ ...td, color: p.overdue_now ? color.danger : 'inherit',
                               fontWeight: p.overdue_now ? 700 : 400 }}>
                    {p.overdue_now}
                  </td>
                  <td style={td}>{p.blocked_now}</td>
                  <td style={td}>{pct(p.on_time_rate)}</td>
                  <td style={td}>{p.late}</td>
                  <td style={{ ...td, color: color.textSecondary }}>
                    {p.no_deadline}
                  </td>
                  <td style={{ ...td, color: p.silent_completions ? color.warning : 'inherit' }}>
                    {p.silent_completions}
                  </td>
                  <td style={td}>{p.with_evidence}</td>
                  <td style={td}>{hrs(p.hours_to_finish)}</td>
                  <td style={td} title={p.refused_location
                    ? `${p.refused_location} refused on the device`
                    : undefined}>
                    {pct(p.located_rate)}
                    {p.vague_location > 0 && (
                      <span style={{ color: color.warning, fontSize: 11 }}>
                        {' '}({p.vague_location} vague)
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {data && (
        <div style={{ fontSize: 11.5, color: color.textMuted,
                      marginTop: space(1.5), lineHeight: 1.6 }}>
          {data.note} A location marked <em>vague</em> is a fix wider than
          500 metres — a phone indoors reports one just as confidently as a
          phone in the yard, so it is counted but not treated as proof of
          where somebody was.
        </div>
      )}
    </div>
  );
}

function Row({ r, onOpen, showWho }) {
  return (
    <div onClick={() => onOpen(r.id)}
         style={{ border: `1px solid ${r.overdue ? '#E7C3BF' : color.border}`,
                  background: r.overdue ? '#FDF6F5' : '#fff',
                  borderRadius: radius.md, padding: space(1.25),
                  cursor: 'pointer' }}>
      <div style={{ display: 'flex', gap: 7, alignItems: 'center',
                    flexWrap: 'wrap', marginBottom: 5 }}>
        <Pill map={PRIORITY} k={r.priority} />
        <Pill map={STATUS} k={r.status} />
        {r.origin === 'request' && (
          <span style={{ fontSize: 10, fontWeight: 700, color: '#6B46C1' }}>
            REQUEST
          </span>)}
        <span style={{ fontSize: 11, color: color.textMuted }}>{r.ref}</span>
      </div>
      <div style={{ fontSize: 14.5, fontWeight: 600 }}>{r.title}</div>
      <div style={{ fontSize: 12, color: color.textSecondary, marginTop: 3 }}>
        {showWho && (r.assigned_to_name
          ? <>with <strong>{r.assigned_to_name}</strong></>
          : <strong style={{ color: '#D98324' }}>unassigned</strong>)}
        {showWho && r.raised_by_name && ` · from ${r.raised_by_name}`}
        {r.due_at && ` · due ${when(r.due_at)}`}
        {r.updates > 0 && ` · ${r.updates} update(s)`}
        {r.attachments > 0 && ` · ${r.attachments} file(s)`}
      </div>
      {r.last_update && (
        <div style={{ fontSize: 11.5, color: color.textMuted, marginTop: 4,
                      overflow: 'hidden', textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap' }}>
          “{r.last_update}”
        </div>)}
    </div>
  );
}

export default function TaskDesk({ notify, currentUser }) {
  const [tab, setTab] = useState('mine');
  const [mine, setMine] = useState(null);
  const [requests, setRequests] = useState(null);
  const [all, setAll] = useState(null);
  const [people, setPeople] = useState([]);
  const [error, setError] = useState(null);
  const [open, setOpen] = useState(null);
  const [showNew, setShowNew] = useState(false);
  const [form, setForm] = useState({
    title: '', details: '', priority: 'normal', assigned_to: '',
    due_at: '', origin: 'task',
  });
  const [busy, setBusy] = useState(false);

  const me = currentUser?.id;

  const load = useCallback(async () => {
    setError(null);
    try {
      const [a, b] = await Promise.all([
        req('/api/work/mine'), req('/api/work/my-requests'),
      ]);
      setMine(a); setRequests(b);
    } catch (e) { setError(e.message); }
    // The board and the people list are manager-only; a plain user simply
    // does not get those tabs rather than seeing an error.
    try { setAll(await req('/api/work/board')); } catch { setAll(null); }
    try { setPeople((await req('/api/work/assignable')).items || []); }
    catch { setPeople([]); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const create = async () => {
    setBusy(true);
    try {
      const r = await req('/api/work', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: form.title.trim(),
          details: form.details.trim() || null,
          origin: form.origin,
          priority: form.priority,
          assigned_to: form.assigned_to || null,
          due_at: form.due_at ? new Date(form.due_at).toISOString() : null,
        }),
      });
      notify?.(r.note || 'Created.', 'success');
      setShowNew(false);
      setForm({ title: '', details: '', priority: 'normal', assigned_to: '',
                due_at: '', origin: 'task' });
      load();
    } catch (e) { notify?.(e.message, 'error'); }
    finally { setBusy(false); }
  };

  const isManager = people.length > 0;
  const tabs = [['mine', `My work${mine ? ` (${mine.count})` : ''}`],
                ['requests', `My requests${requests ? ` (${requests.count})` : ''}`]];
  if (all) tabs.push(['all', `Everything${all ? ` (${all.count})` : ''}`]);
  // Manager-only, because it is a report about other people. The server
  // refuses it to anybody else regardless of what is drawn here.
  if (isManager) tabs.push(['performance', 'Performance']);

  const list = tab === 'mine' ? mine : tab === 'requests' ? requests : all;
  const unassigned = (all?.items || []).filter(i => !i.assigned_to);

  return (
    <div>
      {error && <Banner tone="danger" title="Could not load">{error}</Banner>}

      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap',
                    alignItems: 'center', marginBottom: space(2) }}>
        {tabs.map(([k, l]) => (
          <button key={k} onClick={() => setTab(k)}
                  style={{ padding: '7px 14px', borderRadius: radius.sm,
                           fontSize: 13, cursor: 'pointer',
                           border: `1px solid ${tab === k ? color.royal : color.border}`,
                           background: tab === k ? color.royal : 'transparent',
                           color: tab === k ? '#fff' : color.text }}>{l}</button>
        ))}
        <Btn size="sm" onClick={() => { setShowNew(true);
          setForm(f => ({ ...f, origin: isManager ? 'task' : 'request' })); }}>
          {isManager ? 'New task or request' : 'Raise a request'}
        </Btn>
        <Btn size="sm" variant="secondary" onClick={load}>Refresh</Btn>
      </div>

      {mine?.overdue > 0 && tab === 'mine' && (
        <Banner tone="danger" title={`${mine.overdue} of yours ${mine.overdue === 1 ? 'is' : 'are'} overdue`}>
          Report what is holding them up — a blocked task with a reason is
          manageable, a silent one is not.
        </Banner>
      )}

      {tab === 'all' && unassigned.length > 0 && (
        <Banner tone="warning" title={`${unassigned.length} waiting to be assigned`}>
          These are requests nobody has been given yet. Until somebody is
          assigned, nobody is doing them.
        </Banner>
      )}

      {tab === 'performance' && <Performance notify={notify} />}

      {tab !== 'performance' && (
        <div style={{ display: 'grid', gap: space(1),
                      gridTemplateColumns: 'repeat(auto-fill, minmax(330px, 1fr))' }}>
          {(list?.items || []).map(r => (
            <Row key={r.id} r={r} onOpen={setOpen} showWho={tab !== 'mine'} />
          ))}
        </div>
      )}

      {tab !== 'performance' && list && list.items.length === 0 && (
        <p style={{ color: color.textSecondary }}>
          {tab === 'mine' ? 'Nothing is assigned to you.'
            : tab === 'requests' ? 'You have not raised any requests.'
            : 'Nothing open.'}
        </p>
      )}

      {/* ---- new ---- */}
      {showNew && (
        <div className="modal-overlay" onClick={() => setShowNew(false)}>
          <div className="modal" style={{ maxWidth: 560, width: '95%' }}
               onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <h3 style={{ margin: 0 }}>
                {form.origin === 'request' ? 'Raise a request' : 'New task'}
              </h3>
              <Btn size="sm" variant="secondary" onClick={() => setShowNew(false)}>
                Cancel
              </Btn>
            </div>
            <div className="modal-body">
              {isManager && (
                <div style={{ display: 'flex', gap: 8, marginBottom: space(1.5) }}>
                  {[['task', 'Assign a task'], ['request', 'Raise a request']]
                    .map(([k, l]) => (
                      <button key={k}
                              onClick={() => setForm(f => ({ ...f, origin: k }))}
                              style={{ flex: 1, padding: '8px 12px',
                                       borderRadius: radius.sm, fontSize: 13,
                                       cursor: 'pointer',
                                       border: `1px solid ${form.origin === k ? color.royal : color.border}`,
                                       background: form.origin === k ? color.royal : 'transparent',
                                       color: form.origin === k ? '#fff' : color.text }}>
                        {l}
                      </button>))}
                </div>
              )}

              <div style={label}>What needs doing?</div>
              <input style={input} value={form.title} autoFocus
                     placeholder="Short enough to recognise on a list"
                     onChange={(e) => setForm(f => ({ ...f, title: e.target.value }))} />

              <div style={{ ...label, marginTop: space(1.25) }}>Details</div>
              <textarea style={{ ...input, minHeight: 84 }} value={form.details}
                        placeholder="Anything the person needs to know"
                        onChange={(e) => setForm(f => ({ ...f, details: e.target.value }))} />

              <div style={{ display: 'grid', gap: space(1), marginTop: space(1.25),
                            gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))' }}>
                <div>
                  <div style={label}>Priority</div>
                  <select style={input} value={form.priority}
                          onChange={(e) => setForm(f => ({ ...f, priority: e.target.value }))}>
                    {['low', 'normal', 'high', 'urgent'].map(p => (
                      <option key={p} value={p}>{p}</option>))}
                  </select>
                </div>
                <div>
                  <div style={label}>Due</div>
                  <input style={input} type="datetime-local" value={form.due_at}
                         onChange={(e) => setForm(f => ({ ...f, due_at: e.target.value }))} />
                </div>
              </div>

              {isManager && (
                <div style={{ marginTop: space(1.25) }}>
                  <div style={label}>
                    Assign to {form.origin === 'request' && '(leave empty for the admin queue)'}
                  </div>
                  <select style={input} value={form.assigned_to}
                          onChange={(e) => setForm(f => ({ ...f, assigned_to: e.target.value }))}>
                    <option value="">
                      {form.origin === 'request' ? 'Nobody yet' : 'Choose a person…'}
                    </option>
                    {people.map(p => (
                      <option key={p.id} value={p.id}>
                        {p.name}{p.role ? ` — ${p.role}` : ''}
                      </option>))}
                  </select>
                </div>
              )}

              {!isManager && (
                <Banner tone="info" title="This goes to the admin">
                  Your request lands on the admin&rsquo;s queue. You will see
                  here who gets assigned to it.
                </Banner>
              )}

              <div style={{ marginTop: space(2) }}>
                <Btn disabled={busy || form.title.trim().length < 3}
                     onClick={create}>
                  {busy ? 'Saving…'
                    : form.origin === 'request' ? 'Send the request' : 'Create and assign'}
                </Btn>
              </div>
            </div>
          </div>
        </div>
      )}

      {open && (
        <Detail id={open} me={me} notify={notify}
                onClose={() => setOpen(null)}
                onChanged={load} />
      )}
    </div>
  );
}
