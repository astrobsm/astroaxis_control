import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Banner, Btn, Card, Chip, DataTable, ErrorBox, SectionTitle, Skeleton,
} from './ui/kit';
import { color, naira, radius, space } from './ui/theme';
import { authedFetch } from './utils/api';
import { mergeProfile } from './utils/jobProfile';
import {
  AcceptanceRecord, MarkingDesk, QuestionWriter,
} from './RecruitmentPapers';

/**
 * Recruitment and onboarding, from advertising a position to the signature
 * a new employee puts on the staff handbook.
 *
 * HOW THE TABS ARE ORDERED
 * ------------------------
 * In the order the work actually happens, because that is the order the
 * person at this desk arrives in: advertise, read what came in, set the
 * papers, interview, decide, arrange the training, then hand over the
 * handbook. A tab further right cannot be done before the one on its left,
 * and the server says so rather than this page hiding it.
 *
 * WHAT THIS PAGE WILL NOT DO
 * --------------------------
 * It will not show a candidate's written score to somebody who has not yet
 * interviewed them -- that is the panel's own tab, and it is deliberate.
 * It will not let a link be recovered: every link in this module is shown
 * once, at the moment it is made, and reissuing destroys the old one. When
 * a dialog says "shown once", it means the only copy is on the screen.
 *
 * THE THREE CONFIDENTIAL COLUMNS
 * ------------------------------
 * Model answers and marking guides are fetched ONLY by the interview tab,
 * from /applications/{id}/interview and /banks/{id}?answers=true. No other
 * request on this page asks for them, and no candidate-facing page can.
 */

const TABS = [
  ['vacancies', 'Vacancies'],
  ['applications', 'Applications'],
  ['papers', 'Tests & questions'],
  ['marking', 'Marking'],
  ['interview', 'Interview'],
  ['decide', 'Score & decide'],
  ['memos', 'Training memos'],
  ['handbook', 'Staff handbook'],
  ['packs', 'Onboarding'],
];

const STATUS_TONE = {
  received: 'neutral', screened: 'info', shortlisted: 'success',
  invited: 'success', tested: 'info', interviewed: 'info',
  offered: 'success', accepted: 'success', declined: 'warning',
  rejected: 'danger', withdrawn: 'warning', unsuitable: 'danger',
  draft: 'neutral', open: 'success', closed: 'neutral', filled: 'info',
  published: 'success', retired: 'neutral', active: 'success',
  superseded: 'neutral', issued: 'info', reading: 'info',
  examined: 'warning', signed: 'success', void: 'neutral',
};

// A rejected field comes back from FastAPI as a LIST of error objects, not a
// string, so putting body.detail straight into an Error produced the message
// "[object Object]" -- which names neither the field nor the reason. Flatten
// it to something the person at the desk can act on.
function detailText(body) {
  const d = body && body.detail;
  if (typeof d === 'string') return d;
  if (!Array.isArray(d)) return '';
  return d.map((e) => {
    const where = Array.isArray(e.loc)
      ? e.loc.filter((part) => part !== 'body').join(' > ')
      : '';
    return where ? `${where}: ${e.msg}` : (e.msg || '');
  }).filter(Boolean).join('; ');
}

async function api(path, options) {
  const res = await authedFetch(`/api/recruitment${path}`, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(detailText(body) || `Request failed (${res.status})`);
  }
  return body;
}

const post = (path, payload) => api(path, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(payload || {}),
});

const patch = (path, payload) => api(path, {
  method: 'PATCH',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(payload || {}),
});

// Nothing in this module deleted anything until a position could be taken
// off an advert. The server refuses the two deletions that would lose
// information -- the advert's own position, and one somebody has applied
// for -- so this helper does not need to know about either.
const del = (path) => api(path, { method: 'DELETE' });

export default function Recruitment({ notify }) {
  const [tab, setTab] = useState('vacancies');
  const [categories, setCategories] = useState([]);
  // The qualification ladder the server ranks against. It arrives in the
  // same reference payload and was being discarded; the screening
  // thresholds on a vacancy have to offer exactly these values.
  const [qualifications, setQualifications] = useState([]);
  const [openings, setOpenings] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  // One link at a time, in a dialog that has to be dismissed deliberately:
  // a link shown once must not scroll off the screen.
  const [onceLink, setOnceLink] = useState(null);

  const say = useCallback((msg, tone) => {
    if (notify) notify(msg, tone || 'success');
  }, [notify]);

  const loadOpenings = useCallback(async () => {
    try {
      setOpenings(await api('/openings'));
    } catch (e) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    // /categories answers with the whole reference payload --
    // {categories, employment_types, qualifications, statuses, ...} -- and
    // this page reads only the first key. Keeping the envelope itself put an
    // object where the "Advertise a position" dropdown expected a list, and
    // the .map on it threw during render, which takes the entire module down
    // to a blank page instead of spoiling one field. Unwrap it here, and
    // only accept a list, so a change in that shape cannot do it again.
    api('/categories').then((ref) => {
      const list = ref && ref.categories;
      setCategories(Array.isArray(list) ? list : []);
      const quals = ref && ref.qualifications;
      setQualifications(Array.isArray(quals) ? quals : []);
    }).catch((e) => setError(e.message));
    loadOpenings();
  }, [loadOpenings]);

  const act = useCallback(async (fn, okMsg) => {
    setBusy(true);
    setError('');
    try {
      const out = await fn();
      if (okMsg) say(okMsg);
      return out;
    } catch (e) {
      setError(e.message);
      say(e.message, 'error');
      return null;
    } finally {
      setBusy(false);
    }
  }, [say]);

  const shared = {
    act, busy, say, categories, qualifications, openings, loadOpenings,
    setOnceLink, setError,
  };

  return (
    <div>
      <div style={{ display: 'flex', gap: space(1), marginBottom: space(2), flexWrap: 'wrap' }}>
        {TABS.map(([key, label]) => (
          <Btn key={key} size="sm" variant={tab === key ? 'primary' : 'secondary'}
            onClick={() => { setTab(key); setError(''); }}>{label}</Btn>
        ))}
      </div>

      {error && <div style={{ marginBottom: space(2) }}><ErrorBox msg={error} /></div>}

      {onceLink && <OnceDialog data={onceLink} onClose={() => setOnceLink(null)} />}

      {tab === 'vacancies' && <Vacancies {...shared} />}
      {tab === 'applications' && <Applications {...shared} />}
      {tab === 'papers' && <Papers {...shared} />}
      {/* Marking sits between setting the paper and the interview, because
          that is when the work happens: papers come back before anybody is
          interviewed, and an unmarked essay holds up the whole score. */}
      {tab === 'marking' && (
        <MarkingDesk api={api} act={act} busy={busy} openings={openings} />
      )}
      {tab === 'interview' && <Interview {...shared} />}
      {tab === 'decide' && <Decide {...shared} />}
      {tab === 'memos' && <Memos {...shared} />}
      {tab === 'handbook' && <Handbook {...shared} />}
      {tab === 'packs' && <Packs {...shared} />}
    </div>
  );
}

/* ------------------------------------------------------------------ *
 * A link, shown once
 * ------------------------------------------------------------------ */

function OnceDialog({ data, onClose }) {
  const [copied, setCopied] = useState('');
  const copy = (text, what) => {
    const p = navigator.clipboard && navigator.clipboard.writeText(text);
    if (p) p.then(() => setCopied(what)).catch(() => setCopied(''));
  };
  return (
    <Modal title={data.title || 'This link is shown once'} onClose={onClose}
      wide>
      <Banner tone="warning" title="There is no second copy">
        Only a fingerprint of this link is stored, so it cannot be looked up
        again. Copy it now and send it. If it is lost, reissue &mdash; which
        makes a new link and stops the old one working, even if somebody is
        already holding it.
      </Banner>

      <div style={{ marginTop: space(2) }}>
        <Label>Link</Label>
        <div style={mono}>{data.link}</div>
        <Btn size="sm" onClick={() => copy(data.link, 'link')}>
          {copied === 'link' ? 'Copied' : 'Copy link'}
        </Btn>
      </div>

      {data.share_message && (
        <div style={{ marginTop: space(3) }}>
          <Label>Message to send (WhatsApp ready)</Label>
          <div style={{ ...mono, whiteSpace: 'pre-wrap' }}>{data.share_message}</div>
          <Btn size="sm" onClick={() => copy(data.share_message, 'msg')}>
            {copied === 'msg' ? 'Copied' : 'Copy message'}
          </Btn>
        </div>
      )}
    </Modal>
  );
}

/* ------------------------------------------------------------------ *
 * 1. Vacancies
 * ------------------------------------------------------------------ */

function Vacancies({ act, busy, categories, qualifications, openings,
  loadOpenings, setOnceLink }) {
  const [creating, setCreating] = useState(false);
  const [detail, setDetail] = useState(null);
  const [closing, setClosing] = useState(null);
  const [pipeline, setPipeline] = useState(null);

  useEffect(() => {
    api('/pipeline').then(setPipeline).catch(() => {});
  }, [openings]);

  const refresh = async () => { await loadOpenings(); };

  return (
    <>
      <Card>
        <SectionTitle right={(
          <div style={{ display: 'flex', gap: 6 }}>
            <Btn size="sm" variant="ghost" icon="refresh" onClick={refresh}>Refresh</Btn>
            <Btn size="sm" onClick={() => setCreating(true)}>Advertise a position</Btn>
          </div>
        )}>
          Positions
        </SectionTitle>

        {pipeline && Object.keys(pipeline).length > 0 && (
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: space(2) }}>
            {Object.entries(pipeline).map(([status, n]) => (
              <Chip key={status} tone={STATUS_TONE[status] || 'neutral'}>
                {status.replace(/_/g, ' ')}: {n}
              </Chip>
            ))}
          </div>
        )}

        {!openings ? <Skeleton h={160} /> : (
          <DataTable
            cols={[
              { key: 'ref', label: 'Ref' },
              { key: 'title', label: 'Position' },
              { key: 'cat', label: 'Category' },
              { key: 'apps', label: 'Applications', align: 'right' },
              { key: 'status', label: 'Status' },
              { key: 'do', label: '', align: 'right' },
            ]}
            rows={openings}
            empty="No positions yet. Advertise one to create an application link."
            render={(r, c) => {
              if (c.key === 'ref') return <code style={{ fontSize: 12 }}>{r.ref}</code>;
              if (c.key === 'title') return <strong>{r.title}</strong>;
              if (c.key === 'cat') return r.category_label || r.staff_category;
              if (c.key === 'apps') return r.application_count ?? 0;
              if (c.key === 'status') return <Chip tone={STATUS_TONE[r.status]}>{r.status}</Chip>;
              return (
                <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end', flexWrap: 'wrap' }}>
                  <Btn size="sm" variant="ghost"
                    onClick={async () => setDetail(await api(`/openings/${r.id}`))}>
                    Open
                  </Btn>
                  {r.status === 'draft' && (
                    <Btn size="sm" disabled={busy} onClick={async () => {
                      const out = await act(() => post(`/openings/${r.id}/publish`),
                        'Published. The application link is on screen now.');
                      if (out) {
                        setOnceLink({ ...out, title: `Application link — ${r.title}` });
                        refresh();
                      }
                    }}>
                      Publish &amp; get link
                    </Btn>
                  )}
                  {r.status === 'open' && (
                    <>
                      <Btn size="sm" variant="secondary" disabled={busy} onClick={async () => {
                        const out = await act(
                          () => post(`/openings/${r.id}/reissue-link`),
                          'A new link was issued. The old one no longer works.');
                        if (out) setOnceLink({ ...out, title: `New link — ${r.title}` });
                      }}>
                        Reissue link
                      </Btn>
                      <Btn size="sm" variant="danger" onClick={() => setClosing(r)}>
                        Close
                      </Btn>
                    </>
                  )}
                </div>
              );
            }}
          />
        )}
      </Card>

      {creating && (
        <NewOpening categories={categories} qualifications={qualifications} busy={busy}
          onClose={() => setCreating(false)}
          onSave={async (data) => {
            const out = await act(() => post('/openings', data),
              'Saved as a draft. Publish it to create the application link.');
            if (out) { setCreating(false); refresh(); }
          }} />
      )}

      {closing && (
        <ReasonDialog
          title={`Close ${closing.ref}`}
          prompt="Why is this position being closed? It goes on the record, and the application link stops working immediately."
          busy={busy}
          onClose={() => setClosing(null)}
          onConfirm={async (reason, status) => {
            const out = await act(
              () => post(`/openings/${closing.id}/close`, { reason, status }),
              'Closed. The application link no longer works.');
            if (out) { setClosing(null); refresh(); }
          }}
          statuses={[['closed', 'Closed'], ['filled', 'Filled'],
            ['cancelled', 'Cancelled']]} />
      )}

      {detail && (
        <OpeningDetail
          detail={detail}
          categories={categories}
          qualifications={qualifications}
          act={act}
          busy={busy}
          onChanged={async () => {
            // Re-read the advert rather than patching the copy on screen:
            // adding a position changes the applicant counts and the
            // history too, and a half-updated dialog is worse than a
            // slower one.
            const id = (detail.opening || detail).id;
            try { setDetail(await api(`/openings/${id}`)); } catch (e) { /* the error banner has it */ }
            refresh();
          }}
          onClose={() => setDetail(null)} />
      )}
    </>
  );
}

