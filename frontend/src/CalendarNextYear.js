/**
 * Generating next year -- preview, draft, review, publish.
 *
 * WHY PREVIEW IS A SEPARATE STEP FROM DRAFT
 * =========================================
 * Preview builds a whole year on the server, runs the eight conflict checks
 * over it and shows the verdict without writing anything. Somebody can look
 * at what FY2029 would be, three times, and leave nothing behind. Saving it
 * is a second, deliberate click.
 *
 * WHY THE ERRORS ARE THE SCREEN AND THE EVENTS ARE NOT
 * ===================================================
 * A generated year is around 567 rows and nobody reviews 567 rows. What
 * needs a person is the handful the checks could not settle: the errors that
 * stop it being published, the warnings worth a look, the thirteen titles
 * carrying a date that cannot be moved automatically, and the dates still
 * waiting on the Federal Government. Those are the whole of this screen. The
 * events themselves are read in the year, month and week views once the
 * draft is saved, which is where people already read a calendar.
 *
 * ELECTIONS ARE TYPED IN BECAUSE NOTHING CAN COMPUTE THEM
 * ======================================================
 * INEC sets the dates. A generated year with none says so in its warnings,
 * and if an election falls in that year and nobody enters it the calendar
 * will schedule work on a day movement is restricted.
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { authedFetch } from './utils/api';
import { Banner, Btn, Card, Chip, DataTable, ErrorBox, Icon, SectionTitle } from './ui/kit';
import { color, font, radius, space } from './ui/theme';
import { Field, inputStyle, pretty } from './CalendarBits';

const RULE_LABEL = {
  unavailable_day: 'On a day the company cannot work',
  major_in_blackout: 'Major event in a blackout period',
  major_after_election: 'Major event just after an election',
  two_majors_one_lead: 'One person leading two major events',
  two_majors_one_day: 'Two major events on one day',
  lead_overloaded: 'More events for one lead than usual',
  prep_gap: 'Preparation task at the wrong distance',
  prep_without_parent: 'Preparation task with nothing to prepare for',
  out_of_order: 'A continuation that comes before what it continues',
  not_adjacent: 'A continuation that is not on the next working day',
};

const ruleLabel = (r) => RULE_LABEL[r] || pretty(r);

function Stat({ label, value, tone }) {
  return (
    <div style={{
      border: `1px solid ${color.border}`, borderRadius: radius.md,
      padding: space(1.5), background: color.card, minWidth: 128,
    }}>
      <div style={{ font: font.label, color: color.textMuted }}>{label}</div>
      <div style={{
        fontSize: 24, fontWeight: 700,
        color: tone || color.text, marginTop: space(0.5),
      }}>{value}</div>
    </div>
  );
}

function Findings({ rows, tone, empty }) {
  if (!rows.length) {
    return <div style={{ color: color.textMuted, font: font.body }}>{empty}</div>;
  }
  return (
    <DataTable
      cols={[
        { key: 'on_date', label: 'Date', width: '110px' },
        { key: 'rule', label: 'Check' },
        { key: 'title', label: 'Event' },
        { key: 'detail', label: 'What is wrong' },
      ]}
      rows={rows}
      render={(r, c) => {
        if (c.key === 'rule') return <Chip tone={tone}>{ruleLabel(r.rule)}</Chip>;
        if (c.key === 'on_date') return r.on_date || '--';
        return r[c.key] || '--';
      }}
    />
  );
}

export default function CalendarNextYear({ onDrafted }) {
  const nextYear = new Date().getFullYear() + 1;
  const [year, setYear] = useState(nextYear);
  const [elections, setElections] = useState([]);
  const [preview, setPreview] = useState(null);
  const [stored, setStored] = useState(null);
  const [busy, setBusy] = useState('');
  const [err, setErr] = useState('');
  const [note, setNote] = useState('');
  // Set when the server refuses. There is no client-side role check in this
  // module on purpose: the server decides, and a second answer in the
  // browser is the one that can be wrong.
  const [refused, setRefused] = useState('');

  const body = useMemo(() => ({
    year: Number(year),
    elections: elections
      .filter((e) => e.date && e.name)
      .map((e) => ({ date: e.date, name: e.name })),
    announced: {},
  }), [year, elections]);

  const loadStored = useCallback(async () => {
    setStored(null);
    try {
      const r = await authedFetch(`/api/calendar/generate/review/${Number(year)}`);
      if (r.ok) setStored(await r.json());
    } catch {
      /* a year that was never drafted is not an error */
    }
  }, [year]);

  useEffect(() => { loadStored(); }, [loadStored]);

  const run = async (path, options, label) => {
    setBusy(label); setErr(''); setNote('');
    try {
      const r = await authedFetch(path, options);
      const data = await r.json().catch(() => ({}));
      if (r.status === 403) {
        setRefused(data.detail || 'You cannot generate a calendar year.');
        return null;
      }
      if (!r.ok) {
        setErr(data.detail || `The server refused that (${r.status}).`);
        return null;
      }
      return data;
    } catch (e) {
      setErr('Could not reach the server.');
      return null;
    } finally {
      setBusy('');
    }
  };

  const doPreview = async () => {
    const data = await run('/api/calendar/generate/preview',
      { method: 'POST', body: JSON.stringify(body) }, 'preview');
    if (data) { setPreview(data); setNote(''); }
  };

  const doDraft = async () => {
    const data = await run('/api/calendar/generate/draft',
      { method: 'POST', body: JSON.stringify(body) }, 'draft');
    if (data) {
      setNote(`Saved ${data.saved.events} events and ${data.saved.routines} `
        + `daily routines as a draft for ${data.saved.year}.`);
      await loadStored();
      if (onDrafted) onDrafted();
    }
  };

  const doPublish = async () => {
    const data = await run(`/api/calendar/generate/publish/${Number(year)}`,
      { method: 'POST' }, 'publish');
    if (data) {
      setNote(`${data.year} is published: ${data.events} events.`
        + (data.warnings.length
          ? ` ${data.warnings.length} warning(s) were accepted.` : ''));
      await loadStored();
      if (onDrafted) onDrafted();
    }
  };

  const doDiscard = async () => {
    const data = await run(`/api/calendar/generate/draft/${Number(year)}`,
      { method: 'DELETE' }, 'discard');
    if (data) { setNote(`The ${data.year} draft was thrown away.`); await loadStored(); }
  };

  const doExport = (fmt) => {
    // Not openAuthed: the body carries the elections, so this has to be a
    // POST and the file comes back from fetch rather than from a new tab.
    (async () => {
      setBusy(`export-${fmt}`); setErr('');
      try {
        const r = await authedFetch(
          `/api/calendar/generate/export?fmt=${fmt}`,
          { method: 'POST', body: JSON.stringify(body) });
        if (!r.ok) {
          const data = await r.json().catch(() => ({}));
          setErr(data.detail || `The download failed (${r.status}).`);
          return;
        }
        const blob = await r.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = fmt === 'ics' ? `bonnesante_${year}.ics`
          : fmt === 'csv' ? `bonnesante_${year}_events.csv`
            : `bonnesante_${year}_calendar.json`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
      } catch {
        setErr('Could not reach the server.');
      } finally {
        setBusy('');
      }
    })();
  };

  const s = preview?.summary;
  const errors = preview?.conflicts?.errors || [];
  const warnings = preview?.conflicts?.warnings || [];

  if (refused) {
    return (
      <Card>
        <SectionTitle icon="alert">Generating next year</SectionTitle>
        <Banner tone="info">{refused}</Banner>
      </Card>
    );
  }

  return (
    <div style={{ display: 'grid', gap: space(2) }}>
      <Card>
        <SectionTitle icon="refresh">Generate a year</SectionTitle>
        <div style={{ display: 'flex', gap: space(2), flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <Field label="Year">
            <input type="number" value={year} style={{ ...inputStyle, width: 110 }}
              onChange={(e) => setYear(e.target.value)} />
          </Field>
          <Btn variant="primary" onClick={doPreview} disabled={!!busy}>
            {busy === 'preview' ? 'Working...' : 'Preview'}
          </Btn>
          <Btn variant="secondary" onClick={doDraft} disabled={!!busy}>
            {busy === 'draft' ? 'Saving...' : 'Save as draft'}
          </Btn>
          <Btn variant="ghost" onClick={() => doExport('json')} disabled={!!busy}>
            <Icon name="reports" /> JSON
          </Btn>
          <Btn variant="ghost" onClick={() => doExport('csv')} disabled={!!busy}>
            <Icon name="reports" /> CSV
          </Btn>
          <Btn variant="ghost" onClick={() => doExport('ics')} disabled={!!busy}>
            <Icon name="reports" /> .ics
          </Btn>
        </div>

        <div style={{ marginTop: space(2) }}>
          <div style={{ font: font.label, color: color.textMuted, marginBottom: space(0.5) }}>
            Election days ({year})
          </div>
          <div style={{ font: font.body, color: color.textSecondary, marginBottom: space(1) }}>
            INEC sets these and nothing can compute them. Leave it empty if
            there is no election this year; if there is one and it is not
            entered, the calendar will schedule work on a day movement is
            restricted.
          </div>
          {elections.map((e, i) => (
            <div key={i} style={{ display: 'flex', gap: space(1), marginBottom: space(1) }}>
              <input type="date" value={e.date} style={{ ...inputStyle, width: 170 }}
                onChange={(ev) => setElections(elections.map(
                  (x, j) => (j === i ? { ...x, date: ev.target.value } : x)))} />
              <input type="text" value={e.name} placeholder="What the poll is"
                style={{ ...inputStyle, flex: 1 }}
                onChange={(ev) => setElections(elections.map(
                  (x, j) => (j === i ? { ...x, name: ev.target.value } : x)))} />
              <Btn variant="ghost" size="sm"
                onClick={() => setElections(elections.filter((x, j) => j !== i))}>
                Remove
              </Btn>
            </div>
          ))}
          <Btn variant="ghost" size="sm"
            onClick={() => setElections([...elections, { date: '', name: '' }])}>
            Add an election day
          </Btn>
        </div>

        {err && <div style={{ marginTop: space(2) }}><ErrorBox msg={err} /></div>}
        {note && <div style={{ marginTop: space(2) }}><Banner tone="success">{note}</Banner></div>}
      </Card>

      {s && (
        <Card>
          <SectionTitle icon={s.publishable ? 'check' : 'alert'}>
            {year}: {s.publishable
              ? 'nothing is blocking this year'
              : `${s.errors} problem(s) must be fixed before it can be published`}
          </SectionTitle>
          <div style={{ display: 'flex', gap: space(1.5), flexWrap: 'wrap', marginBottom: space(2) }}>
            <Stat label="Events" value={s.events} />
            <Stat label="Daily routines" value={s.routines} />
            <Stat label="Major events" value={s.majors} />
            <Stat label="Must fix" value={s.errors}
              tone={s.errors ? color.danger : color.success} />
            <Stat label="Worth a look" value={s.warnings}
              tone={s.warnings ? color.warning : color.textMuted} />
            <Stat label="Titles to reword" value={s.titles_to_reword}
              tone={s.titles_to_reword ? color.warning : color.textMuted} />
            <Stat label="Awaiting declaration" value={s.dates_awaiting_declaration}
              tone={s.dates_awaiting_declaration ? color.warning : color.textMuted} />
          </div>

          {(preview.report?.warnings || []).map((w, i) => (
            <div key={i} style={{ marginBottom: space(1) }}>
              <Banner tone="warning">{w}</Banner>
            </div>
          ))}

          <div style={{ marginTop: space(2) }}>
            <div style={{ font: font.label, marginBottom: space(1) }}>
              Must be fixed before publishing
            </div>
            <Findings rows={errors} tone="danger"
              empty="Nothing. Every check that stops a year being published passed." />
          </div>

          <div style={{ marginTop: space(2) }}>
            <div style={{ font: font.label, marginBottom: space(1) }}>
              Worth a look, but will not stop publishing
            </div>
            <Findings rows={warnings} tone="warning" empty="Nothing." />
          </div>

          {!!(preview.report?.titles_rewritten || []).length && (
            <div style={{ marginTop: space(2) }}>
              <div style={{ font: font.label, marginBottom: space(1) }}>
                Titles whose year was corrected automatically
              </div>
              <DataTable
                cols={[{ key: 'on_date', label: 'Date', width: '110px' },
                  { key: 'was', label: 'Was' }, { key: 'now', label: 'Now' }]}
                rows={preview.report.titles_rewritten}
                render={(r, c) => r[c.key]}
              />
            </div>
          )}

          {!!(preview.report?.dates_in_titles || []).length && (
            <div style={{ marginTop: space(2) }}>
              <div style={{ font: font.label, marginBottom: space(1) }}>
                Titles containing a date somebody has to reword
              </div>
              <div style={{ font: font.body, color: color.textSecondary, marginBottom: space(1) }}>
                These name a specific day -- &ldquo;22-24 Mar&rdquo; -- and
                which days those are depends on the year in a way the title
                does not say. The generator leaves the words alone rather than
                guessing.
              </div>
              <DataTable
                cols={[{ key: 'on_date', label: 'Date', width: '110px' },
                  { key: 'title', label: 'Title' }]}
                rows={preview.report.dates_in_titles}
                render={(r, c) => r[c.key]}
              />
            </div>
          )}
        </Card>
      )}

      <Card>
        <SectionTitle icon="box">The saved {year} calendar</SectionTitle>
        {!stored ? (
          <div style={{ color: color.textMuted, font: font.body }}>
            Nothing has been saved for {year} yet. Preview it, then save it as
            a draft.
          </div>
        ) : (
          <>
            <div style={{ display: 'flex', gap: space(1.5), flexWrap: 'wrap', alignItems: 'center', marginBottom: space(2) }}>
              <Chip tone={stored.status === 'published' ? 'success'
                : stored.status === 'draft' ? 'info' : 'neutral'}>
                {pretty(stored.status)}
              </Chip>
              <span style={{ font: font.body, color: color.textSecondary }}>
                {stored.events} events
                {stored.published_at ? ` -- published ${stored.published_at.slice(0, 10)}` : ''}
              </span>
            </div>

            <Findings rows={stored.errors || []} tone="danger"
              empty="Nothing in the saved year is blocking publication." />

            <div style={{ display: 'flex', gap: space(1), marginTop: space(2), flexWrap: 'wrap' }}>
              <Btn variant="secondary" onClick={loadStored} disabled={!!busy}>
                <Icon name="refresh" /> Re-check
              </Btn>
              {stored.status !== 'published' && (
                <>
                  <Btn variant="primary" onClick={doPublish}
                    disabled={!!busy || !stored.publishable}>
                    {busy === 'publish' ? 'Publishing...' : 'Publish'}
                  </Btn>
                  <Btn variant="danger" onClick={doDiscard} disabled={!!busy}>
                    Throw the draft away
                  </Btn>
                </>
              )}
            </div>
            {stored.status !== 'published' && !stored.publishable && (
              <div style={{ marginTop: space(1.5) }}>
                <Banner tone="warning">
                  Publishing is held until the problems above are fixed. The
                  checks run again against the saved rows every time, so an
                  event moved in the year or month view is re-checked where it
                  now is.
                </Banner>
              </div>
            )}
          </>
        )}
      </Card>
    </div>
  );
}