// Readable names for the qualification keys the server ranks against. A key
// with no entry here is shown as it comes, so a new rung added on the server
// appears in the list rather than vanishing from it.
const QUAL_LABEL = {
  none: 'No formal qualification', fslc: 'FSLC', ssce: 'SSCE', waec: 'WAEC',
  neco: 'NECO', gce: 'GCE', trade_test: 'Trade test', nce: 'NCE', ond: 'OND',
  nd: 'ND', hnd: 'HND', bsc: 'B.Sc', ba: 'B.A', beng: 'B.Eng',
  bpharm: 'B.Pharm', bnsc: 'BNSc', rn: 'RN (Registered Nurse)',
  rm: 'RM (Registered Midwife)', pgd: 'PGD', msc: 'M.Sc', mba: 'MBA',
  mpharm: 'M.Pharm', mbbs: 'MBBS', phd: 'PhD',
};

function NewOpening({ categories, qualifications, busy, onClose, onSave }) {
  const [f, setF] = useState({
    staff_category: '', positions: 1, location: 'Enugu',
    employment_type: 'full_time', screen_weight: 20, written_weight: 30,
    oral_weight: 50, pass_mark: 50, screen_criteria: {},
  });
  // What the last chosen category's profile put on the form. Anything still
  // equal to this is text nobody has touched, and may be replaced when the
  // category changes; anything different was typed by a person and is left
  // alone. Without it, correcting the category after writing the advert
  // would throw the advert away.
  const applied = useRef(null);
  const [profileNote, setProfileNote] = useState('');
  const [profileBusy, setProfileBusy] = useState(false);

  const set = (k) => (e) => setF((s) => ({ ...s, [k]: e.target.value }));
  const setCrit = (k) => (e) => {
    const raw = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
    setF((s) => ({ ...s, screen_criteria: { ...(s.screen_criteria || {}), [k]: raw } }));
  };
  const crit = f.screen_criteria || {};
  const weightTotal = Number(f.screen_weight || 0) + Number(f.written_weight || 0)
    + Number(f.oral_weight || 0);

  const chooseCategory = async (key) => {
    setF((s) => ({ ...s, staff_category: key }));
    setProfileNote('');
    if (!key) return;
    setProfileBusy(true);
    try {
      const draft = await api(`/job-profile/${encodeURIComponent(key)}`);
      const was = applied.current;
      setF((s) => ({ ...mergeProfile(s, draft, was), staff_category: key }));
      applied.current = draft;
      setProfileNote(draft.title || key);
    } catch (e) {
      // A category with no profile is not an error worth stopping for --
      // the form still works, it is simply empty.
      setProfileNote('');
      applied.current = null;
    } finally {
      setProfileBusy(false);
    }
  };

  return (
    <Modal title="Advertise a position" onClose={onClose} wide>
      <Row>
        <Fld label="Category of staff needed" required>
          <select style={input} value={f.staff_category}
            onChange={(e) => chooseCategory(e.target.value)}>
            <option value="">Select...</option>
            {(Array.isArray(categories) ? categories : []).map((c) => (
              <option key={c.key} value={c.key}>{c.label}</option>
            ))}
          </select>
        </Fld>
        <Fld label="Job title"
          hint="Left blank, the standard title for that category is used.">
          <input style={input} value={f.title || ''} onChange={set('title')} />
        </Fld>
      </Row>

      {profileBusy && (
        <div style={{ fontSize: 12.5, color: color.textSecondary, marginBottom: space(1) }}>
          Fetching the standard profile for this category...
        </div>
      )}
      {!profileBusy && profileNote && (
        <Banner tone="info" title={`Filled from the standard profile: ${profileNote}`}>
          This is a <strong>draft</strong> written for a wound-care
          manufacturer, not a finished advert. Read it, change anything that
          does not match the post you are filling, and delete anything that
          does not apply. Nothing is saved until you press Save.
          <br /><br />
          It carries <strong>no pay figure</strong> on purpose &mdash; what
          the role pays is yours to decide and to type in below. Changing the
          category again will refresh any wording you have not edited, and
          leave anything you have written alone.
        </Banner>
      )}
      <Row>
        <Fld label="Department">
          <input style={input} value={f.department || ''} onChange={set('department')} />
        </Fld>
        <Fld label="Location">
          <input style={input} value={f.location} onChange={set('location')} />
        </Fld>
      </Row>
      <Row>
        <Fld label="Employment type">
          <select style={input} value={f.employment_type} onChange={set('employment_type')}>
            {[['full_time', 'Full time'], ['part_time', 'Part time'],
              ['contract', 'Contract'], ['internship', 'Internship'],
              ['nysc', 'NYSC'], ['locum', 'Locum']].map(([v, l]) => (
                <option key={v} value={v}>{l}</option>
              ))}
          </select>
        </Fld>
        <Fld label="Number of positions">
          <input style={input} type="number" min="1" value={f.positions}
            onChange={set('positions')} />
        </Fld>
      </Row>
      <Row>
        <Fld label="Reports to">
          <input style={input} value={f.reports_to || ''} onChange={set('reports_to')} />
        </Fld>
        <Fld label="Closing date">
          <input style={input} type="date" value={f.closes_on || ''} onChange={set('closes_on')} />
        </Fld>
      </Row>

      {['summary', 'responsibilities', 'requirements', 'remuneration'].map((k) => (
        <Fld key={k} label={k === 'remuneration' ? 'Pay (shown on the advert)' : k[0].toUpperCase() + k.slice(1)}>
          <textarea style={{ ...input, minHeight: 72, resize: 'vertical' }}
            value={f[k] || ''} onChange={set(k)} />
        </Fld>
      ))}

      <Banner tone="info" title="What screening will compare an applicant against">
        Screening compares each application against the thresholds below. A
        threshold left blank is <strong>not</strong> counted as a failure
        &mdash; it is reported as "not compared", and carries no weight
        either way. Set none of them and screening can say nothing at all,
        which is why the standard profile fills them in.
      </Banner>
      <Row>
        <Fld label="Minimum qualification"
          hint="Something close below it scores partly, not zero.">
          <select style={input} value={crit.min_qualification || ''}
            onChange={setCrit('min_qualification')}>
            <option value="">No minimum &mdash; do not compare</option>
            {(Array.isArray(qualifications) ? qualifications : []).map((q) => (
              <option key={q} value={q}>{QUAL_LABEL[q] || q}</option>
            ))}
          </select>
        </Fld>
        <Fld label="Minimum years of experience">
          <input style={input} type="number" min="0" step="0.5"
            value={crit.min_years === undefined || crit.min_years === null
              ? '' : crit.min_years}
            onChange={setCrit('min_years')} />
        </Fld>
        <Fld label="Pay ceiling for this role"
          hint="Blank by default. No figure is suggested for you.">
          <input style={input} type="number" min="0"
            value={crit.salary_ceiling === undefined || crit.salary_ceiling === null
              ? '' : crit.salary_ceiling}
            onChange={setCrit('salary_ceiling')} />
        </Fld>
      </Row>
      <Fld label="Key terms to look for"
        hint="Separated by commas. Matched against what the applicant wrote about themselves.">
        <input style={input}
          value={Array.isArray(crit.keywords) ? crit.keywords.join(', ')
            : (crit.keywords || '')}
          onChange={(e) => setF((s) => ({
            ...s,
            screen_criteria: {
              ...(s.screen_criteria || {}),
              keywords: e.target.value.split(',').map((k) => k.trim())
                .filter(Boolean),
            },
          }))} />
      </Fld>
      <label style={{ display: 'flex', alignItems: 'center', gap: 8,
        fontSize: 13, marginBottom: space(2), color: color.text }}>
        <input type="checkbox" checked={!!crit.licence_required}
          onChange={setCrit('licence_required')} />
        A professional licence or registration is required for this role
      </label>

      <Banner tone="info" title="How this candidate will be scored">
        The three weights decide the final mark. A stage nobody was measured
        on is dropped and the rest are renormalised, so a candidate who never
        sat a written test is not given a zero for it.
      </Banner>
      <Row>
        <Fld label="Screening weight %">
          <input style={input} type="number" value={f.screen_weight} onChange={set('screen_weight')} />
        </Fld>
        <Fld label="Written weight %">
          <input style={input} type="number" value={f.written_weight} onChange={set('written_weight')} />
        </Fld>
        <Fld label="Oral weight %">
          <input style={input} type="number" value={f.oral_weight} onChange={set('oral_weight')} />
        </Fld>
        <Fld label="Pass mark %">
          <input style={input} type="number" value={f.pass_mark} onChange={set('pass_mark')} />
        </Fld>
      </Row>
      {weightTotal !== 100 && (
        <div style={{ fontSize: 12.5, color: color.warning, marginBottom: space(1) }}>
          The weights add up to {weightTotal}%, not 100%. That is allowed
          &mdash; they are normalised &mdash; but it is usually a typing slip.
        </div>
      )}

      <div style={{ display: 'flex', gap: 8, marginTop: space(2) }}>
        <Btn disabled={busy || !f.staff_category} onClick={() => onSave(f)}>
          Save as draft
        </Btn>
        <Btn variant="secondary" onClick={onClose}>Cancel</Btn>
      </div>
      <div style={{ fontSize: 12.5, color: color.textSecondary, marginTop: space(1) }}>
        A draft has no link. Publishing creates the application link and the
        WhatsApp message that states the category of staff needed.
      </div>
    </Modal>
  );
}

function OpeningDetail({ detail, categories, qualifications, act, busy,
  onChanged, onClose }) {
  const o = detail.opening || detail;
  const positions = Array.isArray(o.categories) ? o.categories : [];
  return (
    <Modal title={`${o.ref} — ${o.title}`} onClose={onClose} wide>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: space(2) }}>
        <Chip tone={STATUS_TONE[o.status]}>{o.status}</Chip>
        {/* Every position, not only the one the advert leads with: an
            advert covering three jobs that showed one category would read
            as the wrong advert. */}
        {positions.length > 0
          ? positions.map((c) => (
            <Chip key={c.staff_category}>{c.category_label}</Chip>
          ))
          : (o.category_label && <Chip>{o.category_label}</Chip>)}
        {o.location && <Chip>{o.location}</Chip>}
        {o.closes_on && <Chip tone="warning">closes {o.closes_on}</Chip>}
        {o.apply_opened_count !== undefined && (
          <Chip tone="info">link opened {o.apply_opened_count} times</Chip>
        )}
      </div>
      {o.share_message && (
        <>
          <Label>The message that was sent</Label>
          <div style={{ ...mono, whiteSpace: 'pre-wrap', marginBottom: space(2) }}>
            {o.share_message}
          </div>
          <div style={{ fontSize: 12.5, color: color.textSecondary, marginBottom: space(2) }}>
            Kept as a record of what people were actually told. It is not
            rewritten when the advert changes &mdash; if it were, nothing
            would any longer say what was sent.
          </div>
        </>
      )}

      <CurrentShareMessage openingId={o.id} sent={o.share_message} />
      <PositionsPanel opening={o} categories={categories}
        qualifications={qualifications} act={act} busy={busy}
        onChanged={onChanged} />

      {['summary', 'responsibilities', 'requirements', 'remuneration'].map((k) => (
        o[k] ? (
          <div key={k} style={{ marginBottom: space(2) }}>
            <Label>{k}</Label>
            <div style={{ whiteSpace: 'pre-wrap', fontSize: 13.5 }}>{o[k]}</div>
          </div>
        ) : null
      ))}
      {(detail.events || []).length > 0 && (
        <>
          <Label>History</Label>
          <DataTable
            cols={[{ key: 'when', label: 'When' }, { key: 'what', label: 'What' },
              { key: 'who', label: 'Who' }]}
            rows={detail.events}
            render={(r, c) => {
              if (c.key === 'when') return new Date(r.created_at).toLocaleString();
              if (c.key === 'what') return (r.event_type || '').replace(/_/g, ' ');
              return r.actor_label || '—';
            }} />
        </>
      )}
    </Modal>
  );
}

/* ------------------------------------------------------------------ *
 * The positions one advert covers
 *
 * An advert may carry several staff categories, and positions may be added
 * to one that is ALREADY PUBLISHED. That is the point: the link in people's
 * phones starts accepting the new position immediately, and nothing is
 * reissued. Every link in this module is shown once, and reissuing one
 * destroys the copy the holder has -- so a design that needed a new link to
 * widen an advert would cost the company every applicant who had not yet
 * opened the old one.
 *
 * Each position carries its own screening thresholds, because a driver and
 * an accountant measured against one bar produce two numbers of which at
 * least one is meaningless, with nothing on screen to say which.
 * ------------------------------------------------------------------ */

/**
 * The advert as it reads TODAY.
 *
 * The stored message is a record of what was sent, frozen at publish time
 * and built from the leading position alone. Positions can be added and
 * removed afterwards, so it goes stale -- and a stale advert pasted into a
 * group recruits for a job that is no longer open and hides one that is.
 *
 * WHY THE LINK IS A BOX THE USER FILLS IN
 * ---------------------------------------
 * The application link is shown once and only its fingerprint is stored,
 * so the server genuinely cannot put it back. The only way to get a
 * working link out of the server is to reissue -- which mints a new token
 * and stops the one already sitting in people's WhatsApp from working.
 * Rebuilding a wording is not worth breaking a live link for.
 *
 * So the link is pasted in here and substituted IN THE BROWSER. It is
 * never sent to the server, never stored, and never logged. That is the
 * point: the link is a password, and this screen should not be a new place
 * one gets written down.
 */
function CurrentShareMessage({ openingId, sent }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [link, setLink] = useState('');
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let live = true;
    setData(null);
    api(`/openings/${openingId}/share-message`)
      .then((d) => { if (live) { setData(d); setError(''); } })
      .catch((e) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [openingId]);

  if (error) {
    return (
      <Banner tone="warning" title="The current message could not be built">
        {error}
      </Banner>
    );
  }
  if (!data) return <Skeleton h={90} />;

  const typed = link.trim();
  const text = typed
    ? data.message.split(data.placeholder).join(typed)
    : data.message;
  const ready = Boolean(typed);

  return (
    <div style={{ marginBottom: space(2) }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: 4 }}>
        <Label>The message as it reads now</Label>
        <div style={{ flex: 1 }} />
        {data.positions.length > 1 && (
          <Chip tone="info">{data.positions.length} positions named</Chip>
        )}
        {sent && data.differs_from_sent && (
          <Chip tone="warning">differs from what was sent</Chip>
        )}
      </div>

      {sent && data.differs_from_sent && (
        <Banner tone="warning" title="The advert has changed since it was sent">
          The message already in circulation does not describe what is open
          now. Send this one to the same places, using the same link &mdash;
          people who received the first one can use either.
        </Banner>
      )}

      <div style={{ ...mono, whiteSpace: 'pre-wrap', marginBottom: space(1) }}>
        {text}
      </div>

      <Fld
        label="Your existing application link"
        hint={'Paste the link you already sent. It is put into the message '
          + 'here in your browser and is never sent to the server or stored. '
          + 'Do NOT reissue to get one -- that would stop the link people '
          + 'are already holding from working.'}
      >
        <input
          style={input}
          value={link}
          onChange={(e) => { setLink(e.target.value); setCopied(false); }}
          placeholder="https://erp.bonnesantemedicals.com/apply/..."
          autoComplete="off"
          spellCheck={false} />
      </Fld>

      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <Btn
          size="sm"
          onClick={() => {
            const p = navigator.clipboard
              && navigator.clipboard.writeText(text);
            if (p) p.then(() => setCopied(true)).catch(() => setCopied(false));
          }}>
          {ready ? 'Copy the message' : 'Copy (link not filled in yet)'}
        </Btn>
        {copied && (
          <span style={{ fontSize: 12.5, color: color.success }}>
            Copied.
          </span>
        )}
        {!ready && (
          <span style={{ fontSize: 12.5, color: color.textSecondary }}>
            Without a link the message still carries {data.placeholder}, so
            you will see it if you paste it somewhere by mistake.
          </span>
        )}
      </div>
    </div>
  );
}


function PositionsPanel({ opening, categories, qualifications, act, busy,
  onChanged }) {
  const rows = Array.isArray(opening.categories) ? opening.categories : [];
  const [adding, setAdding] = useState(false);
  // The row open in the dialog, or null. Editing and adding share one
  // dialog, because they are the same five fields and two dialogs drift.
  const [editing, setEditing] = useState(null);
  // What the server reported after the last edit: how many applications
  // were already screened against the old thresholds. Their scores stand,
  // and saying so beats letting somebody assume a recalculation happened.
  const [editNote, setEditNote] = useState('');
  const taken = rows.map((r) => r.staff_category);
  const available = (Array.isArray(categories) ? categories : [])
    .filter((c) => taken.indexOf(c.key) === -1);
  const live = opening.status === 'open';
  const closed = ['closed', 'filled', 'cancelled'].indexOf(opening.status) >= 0;

  return (
    <div style={{ marginBottom: space(2) }}>
      <Label>Positions on this advert</Label>
      <DataTable
        cols={[
          { key: 'pos', label: 'Position' },
          { key: 'cat', label: 'Category' },
          { key: 'n', label: 'Openings', align: 'right' },
          { key: 'bar', label: 'Screened against' },
          { key: 'do', label: '', align: 'right' },
        ]}
        rows={rows}
        empty="No positions recorded. This advert predates multi-position adverts; its own category still applies."
        render={(r, c) => {
          if (c.key === 'pos') {
            return (
              <span>
                <strong>{r.title || r.category_label}</strong>
                {r.is_primary && (
                  <>
                    {' '}<Chip tone="info">leads the advert</Chip>
                  </>
                )}
              </span>
            );
          }
          if (c.key === 'cat') return r.category_label || r.staff_category;
          if (c.key === 'n') return r.positions;
          if (c.key === 'bar') return <CriteriaSummary crit={r.screen_criteria} />;
          return (
            <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end', flexWrap: 'wrap' }}>
              <Btn size="sm" variant="secondary" disabled={busy}
                onClick={() => { setEditNote(''); setEditing(r); }}>
                Edit
              </Btn>
              {r.is_primary ? (
                <span style={{ fontSize: 12, color: color.textSecondary, alignSelf: 'center' }}>
                  close the advert to drop it
                </span>
              ) : (
                <Btn size="sm" variant="danger" disabled={busy} onClick={async () => {
                  const ok = await act(
                    () => del(`/openings/${opening.id}/categories/${encodeURIComponent(r.staff_category)}`),
                    'Position removed. The link still works for the rest.');
                  if (ok) onChanged();
                }}>
                  Remove
                </Btn>
              )}
            </div>
          );
        }} />

      {closed ? (
        <div style={{ fontSize: 12.5, color: color.textSecondary, marginTop: space(1) }}>
          This advert is {opening.status}, so its link no longer works.
          Adding a position would attract applicants the link would then
          refuse.
        </div>
      ) : (
        <div style={{ marginTop: space(1) }}>
          <Btn size="sm" variant="secondary" disabled={busy || available.length === 0}
            onClick={() => setAdding(true)}>
            Add another position
          </Btn>
          {available.length === 0 && (
            <span style={{ fontSize: 12.5, color: color.textSecondary, marginLeft: space(1) }}>
              Every staff category is already on this advert.
            </span>
          )}
          {live && available.length > 0 && (
            <div style={{ fontSize: 12.5, color: color.textSecondary, marginTop: space(1) }}>
              The application link already in circulation keeps working and
              starts offering the new position at once. It is not reissued,
              so nobody holding it loses it.
            </div>
          )}
        </div>
      )}

      {editNote && (
        <div style={{ marginTop: space(1) }}>
          <Banner tone="warning" title="Already-screened applications keep their scores">
            {editNote}
          </Banner>
        </div>
      )}

      {adding && (
        <PositionDialog
          categories={available}
          qualifications={qualifications}
          busy={busy}
          onClose={() => setAdding(false)}
          onSave={async (data) => {
            const out = await act(
              () => post(`/openings/${opening.id}/categories`, data),
              'Position added. The existing link now offers it too.');
            if (out) { setAdding(false); onChanged(); }
          }} />
      )}

      {editing && (
        <PositionDialog
          existing={editing}
          qualifications={qualifications}
          busy={busy}
          onClose={() => setEditing(null)}
          onSave={async (data) => {
            const out = await act(
              () => patch(
                `/openings/${opening.id}/categories/${encodeURIComponent(editing.staff_category)}`,
                data),
              'Position updated. The link is unchanged.');
            if (out) {
              setEditing(null);
              if (out.already_screened > 0) {
                setEditNote(
                  `${out.already_screened} application(s) for this position `
                  + 'were already screened against the old thresholds. Their '
                  + 'scores stand -- a score records a judgement made at a '
                  + 'time, and rewriting it would change a decision somebody '
                  + 'may already have acted on. Only applications still '
                  + 'waiting to be screened will meet the new bar.');
              }
              onChanged();
            }
          }} />
      )}
    </div>
  );
}

function CriteriaSummary({ crit }) {
  const c = crit || {};
  const bits = [];
  if (c.min_qualification) {
    bits.push(QUAL_LABEL[c.min_qualification] || c.min_qualification);
  }
  if (c.min_years || c.min_years === 0) bits.push(`${c.min_years}+ years`);
  if (c.licence_required) bits.push('licence');
  if (c.keywords) bits.push('key terms');
  if (bits.length === 0) {
    return (
      <span style={{ fontSize: 12.5, color: color.textSecondary }}>
        the advert&rsquo;s own thresholds
      </span>
    );
  }
  return <span style={{ fontSize: 12.5 }}>{bits.join(' - ')}</span>;
}

/**
 * Add a position, or edit one. The same five fields either way, so the same
 * dialog: two components holding one form drift, and the day they drift is
 * the day the edit form stops offering a field the add form has.
 *
 * In edit mode the CATEGORY is fixed and shown rather than offered. Turning
 * a store keeper into a driver is not an edit -- the thresholds, the written
 * paper and anybody who already applied all belong to the old position --
 * so that is a remove and an add, and the server refuses the remove once
 * somebody has applied.
 */
function PositionDialog({ existing, categories, qualifications, busy,
  onClose, onSave }) {
  const isEdit = !!existing;
  const [f, setF] = useState(() => (existing ? {
    staff_category: existing.staff_category,
    title: existing.title || '',
    positions: existing.positions || 1,
    screen_criteria: existing.screen_criteria || {},
  } : {
    staff_category: '', title: '', positions: 1, screen_criteria: {},
  }));
  const applied = useRef(null);
  const [profileNote, setProfileNote] = useState('');
  const [profileBusy, setProfileBusy] = useState(false);
  const crit = f.screen_criteria || {};

  const set = (k) => (e) => setF((s) => ({ ...s, [k]: e.target.value }));
  const setCrit = (k) => (e) => {
    const raw = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
    setF((s) => ({ ...s, screen_criteria: { ...(s.screen_criteria || {}), [k]: raw } }));
  };

  // Same rule as the new-advert form: a field is replaced only if it is
  // blank or still exactly what the last profile put there, so correcting
  // the category never throws away something somebody typed.
  const chooseCategory = async (key) => {
    setF((s) => ({ ...s, staff_category: key }));
    setProfileNote('');
    if (!key) return;
    setProfileBusy(true);
    try {
      const draft = await api(`/job-profile/${encodeURIComponent(key)}`);
      const was = applied.current;
      setF((s) => ({ ...mergeProfile(s, draft, was), staff_category: key }));
      applied.current = draft;
      setProfileNote(draft.title || key);
    } catch (e) {
      setProfileNote('');
      applied.current = null;
    } finally {
      setProfileBusy(false);
    }
  };

  return (
    <Modal
      title={isEdit
        ? `Edit ${existing.title || existing.category_label}`
        : 'Add a position to this advert'}
      onClose={onClose} wide>
      <Banner tone="info" title="The link does not change">
        The application link already sent out keeps working either way.
        Nothing is reissued, so nobody holding the link loses it.
      </Banner>

      {isEdit && existing.is_primary && (
        <Banner tone="warning" title="This is the position the advert leads with">
          Its title and number of openings are the advert&rsquo;s own, so
          changing them here changes the advert itself. The message already
          sent out is not rewritten &mdash; it is in people&rsquo;s phones
          and cannot be recalled.
        </Banner>
      )}

      <Row>
        {isEdit ? (
          <Fld label="Category of staff needed"
            hint="A position's category cannot be changed. Remove it and add the other one instead.">
            <input style={{ ...input, background: color.surfaceSubtle || '#F1F5F9' }}
              readOnly
              value={existing.category_label || existing.staff_category} />
          </Fld>
        ) : (
          <Fld label="Category of staff needed" required>
            <select style={input} value={f.staff_category}
              onChange={(e) => chooseCategory(e.target.value)}>
              <option value="">Select...</option>
              {(categories || []).map((c) => (
                <option key={c.key} value={c.key}>{c.label}</option>
              ))}
            </select>
          </Fld>
        )}
        <Fld label="Job title"
          hint="Left blank, the standard title for that category is used.">
          <input style={input} value={f.title || ''} onChange={set('title')} />
        </Fld>
      </Row>

      {profileBusy && (
        <div style={{ fontSize: 12.5, color: color.textSecondary, marginBottom: space(1) }}>
          Fetching the standard profile for this category...
        </div>
      )}
      {!profileBusy && profileNote && (
        <div style={{ fontSize: 12.5, color: color.textSecondary, marginBottom: space(1) }}>
          Thresholds filled from the standard profile for{' '}
          <strong>{profileNote}</strong>. Change anything that does not match
          the post you are filling.
        </div>
      )}

      <Row>
        <Fld label="Number of openings">
          <input style={input} type="number" min="1" max="99" value={f.positions}
            onChange={set('positions')} />
        </Fld>
        <Fld label="Minimum qualification"
          hint="Left blank, qualification is not compared.">
          <select style={input} value={crit.min_qualification || ''}
            onChange={setCrit('min_qualification')}>
            <option value="">Not compared</option>
            {(Array.isArray(qualifications) ? qualifications : []).map((q) => (
              <option key={q} value={q}>{QUAL_LABEL[q] || q}</option>
            ))}
          </select>
        </Fld>
      </Row>
      <Row>
        <Fld label="Minimum years of experience"
          hint="Left blank, experience is not compared.">
          <input style={input} type="number" min="0" max="70" step="0.5"
            value={crit.min_years === undefined ? '' : crit.min_years}
            onChange={setCrit('min_years')} />
        </Fld>
        <Fld label="Key terms to look for"
          hint="Comma separated. Matched against the application text.">
          <input style={input} value={crit.keywords || ''}
            onChange={setCrit('keywords')} />
        </Fld>
      </Row>
      <Fld label="Driver's licence">
        <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13.5 }}>
          <input type="checkbox" checked={!!crit.licence_required}
            onChange={setCrit('licence_required')} />
          A current licence is required for this position
        </label>
      </Fld>

      <div style={{ fontSize: 12.5, color: color.textSecondary, margin: `${space(1)}px 0` }}>
        Applicants who choose this position are screened against these
        thresholds and sat on the paper written for this category. Leave a
        box blank and that check is simply not made &mdash; a blank is not a
        zero.
      </div>

      <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
        <Btn variant="ghost" onClick={onClose}>Cancel</Btn>
        <Btn disabled={busy || !f.staff_category}
          onClick={() => {
            const payload = {
              title: (f.title || '').trim() || undefined,
              positions: Math.max(1, Number(f.positions) || 1),
              screen_criteria: f.screen_criteria || {},
            };
            // The category is the address of the row being edited, not a
            // field of it, so it is sent only when creating.
            if (!isEdit) payload.staff_category = f.staff_category;
            onSave(payload);
          }}>
          {isEdit ? 'Save this position' : 'Add this position'}
        </Btn>
      </div>
    </Modal>
  );
}

/* ------------------------------------------------------------------ *
 * 2. Applications
 * ------------------------------------------------------------------ */

function Applications({ act, busy, openings, setOnceLink }) {
  const [rows, setRows] = useState(null);
  const [openingId, setOpeningId] = useState('');
  const [status, setStatus] = useState('');
  const [detail, setDetail] = useState(null);
  const [inviting, setInviting] = useState(null);

  const load = useCallback(async () => {
    const q = [];
    if (openingId) q.push(`opening_id=${openingId}`);
    if (status) q.push(`status=${status}`);
    try {
      setRows(await api(`/applications${q.length ? `?${q.join('&')}` : ''}`));
    } catch (e) { /* surfaced by the caller's error box on the next action */ }
  }, [openingId, status]);

  useEffect(() => { load(); }, [load]);

  return (
    <>
      <Card>
        <SectionTitle right={(
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            <select style={{ ...input, width: 'auto' }} value={openingId}
              onChange={(e) => setOpeningId(e.target.value)}>
              <option value="">All positions</option>
              {(openings || []).map((o) => (
                <option key={o.id} value={o.id}>{o.ref} — {o.title}</option>
              ))}
            </select>
            <select style={{ ...input, width: 'auto' }} value={status}
              onChange={(e) => setStatus(e.target.value)}>
              <option value="">Any status</option>
              {Object.keys(STATUS_TONE).slice(0, 12).map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </select>
            {openingId && (
              <Btn size="sm" variant="secondary" disabled={busy} onClick={async () => {
                const out = await act(() => post(`/openings/${openingId}/screen`));
                if (out) {
                  load();
                }
              }}>
                Screen them all
              </Btn>
            )}
            <Btn size="sm" variant="ghost" icon="refresh" onClick={load}>Refresh</Btn>
          </div>
        )}>
          Applications
        </SectionTitle>

        {!rows ? <Skeleton h={160} /> : (
          <DataTable
            cols={[
              { key: 'ref', label: 'Ref' },
              { key: 'name', label: 'Candidate' },
              { key: 'position', label: 'Position' },
              { key: 'qual', label: 'Qualification' },
              { key: 'exp', label: 'Years', align: 'right' },
              { key: 'screen', label: 'Screen', align: 'right' },
              { key: 'status', label: 'Status' },
              { key: 'do', label: '', align: 'right' },
            ]}
            rows={rows}
            empty="Nothing received yet."
            render={(r, c) => {
              if (c.key === 'ref') return <code style={{ fontSize: 12 }}>{r.ref}</code>;
              if (c.key === 'name') return <strong>{r.full_name}</strong>;
              if (c.key === 'position') return r.opening_title || '—';
              if (c.key === 'qual') return (r.highest_qualification || '—').toUpperCase();
              if (c.key === 'exp') return r.years_experience ?? '—';
              if (c.key === 'screen') {
                return r.screen_score === null || r.screen_score === undefined
                  ? <span style={{ color: color.textMuted }}>—</span>
                  : <strong>{r.screen_score}%</strong>;
              }
              if (c.key === 'status') return <Chip tone={STATUS_TONE[r.status]}>{r.status}</Chip>;
              return (
                <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end', flexWrap: 'wrap' }}>
                  <Btn size="sm" variant="ghost" onClick={async () => {
                    const d = await act(() => api(`/applications/${r.id}`));
                    if (d) setDetail(d);
                  }}>Open</Btn>
                  <Btn size="sm" variant="secondary" disabled={busy} onClick={async () => {
                    const out = await act(() => post(`/applications/${r.id}/screen`));
                    if (out) load();
                  }}>Screen</Btn>
                  <Btn size="sm" onClick={() => setInviting(r)}>Invite</Btn>
                </div>
              );
            }}
          />
        )}
      </Card>

      {detail && (
        <ApplicationDetail detail={detail} busy={busy} act={act}
          onClose={() => setDetail(null)}
          onChanged={() => { load(); setDetail(null); }} />
      )}

      {inviting && (
        <InviteDialog application={inviting} busy={busy}
          onClose={() => setInviting(null)}
          onSave={async (data) => {
            const out = await act(
              () => post(`/applications/${inviting.id}/invitations`, data),
              'Invitation recorded. Copy the message and send it.');
            if (out) {
              setOnceLink({
                title: `Invitation — ${inviting.full_name}`,
                link: out.candidate_link || '(the candidate already has their link)',
                share_message: out.message,
              });
              setInviting(null);
              load();
            }
          }} />
      )}
    </>
  );
}

function ApplicationDetail({ detail, busy, act, onClose, onChanged }) {
  const a = detail.application || detail;
  const analysis = detail.analysis;
  const [status, setStatus] = useState('');
  const [reason, setReason] = useState('');

  return (
    <Modal title={`${a.ref} — ${a.full_name}`} onClose={onClose} wide>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: space(2) }}>
        <Chip tone={STATUS_TONE[a.status]}>{a.status}</Chip>
        {a.opening_title && <Chip>{a.opening_title}</Chip>}
        {a.phone && <Chip tone="info">{a.phone}</Chip>}
        {a.email && <Chip tone="info">{a.email}</Chip>}
      </div>

      <Row>
        {[['Qualification', (a.highest_qualification || '—').toUpperCase()],
          ['Course', a.course_of_study], ['Institution', a.institution],
          ['Graduated', a.graduation_year], ['Experience', a.years_experience],
          ['Current employer', a.current_employer],
          ['Current position', a.current_position],
          ['Expected pay', a.expected_salary ? naira(a.expected_salary) : null],
          ['NYSC', a.nysc_status], ['State', a.state_of_origin],
          ['Licence', a.has_licence ? 'Yes' : 'No']].map(([k, v]) => (
            v ? (
              <div key={k} style={{ flex: '1 1 150px' }}>
                <Label>{k}</Label>
                <div style={{ fontSize: 13.5 }}>{v}</div>
              </div>
            ) : null
          ))}
      </Row>

      {a.cover_note && (
        <div style={{ marginTop: space(2) }}>
          <Label>What they wrote</Label>
          <div style={{ whiteSpace: 'pre-wrap', fontSize: 13.5 }}>{a.cover_note}</div>
        </div>
      )}

      {analysis && (
        <div style={{ marginTop: space(3) }}>
          <SectionTitle right={<strong style={{ fontSize: 18 }}>{analysis.score}%</strong>}>
            Screening against the stated criteria
          </SectionTitle>
          <div style={{ fontSize: 13.5, marginBottom: space(1) }}>{analysis.summary}</div>
          {(analysis.blockers || []).length > 0 && (
            <Banner tone="danger" title="Does not meet a stated requirement">
              {analysis.blockers.join('; ')}
            </Banner>
          )}
          {(analysis.unassessable || []).length > 0 && (
            <Banner tone="warning" title="Cannot be assessed from what was submitted">
              {analysis.unassessable.join('; ')}
            </Banner>
          )}
          <DataTable
            cols={[{ key: 'check', label: 'Check' }, { key: 'weight', label: 'Weight', align: 'right' },
              { key: 'verdict', label: 'Verdict' }, { key: 'note', label: 'Note' }]}
            rows={analysis.checks || []}
            render={(r, c) => {
              if (c.key === 'check') return r.check;
              if (c.key === 'weight') return r.weight;
              if (c.key === 'verdict') {
                const tone = r.verdict === 'pass' ? 'success'
                  : (r.verdict === 'fail' ? 'danger' : 'neutral');
                return <Chip tone={tone}>{r.verdict}</Chip>;
              }
              return <span style={{ color: color.textSecondary }}>{r.note}</span>;
            }} />
          <div style={{ fontSize: 12.5, color: color.textSecondary, marginTop: space(1) }}>
            A screening score is a sort order, not a decision. Read what they
            wrote before you act on it.
          </div>
        </div>
      )}

      <div style={{ marginTop: space(3), borderTop: `1px solid ${color.border}`, paddingTop: space(2) }}>
        <Label>Move this application</Label>
        <Row>
          <select style={input} value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Select a status...</option>
            {['screened', 'shortlisted', 'invited', 'interviewed', 'rejected',
              'unsuitable', 'withdrawn'].map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
          </select>
          <input style={input} placeholder="Reason (required to reject)"
            value={reason} onChange={(e) => setReason(e.target.value)} />
          <Btn disabled={busy || !status} onClick={async () => {
            const out = await act(
              () => post(`/applications/${a.id}/status`, { status, reason }),
              'Updated.');
            if (out) onChanged();
          }}>
            Apply
          </Btn>
        </Row>
      </div>
    </Modal>
  );
}

function InviteDialog({ application, busy, onClose, onSave }) {
  const [f, setF] = useState({ stage: 'oral', mode: 'in_person',
    venue: 'Bonnesante Medicals, Enugu', duration_minutes: 30 });
  const set = (k) => (e) => setF((s) => ({ ...s, [k]: e.target.value }));
  return (
    <Modal title={`Invite ${application.full_name}`} onClose={onClose}>
      <Row>
        <Fld label="Stage">
          <select style={input} value={f.stage} onChange={set('stage')}>
            {['written', 'oral', 'panel', 'practical'].map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </Fld>
        <Fld label="Mode">
          <select style={input} value={f.mode} onChange={set('mode')}>
            {[['in_person', 'In person'], ['video', 'Video'], ['phone', 'Phone']].map(([v, l]) => (
              <option key={v} value={v}>{l}</option>
            ))}
          </select>
        </Fld>
      </Row>
      <Row>
        <Fld label="Date and time">
          <input style={input} type="datetime-local" value={f.scheduled_for || ''}
            onChange={set('scheduled_for')} />
        </Fld>
        <Fld label="Minutes">
          <input style={input} type="number" value={f.duration_minutes}
            onChange={set('duration_minutes')} />
        </Fld>
      </Row>
      {f.mode === 'in_person' && (
        <Fld label="Venue" required
          hint="An in-person invitation that does not say where is not an invitation.">
          <input style={input} value={f.venue || ''} onChange={set('venue')} />
        </Fld>
      )}
      <Fld label="Anything they should bring or know">
        <textarea style={{ ...input, minHeight: 70, resize: 'vertical' }}
          value={f.instructions || ''} onChange={set('instructions')} />
      </Fld>
      <div style={{ display: 'flex', gap: 8 }}>
        <Btn disabled={busy} onClick={() => onSave(f)}>Create invitation</Btn>
        <Btn variant="secondary" onClick={onClose}>Cancel</Btn>
      </div>
    </Modal>
  );
}

/* ------------------------------------------------------------------ *
 * 3. Tests and questions
 * ------------------------------------------------------------------ */

function Papers({ act, busy, openings }) {
  const [banks, setBanks] = useState(null);
  const [openingId, setOpeningId] = useState('');
  const [viewing, setViewing] = useState(null);
  const [writing, setWriting] = useState(null);
  const [library, setLibrary] = useState(null);

  const load = useCallback(async () => {
    const q = openingId ? `?opening_id=${openingId}` : '';
    try { setBanks(await api(`/banks${q}`)); } catch (e) { /* shown on action */ }
  }, [openingId]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { api('/library').then(setLibrary).catch(() => {}); }, []);

  return (
    <>
      <Card>
        <SectionTitle right={(
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            <select style={{ ...input, width: 'auto' }} value={openingId}
              onChange={(e) => setOpeningId(e.target.value)}>
              <option value="">All positions</option>
              {(openings || []).map((o) => (
                <option key={o.id} value={o.id}>{o.ref} — {o.title}</option>
              ))}
            </select>
            {openingId && ['written_mcq', 'oral'].map((stage) => (
              <Btn key={stage} size="sm" disabled={busy} onClick={async () => {
                const out = await act(
                  () => post(`/openings/${openingId}/banks/generate`, { stage }),
                  'Draft bank created. Read it before you publish it.');
                if (out) load();
              }}>
                Generate {stage === 'oral' ? 'oral' : 'written'}
              </Btn>
            ))}
            <Btn size="sm" variant="ghost" icon="refresh" onClick={load}>Refresh</Btn>
          </div>
        )}>
          Question banks
        </SectionTitle>

        <Banner tone="info" title="Where these questions come from">
          They are selected and shuffled from a written library that is in the
          code and can be read, reviewed and argued with. Nothing is invented
          per candidate: a question nobody saw before it was asked cannot be
          compared between candidates or defended afterwards. Edit the draft
          to suit the vacancy, then publish. <strong>Write questions</strong>
          adds your own, pasted as markdown: multiple choice with the answer
          key, and essays with a marking scheme a person marks by hand.
          {library && Array.isArray(library.categories)
            && ` The library covers ${library.categories.length} staff categories.`}
        </Banner>

        {!banks ? <Skeleton h={140} /> : (
          <DataTable
            cols={[
              { key: 'title', label: 'Bank' },
              { key: 'stage', label: 'Stage' },
              { key: 'q', label: 'Questions', align: 'right' },
              { key: 'serve', label: 'Served', align: 'right' },
              { key: 'status', label: 'Status' },
              { key: 'do', label: '', align: 'right' },
            ]}
            rows={banks}
            empty="No banks yet. Choose a position and generate one."
            render={(r, c) => {
              if (c.key === 'title') return <strong>{r.title}</strong>;
              if (c.key === 'stage') return (r.stage || '').replace(/_/g, ' ');
              if (c.key === 'q') return r.question_count ?? '—';
              if (c.key === 'serve') return r.serve_count ?? '—';
              if (c.key === 'status') return <Chip tone={STATUS_TONE[r.status]}>{r.status}</Chip>;
              return (
                <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                  <Btn size="sm" variant="ghost" onClick={async () => {
                    // ?answers=true -- the only place outside the interview
                    // tab that asks for the key, and it is for the person
                    // setting the paper, not serving it.
                    const d = await act(() => api(`/banks/${r.id}?answers=true`));
                    if (d) setViewing(d);
                  }}>Review</Btn>
                  <Btn size="sm" variant="secondary"
                    onClick={() => setWriting(r)}>
                    Write questions
                  </Btn>
                  {r.status === 'draft' && (
                    <Btn size="sm" disabled={busy} onClick={async () => {
                      const out = await act(() => post(`/banks/${r.id}/publish`),
                        'Published. It can now be served to candidates.');
                      if (out) load();
                    }}>Publish</Btn>
                  )}
                  {r.status === 'published' && (
                    <Btn size="sm" variant="danger" disabled={busy} onClick={async () => {
                      const out = await act(() => post(`/banks/${r.id}/retire`,
                        { reason: 'Retired from the recruitment desk' }),
                      'Retired. Papers already sat are unaffected.');
                      if (out) load();
                    }}>Retire</Btn>
                  )}
                </div>
              );
            }}
          />
        )}
      </Card>

      {viewing && <BankReview bank={viewing} onClose={() => setViewing(null)} />}

      {writing && (
        <QuestionWriter
          bank={writing}
          api={api}
          busy={busy}
          onClose={() => setWriting(null)}
          onSaved={load} />
      )}
    </>
  );
}

function BankReview({ bank, onClose }) {
  const b = bank.bank || bank;
  const questions = bank.questions || [];
  return (
    <Modal title={b.title} onClose={onClose} wide>
      <Banner tone="warning" title="This view contains the answers">
        Model answers and marking guides are on this screen. Do not show it to
        a candidate, and do not project it in a room one is sitting in.
      </Banner>
      <div style={{ fontSize: 13, color: color.textSecondary, marginBottom: space(2) }}>
        {questions.length} questions &middot; {b.serve_count} served per
        candidate &middot; pass mark {b.pass_mark}%
        {b.duration_minutes ? ` · ${b.duration_minutes} minutes` : ''}
      </div>
      {questions.map((q, i) => (
        <div key={q.id} style={{
          border: `1px solid ${color.border}`, borderRadius: radius.md,
          padding: space(1.5), marginBottom: space(1),
        }}>
          <div style={{ fontSize: 12, color: color.textSecondary, fontWeight: 600 }}>
            {i + 1}. {q.competency || q.kind} &middot; {q.max_marks} mark
            {q.max_marks === 1 ? '' : 's'}
          </div>
          <div style={{ fontSize: 14, margin: '4px 0 6px' }}>{q.prompt}</div>
          {(q.options || []).map((o) => (
            <div key={o.key} style={{
              fontSize: 13, padding: '3px 0',
              color: o.key === q.correct_option ? color.success : color.text,
              fontWeight: o.key === q.correct_option ? 700 : 400,
            }}>
              {(o.key || '').toUpperCase()}. {o.text}
              {o.key === q.correct_option ? '  ✓' : ''}
            </div>
          ))}
          {q.model_answer && (
            <div style={{ marginTop: 6 }}>
              <Label>Model answer</Label>
              <div style={{ fontSize: 13, whiteSpace: 'pre-wrap' }}>{q.model_answer}</div>
            </div>
          )}
          {q.marking_guide && (
            <div style={{ marginTop: 6 }}>
              <Label>Marking guide</Label>
              <div style={{ fontSize: 13, whiteSpace: 'pre-wrap' }}>{q.marking_guide}</div>
            </div>
          )}
        </div>
      ))}
    </Modal>
  );
}

/* ------------------------------------------------------------------ *
 * 4. The interview
 * ------------------------------------------------------------------ */

function Interview({ act, busy, openings }) {
  const [openingId, setOpeningId] = useState('');
  const [rows, setRows] = useState(null);
  const [paper, setPaper] = useState(null);

  const load = useCallback(async () => {
    const q = openingId ? `?opening_id=${openingId}` : '';
    try { setRows(await api(`/applications${q}`)); }
    catch (e) { /* shown on action */ }
  }, [openingId]);

  useEffect(() => { load(); }, [load]);

  if (paper) {
    return <InterviewPaper paper={paper} act={act} busy={busy}
      onClose={() => { setPaper(null); load(); }} />;
  }

  return (
    <Card>
      <SectionTitle right={(
        <select style={{ ...input, width: 'auto' }} value={openingId}
          onChange={(e) => setOpeningId(e.target.value)}>
          <option value="">All positions</option>
          {(openings || []).map((o) => (
            <option key={o.id} value={o.id}>{o.ref} — {o.title}</option>
          ))}
        </select>
      )}>
        Oral interview
      </SectionTitle>

      <Banner tone="warning" title="For interviewers only">
        Opening a candidate here shows the model answers and the marking
        guide. Each panellist scores on their own sheet, under their own
        name &mdash; a panel that agrees because one person filled in the
        form for everybody has not actually agreed.
      </Banner>

      {!rows ? <Skeleton h={140} /> : (
        <DataTable
          cols={[{ key: 'ref', label: 'Ref' }, { key: 'name', label: 'Candidate' },
            { key: 'position', label: 'Position' }, { key: 'status', label: 'Status' },
            { key: 'do', label: '', align: 'right' }]}
          rows={rows}
          empty="Nobody to interview yet."
          render={(r, c) => {
            if (c.key === 'ref') return <code style={{ fontSize: 12 }}>{r.ref}</code>;
            if (c.key === 'name') return <strong>{r.full_name}</strong>;
            if (c.key === 'position') return r.opening_title || '—';
            if (c.key === 'status') return <Chip tone={STATUS_TONE[r.status]}>{r.status}</Chip>;
            return (
              <Btn size="sm" disabled={busy} onClick={async () => {
                const p = await act(() => api(`/applications/${r.id}/interview`));
                if (p) {
                  const a = await act(() => post(`/applications/${r.id}/assessment`,
                    { bank_id: p.bank ? p.bank.id : null }));
                  if (a) setPaper({ ...p, assessment: a });
                }
              }}>
                Interview
              </Btn>
            );
          }} />
      )}
    </Card>
  );
}

function InterviewPaper({ paper, act, busy, onClose }) {
  const a = paper.application;
  const assessmentId = paper.assessment.assessment_id;
  const [marks, setMarks] = useState({});
  const [remarks, setRemarks] = useState({});
  const [saved, setSaved] = useState({});
  const [f, setF] = useState({ recommendation: '' });
  const [panel, setPanel] = useState(paper.panel || []);

  const set = (k) => (e) => setF((s) => ({ ...s, [k]: e.target.value }));
  const strong = f.recommendation === 'strong_yes' || f.recommendation === 'strong_no';
  const notes = [f.strengths, f.concerns, f.comments].filter(Boolean).join(' ');

  return (
    <>
      <Card>
        <SectionTitle right={<Btn size="sm" variant="secondary" onClick={onClose}>Close</Btn>}>
          {a.full_name} — {a.position} ({a.ref})
        </SectionTitle>

        <Banner tone="danger" title="Confidential">
          {paper.confidential || 'The answers below are for the panel only.'}
        </Banner>

        {(paper.questions || []).map((q, i) => (
          <div key={q.id} style={{
            border: `1px solid ${color.border}`, borderRadius: radius.md,
            padding: space(2), marginBottom: space(1.5),
          }}>
            <div style={{ fontSize: 12, color: color.textSecondary, fontWeight: 600 }}>
              Question {i + 1} &middot; {q.competency} &middot; out of {q.max_marks}
            </div>
            <div style={{ fontSize: 15, margin: '6px 0 10px', fontWeight: 600 }}>
              {q.prompt}
            </div>

            {q.model_answer && (
              <div style={{
                background: color.infoBg, borderRadius: radius.sm,
                padding: space(1.5), marginBottom: space(1),
              }}>
                <Label>What a good answer contains</Label>
                <div style={{ fontSize: 13, whiteSpace: 'pre-wrap' }}>{q.model_answer}</div>
              </div>
            )}
            {q.marking_guide && (
              <div style={{
                background: color.successBg, borderRadius: radius.sm,
                padding: space(1.5), marginBottom: space(1),
              }}>
                <Label>Marking guide</Label>
                <div style={{ fontSize: 13, whiteSpace: 'pre-wrap' }}>{q.marking_guide}</div>
              </div>
            )}

            <Row>
              <Fld label={`Marks (0 – ${q.max_marks})`}>
                <input style={input} type="number" min="0" max={q.max_marks}
                  step="0.5" value={marks[q.id] ?? ''}
                  onChange={(e) => setMarks((m) => ({ ...m, [q.id]: e.target.value }))} />
              </Fld>
              <Fld label="Your note on this answer">
                <input style={input} value={remarks[q.id] || ''}
                  onChange={(e) => setRemarks((m) => ({ ...m, [q.id]: e.target.value }))} />
              </Fld>
              <div style={{ alignSelf: 'end', paddingBottom: 13 }}>
                <Btn size="sm" variant="secondary"
                  disabled={busy || marks[q.id] === undefined || marks[q.id] === ''}
                  onClick={async () => {
                    const out = await act(() => post(`/assessments/${assessmentId}/score`, {
                      question_id: q.id,
                      marks: Number(marks[q.id]),
                      remark: remarks[q.id] || null,
                    }));
                    if (out) setSaved((s) => ({ ...s, [q.id]: true }));
                  }}>
                  {saved[q.id] ? 'Saved' : 'Save mark'}
                </Btn>
              </div>
            </Row>
          </div>
        ))}

        <SectionTitle>Your recommendation</SectionTitle>
        <Row>
          <Fld label="Recommendation" required>
            <select style={input} value={f.recommendation} onChange={set('recommendation')}>
              <option value="">Select...</option>
              {[['strong_yes', 'Strong yes'], ['yes', 'Yes'], ['maybe', 'Maybe'],
                ['no', 'No'], ['strong_no', 'Strong no']].map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
            </select>
          </Fld>
        </Row>
        <Fld label="Strengths">
          <textarea style={{ ...input, minHeight: 60, resize: 'vertical' }}
            value={f.strengths || ''} onChange={set('strengths')} />
        </Fld>
        <Fld label="Concerns">
          <textarea style={{ ...input, minHeight: 60, resize: 'vertical' }}
            value={f.concerns || ''} onChange={set('concerns')} />
        </Fld>
        <Fld label="Anything else">
          <textarea style={{ ...input, minHeight: 60, resize: 'vertical' }}
            value={f.comments || ''} onChange={set('comments')} />
        </Fld>

        {strong && notes.trim().length < 10 && (
          <Banner tone="warning" title="A strong recommendation needs a written reason">
            Somebody will be asked to justify this decision, and it should not
            rest on one word.
          </Banner>
        )}

        <Btn disabled={busy || !f.recommendation} onClick={async () => {
          const out = await act(
            () => post(`/assessments/${assessmentId}/submit`, f),
            'Your assessment is submitted.');
          if (out) {
            const p = await act(() => api(`/applications/${a.id}/panel`));
            if (p) setPanel(p.panel || []);
          }
        }}>
          Submit my assessment
        </Btn>
      </Card>

      {panel.length > 0 && (
        <div style={{ marginTop: space(2) }}>
          <Card>
            <SectionTitle>The panel</SectionTitle>
            <DataTable
              cols={[{ key: 'who', label: 'Panellist' }, { key: 'rec', label: 'Recommendation' },
                { key: 'pct', label: 'Score', align: 'right' }]}
              rows={panel}
              render={(r, c) => {
                if (c.key === 'who') return r.interviewer_name || '—';
                if (c.key === 'rec') {
                  return r.recommendation
                    ? <Chip tone={/yes/.test(r.recommendation) ? 'success'
                      : (/no/.test(r.recommendation) ? 'danger' : 'neutral')}>
                      {r.recommendation.replace(/_/g, ' ')}
                    </Chip>
                    : <span style={{ color: color.textMuted }}>not submitted</span>;
                }
                return r.percent === null || r.percent === undefined ? '—' : `${r.percent}%`;
              }} />
          </Card>
        </div>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ *
 * 5. Score and decide
 * ------------------------------------------------------------------ */

function Decide({ act, busy, openings }) {
  const [openingId, setOpeningId] = useState('');
  const [ranking, setRanking] = useState(null);
  const [deciding, setDeciding] = useState(null);
  const [letter, setLetter] = useState(null);
  const [acceptance, setAcceptance] = useState(null);

  const load = useCallback(async () => {
    if (!openingId) { setRanking(null); return; }
    try { setRanking(await api(`/openings/${openingId}/rank`)); }
    catch (e) { /* shown on action */ }
  }, [openingId]);

  useEffect(() => { load(); }, [load]);

  return (
    <>
      <Card>
        <SectionTitle right={(
          <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            <select style={{ ...input, width: 'auto' }} value={openingId}
              onChange={(e) => setOpeningId(e.target.value)}>
              <option value="">Choose a position...</option>
              {(openings || []).map((o) => (
                <option key={o.id} value={o.id}>{o.ref} — {o.title}</option>
              ))}
            </select>
            <Btn size="sm" variant="ghost" icon="refresh" onClick={load}>Refresh</Btn>
          </div>
        )}>
          Ranking
        </SectionTitle>

        {!openingId ? (
          <div style={{ fontSize: 13.5, color: color.textSecondary }}>
            Choose a position to rank the people who applied for it.
          </div>
        ) : !ranking ? <Skeleton h={140} /> : (
          <>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: space(2) }}>
              <Chip tone="info">pass mark {ranking.pass_mark}%</Chip>
              {Object.entries(ranking.weights || {}).map(([k, v]) => (
                <Chip key={k}>{k} {v}%</Chip>
              ))}
              <Chip tone="neutral">{ranking.opening.positions} position
                {ranking.opening.positions === 1 ? '' : 's'}</Chip>
            </div>

            {!ranking.comparable && ranking.note && (
              <Banner tone="warning" title="Not a like-for-like ranking">
                {ranking.note}
              </Banner>
            )}

            <DataTable
              cols={[{ key: 'n', label: '#', align: 'right' },
                { key: 'name', label: 'Candidate' },
                { key: 'screen', label: 'Screen', align: 'right' },
                { key: 'written', label: 'Written', align: 'right' },
                { key: 'oral', label: 'Oral', align: 'right' },
                { key: 'composite', label: 'Overall', align: 'right' },
                { key: 'basis', label: 'Counted' },
                { key: 'do', label: '', align: 'right' }]}
              // kit's DataTable render receives (row, col) and no index, so
              // the position is attached to the row rather than counted in
              // the renderer -- where it would silently be NaN.
              rows={(ranking.candidates || []).map((x, i) => ({ ...x, place: i + 1 }))}
              empty="Nobody has been scored for this position yet."
              render={(r, c) => {
                if (c.key === 'n') return r.place;
                if (c.key === 'name') {
                  return (
                    <>
                      <strong>{r.full_name}</strong>
                      <div style={{ fontSize: 11, color: color.textMuted }}>{r.ref}</div>
                    </>
                  );
                }
                if (['screen', 'written', 'oral'].includes(c.key)) {
                  const v = (r.scores || {})[c.key];
                  return v === null || v === undefined
                    ? <span style={{ color: color.textMuted }}>—</span> : `${v}%`;
                }
                if (c.key === 'composite') {
                  return r.composite === null || r.composite === undefined
                    ? <span style={{ color: color.textMuted }}>—</span>
                    : (
                      <strong style={{ color: r.above_pass ? color.success : color.text }}>
                        {r.composite}%
                      </strong>
                    );
                }
                if (c.key === 'basis') {
                  return (
                    <span style={{ fontSize: 11.5, color: color.textSecondary }}>
                      {(r.basis || []).join(', ') || '—'}
                    </span>
                  );
                }
                return (
                  <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                    <Btn size="sm" onClick={() => setDeciding(r)}>Decide</Btn>
                    <Btn size="sm" variant="ghost" disabled={busy} onClick={async () => {
                      const out = await act(
                        () => post(`/applications/${r.application_id}/letter`),
                        'Letter drafted. Read it before publishing.');
                      if (out) setLetter({ ...out, application_id: r.application_id, name: r.full_name });
                    }}>Letter</Btn>
                    {/*
                      Always offered, never conditional on a response being
                      recorded: "did this person ever open the letter?" is
                      the question somebody asks when nothing came back,
                      and a button that appears only after an answer could
                      not answer it.
                    */}
                    <Btn size="sm" variant="ghost"
                      onClick={() => setAcceptance({
                        application_id: r.application_id,
                        name: r.full_name,
                      })}>
                      Acceptance
                    </Btn>
                  </div>
                );
              }} />

            <div style={{ marginTop: space(2) }}>
              <Btn size="sm" variant="secondary" disabled={busy} onClick={() => act(
                () => post(`/openings/${openingId}/rank`),
                'Ranking saved against each application.')}>
                Save this ranking
              </Btn>
            </div>
          </>
        )}
      </Card>

      {deciding && (
        <DecisionDialog candidate={deciding} busy={busy}
          onClose={() => setDeciding(null)}
          onSave={async (data) => {
            const out = await act(
              () => post(`/applications/${deciding.application_id}/decision`, data),
              'Decision recorded. It has not been sent to the candidate yet.');
            if (out) { setDeciding(null); load(); }
          }} />
      )}

      {letter && (
        <LetterDialog letter={letter} busy={busy} act={act}
          onClose={() => setLetter(null)}
          onPublished={() => { setLetter(null); load(); }} />
      )}

      {acceptance && (
        <AcceptanceRecord
          applicationId={acceptance.application_id}
          name={acceptance.name}
          api={api}
          onClose={() => setAcceptance(null)} />
      )}
    </>
  );
}

function DecisionDialog({ candidate, busy, onClose, onSave }) {
  const [f, setF] = useState({ decision: '', probation_months: 3 });
  const set = (k) => (e) => setF((s) => ({ ...s, [k]: e.target.value }));
  const needsNote = f.decision === 'reject' || f.decision === 'waitlist';
  const isOffer = f.decision === 'offer';

  return (
    <Modal title={`Decision — ${candidate.full_name}`} onClose={onClose}>
      <Banner tone="info" title="Recording is not telling">
        This writes the decision down. Nothing reaches the candidate until
        the letter is generated, read, and published.
      </Banner>

      <Fld label="Decision" required>
        <select style={input} value={f.decision} onChange={set('decision')}>
          <option value="">Select...</option>
          {[['offer', 'Offer the job'], ['reject', 'Do not proceed'],
            ['waitlist', 'Waitlist'], ['hold', 'Hold — decide later']].map(([v, l]) => (
              <option key={v} value={v}>{l}</option>
            ))}
        </select>
      </Fld>

      <Fld label={needsNote ? 'Reason (required)' : 'Note'}
        required={needsNote}
        hint={needsNote ? 'A rejection with no recorded reason cannot be explained to the candidate, and somebody will be asked to explain it.' : undefined}>
        <textarea style={{ ...input, minHeight: 70, resize: 'vertical' }}
          value={f.decision_note || ''} onChange={set('decision_note')} />
      </Fld>

      {isOffer && (
        <>
          <Row>
            <Fld label="Position offered">
              <input style={input} value={f.offer_position || ''} onChange={set('offer_position')} />
            </Fld>
            <Fld label="Monthly salary (naira)" required
              hint="A letter that does not state the pay is not an offer.">
              <input style={input} type="number" value={f.offer_salary || ''}
                onChange={set('offer_salary')} />
            </Fld>
          </Row>
          <Row>
            <Fld label="Resumption date" required>
              <input style={input} type="date" value={f.resumption_date || ''}
                onChange={set('resumption_date')} />
            </Fld>
            <Fld label="Probation (months)">
              <input style={input} type="number" value={f.probation_months}
                onChange={set('probation_months')} />
            </Fld>
            <Fld label="Offer expires on">
              <input style={input} type="date" value={f.offer_expires_on || ''}
                onChange={set('offer_expires_on')} />
            </Fld>
          </Row>
        </>
      )}

      <div style={{ display: 'flex', gap: 8 }}>
        <Btn disabled={busy || !f.decision} onClick={() => onSave({
          ...f,
          offer_salary: f.offer_salary ? Number(f.offer_salary) : undefined,
          probation_months: f.probation_months ? Number(f.probation_months) : undefined,
        })}>
          Record the decision
        </Btn>
        <Btn variant="secondary" onClick={onClose}>Cancel</Btn>
      </div>
    </Modal>
  );
}

function LetterDialog({ letter, busy, act, onClose, onPublished }) {
  const [confirming, setConfirming] = useState(false);
  return (
    <Modal title={`${letter.letter_ref || 'Letter'} — ${letter.name}`} onClose={onClose} wide>
      {letter.note && <Banner tone="info">{letter.note}</Banner>}
      <div style={{
        whiteSpace: 'pre-wrap', fontSize: 13.5, lineHeight: 1.6,
        border: `1px solid ${color.border}`, borderRadius: radius.md,
        padding: space(2), maxHeight: 420, overflow: 'auto',
        background: color.card,
      }}>
        {letter.letter || letter.body}
      </div>

      {confirming ? (
        <Banner tone="danger" title="Publishing cannot be undone">
          <div style={{ marginBottom: space(1) }}>
            The candidate sees this on their own link as soon as you publish,
            and the letter can no longer be regenerated or changed.
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <Btn variant="danger" disabled={busy} onClick={async () => {
              const out = await act(
                () => post(`/applications/${letter.application_id}/publish`),
                'Published. The candidate can read it now.');
              if (out) onPublished();
            }}>Yes, publish it</Btn>
            <Btn variant="secondary" onClick={() => setConfirming(false)}>Go back</Btn>
          </div>
        </Banner>
      ) : (
        <div style={{ display: 'flex', gap: 8, marginTop: space(2) }}>
          <Btn onClick={() => setConfirming(true)}>Publish to the candidate</Btn>
          <Btn variant="secondary" onClick={onClose}>Close without publishing</Btn>
        </div>
      )}
    </Modal>
  );
}

/* ------------------------------------------------------------------ *
 * 6. Training memos
 * ------------------------------------------------------------------ */

function Memos({ act, busy, openings }) {
  const [rows, setRows] = useState(null);
  const [openingId, setOpeningId] = useState('');
  const [viewing, setViewing] = useState(null);
  const [generating, setGenerating] = useState(null);
  const [candidates, setCandidates] = useState([]);

  const load = useCallback(async () => {
    const q = openingId ? `?opening_id=${openingId}` : '';
    try { setRows(await api(`/memos${q}`)); } catch (e) { /* shown on action */ }
  }, [openingId]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    api('/applications?status=accepted').then(setCandidates).catch(() => {});
  }, [rows]);

  return (
    <>
      <Card>
        <SectionTitle right={(
          <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            <select style={{ ...input, width: 'auto' }} value={openingId}
              onChange={(e) => setOpeningId(e.target.value)}>
              <option value="">All positions</option>
              {(openings || []).map((o) => (
                <option key={o.id} value={o.id}>{o.ref} — {o.title}</option>
              ))}
            </select>
            <Btn size="sm" variant="ghost" icon="refresh" onClick={load}>Refresh</Btn>
          </div>
        )}>
          Training needed before resumption
        </SectionTitle>

        <Banner tone="info" title="Built from how they actually scored">
          A memo lists the induction every new employee gets, the training
          their role requires, and anything they were weak on at interview.
          Generate it, read it, add what you know that the scores do not,
          then issue it.
        </Banner>

        {candidates.length > 0 && (
          <div style={{ marginBottom: space(2) }}>
            <Label>Generate for somebody who has accepted</Label>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {candidates.map((c) => (
                <Btn key={c.id} size="sm" variant="secondary" disabled={busy}
                  onClick={async () => {
                    const out = await act(
                      () => post(`/applications/${c.id}/memo`, {}),
                      'Memo drafted.');
                    if (out) { setGenerating(null); load(); setViewing(out); }
                  }}>
                  {c.full_name}
                </Btn>
              ))}
            </div>
          </div>
        )}

        {!rows ? <Skeleton h={120} /> : (
          <DataTable
            cols={[{ key: 'ref', label: 'Ref' }, { key: 'who', label: 'For' },
              { key: 'start', label: 'Starts' }, { key: 'status', label: 'Status' },
              { key: 'do', label: '', align: 'right' }]}
            rows={rows}
            empty="No memos yet."
            render={(r, c) => {
              if (c.key === 'ref') return <code style={{ fontSize: 12 }}>{r.ref}</code>;
              if (c.key === 'who') return <strong>{r.full_name || r.person_name}</strong>;
              if (c.key === 'start') return r.start_on || '—';
              if (c.key === 'status') return <Chip tone={STATUS_TONE[r.status]}>{r.status}</Chip>;
              return (
                <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                  <Btn size="sm" variant="ghost" onClick={async () => {
                    const d = await act(() => api(`/memos/${r.id}`));
                    if (d) setViewing(d);
                  }}>Read</Btn>
                  {r.status !== 'issued' && (
                    <Btn size="sm" disabled={busy} onClick={async () => {
                      const out = await act(() => post(`/memos/${r.id}/issue`), 'Issued.');
                      if (out) load();
                    }}>Issue</Btn>
                  )}
                </div>
              );
            }} />
        )}
      </Card>

      {viewing && (
        <Modal title={viewing.ref || 'Training memo'} onClose={() => setViewing(null)} wide>
          <div style={{
            whiteSpace: 'pre-wrap', fontSize: 13.5, lineHeight: 1.6,
            border: `1px solid ${color.border}`, borderRadius: radius.md,
            padding: space(2), maxHeight: 460, overflow: 'auto',
          }}>
            {viewing.body || viewing.memo_body || JSON.stringify(viewing.items, null, 2)}
          </div>
        </Modal>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ *
 * 7. The staff handbook
 * ------------------------------------------------------------------ */

function Handbook({ act, busy }) {
  const [status, setStatus] = useState(null);
  const [sections, setSections] = useState(null);
  const [reading, setReading] = useState(null);

  const load = useCallback(async () => {
    try {
      setStatus(await api('/handbook/status'));
      setSections(await api('/handbook/sections'));
    } catch (e) { /* shown on action */ }
  }, []);

  useEffect(() => { load(); }, [load]);

  const seeded = sections && sections.length > 0;

  return (
    <>
      <Card>
        <SectionTitle right={<Btn size="sm" variant="ghost" icon="refresh" onClick={load}>Refresh</Btn>}>
          Company policy, employment to discipline
        </SectionTitle>

        {!status ? <Skeleton h={140} /> : (
          <>
            {!seeded && (
              <Banner tone="info" title="Nothing loaded yet">
                Loading brings in 18 sections covering employment, conduct,
                pay, leave, safety, product quality, data protection,
                grievance and discipline, written against the Labour Act, the
                Pension Reform Act 2014, the Employees&rsquo; Compensation Act
                2010 and the Nigeria Data Protection Act 2023. They arrive as
                DRAFTS. Nothing reaches an employee because a button was
                pressed.
              </Banner>
            )}

            {(status.blockers || []).length > 0 && (
              <Banner tone="warning" title="Before this can be issued to anybody">
                <ul style={{ margin: '4px 0 0 18px', padding: 0 }}>
                  {status.blockers.map((b) => <li key={b}>{b}</li>)}
                </ul>
              </Banner>
            )}

            {status.ready_to_issue && (
              <Banner tone="success" title="Ready to issue">
                {(status.active_required || []).length} active sections and a
                published assessment. Onboarding packs can be issued.
              </Banner>
            )}

            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: space(2) }}>
              {Object.entries(status.sections || {}).map(([k, v]) => (
                <Chip key={k} tone={STATUS_TONE[k] || 'neutral'}>{k}: {v}</Chip>
              ))}
              {status.exam && (
                <Chip tone="success">
                  assessment: {status.exam.questions} questions, pass {status.exam.pass_mark}%
                </Chip>
              )}
            </div>

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: space(2) }}>
              {!seeded && (
                <Btn disabled={busy} onClick={async () => {
                  const out = await act(() => post('/handbook/seed'),
                    'Loaded as drafts. Read them, complete HB-18, then activate.');
                  if (out) load();
                }}>Load the handbook</Btn>
              )}
              {seeded && (
                <Btn disabled={busy} onClick={async () => {
                  const out = await act(() => post('/handbook/activate'),
                    'Activated, recorded against your name.');
                  if (out) load();
                }}>Activate the drafts</Btn>
              )}
              <Btn variant="secondary" disabled={busy} onClick={async () => {
                const out = await act(() => post('/handbook/exam'),
                  'Assessment drafted. Publish it from Tests & questions.');
                if (out) load();
              }}>Generate the assessment</Btn>
            </div>

            <Banner tone="warning" title="Two things management must do">
              HB-18 lists every figure the company still has to decide &mdash;
              notice periods, allowances, leave days. And no lawyer has read
              this text. Activating it adopts these words as the company&rsquo;s
              own.
            </Banner>
          </>
        )}

        {!sections ? null : (
          <DataTable
            cols={[{ key: 'code', label: 'Code' }, { key: 'title', label: 'Section' },
              { key: 'cat', label: 'Category' }, { key: 'v', label: 'Version' },
              { key: 'req', label: 'Required reading' },
              { key: 'status', label: 'Status' }, { key: 'do', label: '', align: 'right' }]}
            rows={sections}
            empty="Nothing loaded."
            render={(r, c) => {
              if (c.key === 'code') return <code style={{ fontSize: 12 }}>{r.code}</code>;
              if (c.key === 'title') return <strong>{r.title}</strong>;
              if (c.key === 'cat') return r.category || '—';
              if (c.key === 'v') return r.version;
              if (c.key === 'req') return r.required_reading ? 'Yes' : 'No';
              if (c.key === 'status') return <Chip tone={STATUS_TONE[r.status]}>{r.status}</Chip>;
              return (
                <Btn size="sm" variant="ghost" onClick={async () => {
                  const d = await act(() => api(`/handbook/sections/${r.id}`));
                  if (d) setReading(d);
                }}>Read</Btn>
              );
            }} />
        )}
      </Card>

      {reading && (
        <Modal title={`${reading.code} — ${reading.title}`} onClose={() => setReading(null)} wide>
          <div style={{ display: 'flex', gap: 6, marginBottom: space(2) }}>
            <Chip tone={STATUS_TONE[reading.status]}>{reading.status}</Chip>
            <Chip>v{reading.version}</Chip>
            {reading.required_reading && <Chip tone="info">required reading</Chip>}
          </div>
          <div style={{
            whiteSpace: 'pre-wrap', fontSize: 13.5, lineHeight: 1.65,
            maxHeight: 520, overflow: 'auto',
          }}>
            {reading.body}
          </div>
        </Modal>
      )}
    </>
  );
}

/* ------------------------------------------------------------------ *
 * 8. Onboarding packs
 * ------------------------------------------------------------------ */

function Packs({ act, busy, setOnceLink }) {
  const [rows, setRows] = useState(null);
  const [accepted, setAccepted] = useState([]);
  const [acks, setAcks] = useState(null);
  const [voiding, setVoiding] = useState(null);

  const load = useCallback(async () => {
    try {
      setRows(await api('/packs'));
      setAcks(await api('/acknowledgements'));
      setAccepted(await api('/applications?status=accepted'));
    } catch (e) { /* shown on action */ }
  }, []);

  useEffect(() => { load(); }, [load]);

  return (
    <>
      <Card>
        <SectionTitle right={<Btn size="sm" variant="ghost" icon="refresh" onClick={load}>Refresh</Btn>}>
          Onboarding packs
        </SectionTitle>

        <Banner tone="info" title="What a pack is">
          One link that gives a new employee the handbook to read, the
          assessment to pass, and the declaration to sign &mdash; in that
          order, enforced by the server. The link is shown once.
        </Banner>

        {accepted.length > 0 && (
          <div style={{ marginBottom: space(2) }}>
            <Label>Issue to somebody who has accepted an offer</Label>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {accepted.map((c) => (
                <Btn key={c.id} size="sm" disabled={busy} onClick={async () => {
                  const out = await act(() => post('/packs', { application_id: c.id }),
                    'Pack issued. The link is on screen now.');
                  if (out) {
                    setOnceLink({
                      title: `Onboarding link — ${c.full_name}`,
                      link: out.link,
                      share_message: out.message,
                    });
                    load();
                  }
                }}>
                  {c.full_name}
                </Btn>
              ))}
            </div>
          </div>
        )}

        {!rows ? <Skeleton h={120} /> : (
          <DataTable
            cols={[{ key: 'ref', label: 'Ref' }, { key: 'who', label: 'Person' },
              { key: 'due', label: 'Due' }, { key: 'exam', label: 'Assessment', align: 'right' },
              { key: 'status', label: 'Status' }, { key: 'do', label: '', align: 'right' }]}
            rows={rows}
            empty="No packs issued."
            render={(r, c) => {
              if (c.key === 'ref') return <code style={{ fontSize: 12 }}>{r.ref}</code>;
              if (c.key === 'who') return <strong>{r.person_name}</strong>;
              if (c.key === 'due') return r.due_on || '—';
              if (c.key === 'exam') {
                if (r.exam_percent === null || r.exam_percent === undefined) {
                  return <span style={{ color: color.textMuted }}>—</span>;
                }
                return (
                  <span style={{ color: r.exam_passed ? color.success : color.warning, fontWeight: 600 }}>
                    {r.exam_percent}%
                  </span>
                );
              }
              if (c.key === 'status') return <Chip tone={STATUS_TONE[r.status]}>{r.status}</Chip>;
              return (
                <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                  {r.status !== 'signed' && r.status !== 'void' && (
                    <>
                      <Btn size="sm" variant="secondary" disabled={busy} onClick={async () => {
                        const out = await act(() => post(`/packs/${r.id}/reissue-link`),
                          'New link issued. The old one no longer works.');
                        if (out) {
                          setOnceLink({
                            title: `New onboarding link — ${r.person_name}`,
                            link: out.link, share_message: out.message,
                          });
                        }
                      }}>Reissue</Btn>
                      <Btn size="sm" variant="danger" onClick={() => setVoiding(r)}>Void</Btn>
                    </>
                  )}
                </div>
              );
            }} />
        )}
      </Card>

      <div style={{ marginTop: space(2) }}>
        <Card>
          <SectionTitle>Signatures on file</SectionTitle>
          <div style={{ fontSize: 12.5, color: color.textSecondary, marginBottom: space(1) }}>
            Each row records the exact section versions that person was shown,
            a digest of the text, their typed name and the declaration they
            agreed to. The rows cannot be edited or deleted &mdash; the
            database refuses, not this page.
          </div>
          {!acks ? <Skeleton h={100} /> : (
            <DataTable
              cols={[{ key: 'who', label: 'Signed by' }, { key: 'when', label: 'When' },
                { key: 'pct', label: 'Assessment', align: 'right' },
                { key: 'n', label: 'Sections', align: 'right' },
                { key: 'do', label: '', align: 'right' }]}
              rows={acks}
              empty="Nobody has signed yet."
              render={(r, c) => {
                if (c.key === 'who') return <strong>{r.signer_name}</strong>;
                if (c.key === 'when') return new Date(r.signed_at).toLocaleString();
                if (c.key === 'pct') return r.exam_percent ? `${r.exam_percent}%` : '—';
                if (c.key === 'n') return (r.policy_versions || []).length;
                return (
                  <Btn size="sm" variant="ghost" disabled={busy} onClick={async () => {
                    const out = await act(() => api(`/acknowledgements/${r.id}/verify`));
                    if (out) {
                      // eslint-disable-next-line no-alert
                      window.alert(out.matches
                        ? 'Verified: the text on file is byte-for-byte what '
                          + 'this person signed.'
                        : 'DOES NOT MATCH. The sections on file differ from '
                          + 'what was signed. Do not rely on this signature '
                          + 'until it is explained.');
                    }
                  }}>Verify</Btn>
                );
              }} />
          )}
        </Card>
      </div>

      {voiding && (
        <ReasonDialog title={`Void ${voiding.ref}`}
          prompt="Why is this pack being voided? The link stops working immediately."
          busy={busy} onClose={() => setVoiding(null)}
          onConfirm={async (reason) => {
            const out = await act(() => post(`/packs/${voiding.id}/void`, { reason }),
              'Voided.');
            if (out) { setVoiding(null); load(); }
          }} />
      )}
    </>
  );
}

/* ------------------------------------------------------------------ *
 * Small shared pieces
 * ------------------------------------------------------------------ */

function Modal({ title, children, onClose, wide }) {
  return (
    <div style={{
      position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.45)',
      display: 'flex', alignItems: 'flex-start', justifyContent: 'center',
      zIndex: 1200, padding: '40px 16px', overflow: 'auto',
    }} onClick={onClose}>
      <div onClick={(e) => e.stopPropagation()} style={{
        background: color.card, borderRadius: radius.lg, width: '100%',
        maxWidth: wide ? 860 : 560, boxShadow: '0 24px 60px rgba(15,23,42,0.28)',
      }}>
        <div style={{
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          padding: `${space(2)} ${space(3)}`, borderBottom: `1px solid ${color.border}`,
        }}>
          <strong style={{ fontSize: 15, color: color.text }}>{title}</strong>
          <Btn size="sm" variant="ghost" onClick={onClose}>Close</Btn>
        </div>
        <div style={{ padding: space(3) }}>{children}</div>
      </div>
    </div>
  );
}

function ReasonDialog({ title, prompt, busy, onClose, onConfirm, statuses }) {
  const [reason, setReason] = useState('');
  const [status, setStatus] = useState(statuses ? statuses[0][0] : undefined);
  return (
    <Modal title={title} onClose={onClose}>
      <div style={{ fontSize: 13.5, marginBottom: space(2) }}>{prompt}</div>
      {statuses && (
        <Fld label="Record it as">
          <select style={input} value={status} onChange={(e) => setStatus(e.target.value)}>
            {statuses.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </Fld>
      )}
      <Fld label="Reason" required>
        <textarea style={{ ...input, minHeight: 70, resize: 'vertical' }}
          value={reason} onChange={(e) => setReason(e.target.value)} />
      </Fld>
      <div style={{ display: 'flex', gap: 8 }}>
        <Btn variant="danger" disabled={busy || !reason.trim()}
          onClick={() => onConfirm(reason, status)}>Confirm</Btn>
        <Btn variant="secondary" onClick={onClose}>Cancel</Btn>
      </div>
    </Modal>
  );
}

function Row({ children }) {
  return (
    <div style={{ display: 'flex', gap: space(1.5), flexWrap: 'wrap' }}>
      {React.Children.map(children, (c) => (
        c ? <div style={{ flex: '1 1 190px', minWidth: 0 }}>{c}</div> : null
      ))}
    </div>
  );
}

function Fld({ label, required, hint, children }) {
  return (
    <label style={{ display: 'block', marginBottom: space(1.5) }}>
      <span style={{
        display: 'block', fontSize: 12, fontWeight: 600, color: color.textSecondary,
        marginBottom: 4, textTransform: 'capitalize',
      }}>
        {label}{required && <span style={{ color: color.danger }}> *</span>}
      </span>
      {children}
      {hint && (
        <span style={{ display: 'block', fontSize: 11.5, color: color.textMuted, marginTop: 3 }}>
          {hint}
        </span>
      )}
    </label>
  );
}

function Label({ children }) {
  return (
    <div style={{
      fontSize: 11, fontWeight: 700, letterSpacing: '0.05em',
      textTransform: 'uppercase', color: color.textMuted, marginBottom: 4,
    }}>
      {children}
    </div>
  );
}

const input = {
  width: '100%', boxSizing: 'border-box', padding: '8px 10px',
  border: `1px solid ${color.borderStrong}`, borderRadius: radius.sm,
  fontSize: 13, fontFamily: 'inherit', background: '#fff', color: color.text,
};

const mono = {
  fontFamily: 'ui-monospace, Menlo, monospace', fontSize: 12.5,
  background: color.bg, border: `1px solid ${color.border}`,
  borderRadius: radius.sm, padding: '10px 12px', wordBreak: 'break-all',
  marginBottom: space(1),
};
