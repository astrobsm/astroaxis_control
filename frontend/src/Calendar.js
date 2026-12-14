/**
 * Company Calendar -- the year, the month, the week, the list.
 *
 * ONE FETCH, FOUR VIEWS
 * =====================
 * The whole year arrives from GET /api/calendar/year/{year} and is sliced
 * here. Four windowed endpoints would each have to agree about which days
 * are holidays, where the financial year turns and which events are major,
 * and the first one to disagree would be the one nobody noticed.
 *
 * THE NINE DAILY ROUTINES ARE NOT EVENTS
 * ======================================
 * They are templates. Nine things on every working day would be about 2,340
 * rows a year and would bury the 565 that are actually scheduled, so the
 * week view shows them once, in a block that starts collapsed.
 *
 * WHAT IS SHOWN IN RED AT THE TOP
 * ===============================
 * The roles nobody holds. The 2027 seed gives 120 events to "Managing
 * Director" and 119 to "Production Supervisor", and neither is an account in
 * this application. A calendar that reminds nobody looks exactly like one
 * that works, so the gap is the first thing on the screen and the figure is
 * the number of events affected, not the number of roles.
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { authedFetch, openAuthed } from './utils/api';
import { Btn, Card, Chip, DataTable, ErrorBox, Icon, Banner, SectionTitle, SkeletonCards } from './ui/kit';
import { color, font, radius, shadow, space } from './ui/theme';
import {
  CATEGORY_COLOUR, DOW, Field, MONTHS, StatusChip, categoryColour, hhmm, iso,
  linkStyle, mondayOf, parse, pretty, selectStyle, timeRange,
} from './CalendarBits';
import { ActionItemsView, AttentionView, LogOutcome, MoveOrCancel } from './CalendarLog';
import CalendarNextYear from './CalendarNextYear';

const VIEWS = [['year', 'Year'], ['month', 'Month'], ['week', 'Week'],
  ['list', 'List'], ['attention', 'Needs attention'],
  ['actions', 'Action items'], ['roles', 'Roles'],
  ['holidays', 'Holidays & rules'], ['next', 'Next year']];

export default function Calendar() {
  const [year, setYear] = useState(2027);
  const [years, setYears] = useState([]);
  const [bundle, setBundle] = useState(null);
  const [view, setView] = useState('year');
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [openId, setOpenId] = useState(null);
  const [anchor, setAnchor] = useState(null);     // the month or week in view
  const [filters, setFilters] = useState({ category: '', department: '', status: '', q: '' });

  // Named, because the Next year screen has to be able to re-run it: a year
  // that was just drafted is not in this list yet, and until it is the year
  // picker cannot reach it. `settle` is false on a re-run so that saving a
  // draft for 2029 does not yank somebody out of the 2027 they were reading.
  const loadYears = useCallback(async (settle = false) => {
    try {
      const r = await authedFetch('/api/calendar/years');
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Could not read the calendar.');
      const data = await r.json();
      setYears(data.years || []);
      if (settle && (data.years || []).length) {
        const today = parse(data.today);
        const match = data.years.find((y) => y.year === today?.getFullYear());
        setYear((match || data.years[data.years.length - 1]).year);
      }
    } catch (e) { setErr(e.message); }
  }, []);

  useEffect(() => { loadYears(true); }, [loadYears]);

  const load = useCallback(async () => {
    setLoading(true); setErr('');
    try {
      const r = await authedFetch(`/api/calendar/year/${year}`);
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Could not read the calendar.');
      const data = await r.json();
      setBundle(data);
      // Open on today if today is in this year, otherwise on the day the
      // year opens -- never on 1 January, which is inside the closure and
      // would show an empty month to somebody looking for their events.
      const today = parse(data.today);
      const opens = parse(data.year?.year_opens_on);
      setAnchor(today && today.getFullYear() === year ? today : opens || new Date(year, 0, 4));
    } catch (e) { setErr(e.message); setBundle(null); }
    setLoading(false);
  }, [year]);

  useEffect(() => { load(); }, [load]);

  const events = bundle?.events || [];
  const holidayBy = useMemo(() => {
    const map = {};
    (bundle?.holidays || []).forEach((h) => { map[h.on_date] = h; });
    return map;
  }, [bundle]);

  const blackoutOn = useCallback((dateStr) => (bundle?.blackouts || []).filter(
    (b) => dateStr >= b.starts_on && dateStr <= b.ends_on), [bundle]);

  const byDate = useMemo(() => {
    const map = {};
    events.forEach((e) => { (map[e.on_date] = map[e.on_date] || []).push(e); });
    return map;
  }, [events]);

  const filtered = useMemo(() => {
    const q = filters.q.trim().toLowerCase();
    return events.filter((e) => (
      (!filters.category || e.category === filters.category)
      && (!filters.department || e.department === filters.department)
      && (!filters.status || e.status === filters.status)
      && (!q || `${e.title} ${e.event_id} ${e.lead_role || ''} ${e.output_record || ''}`.toLowerCase().includes(q))
    ));
  }, [events, filters]);

  if (loading && !bundle) return <div style={{ padding: space(3) }}><SkeletonCards n={3} /></div>;

  return (
    <div style={{ fontFamily: font.family, padding: space(3), maxWidth: 1480, margin: '0 auto' }}>
      <PrintStyles />

      <div className="cal-noprint">
        <Header
          year={year} years={years} onYear={setYear}
          summary={bundle?.year} today={bundle?.today}
          onPrint={() => window.print()}
          onIcs={() => openAuthed('/api/calendar/calendar.ics', { filename: `bonnesante_${year}.ics` })}
        />
        {err && <ErrorBox msg={err} />}
        {!!bundle?.unassigned_roles?.length && <RoleGap roles={bundle.unassigned_roles} onFix={() => setView('roles')} />}
        {!!bundle?.year?.holiday_note && (
          <div style={{ marginBottom: space(2) }}>
            <Banner tone="warning" title="Some dates are not confirmed">{bundle.year.holiday_note}</Banner>
          </div>
        )}

        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: space(2) }}>
          {VIEWS.map(([key, label]) => (
            <Btn key={key} variant={view === key ? 'primary' : 'secondary'} size="sm"
              onClick={() => setView(key)}>{label}</Btn>
          ))}
        </div>
      </div>

      {!bundle ? null : view === 'year' ? (
        <YearView bundle={bundle} byDate={byDate} holidayBy={holidayBy}
          blackoutOn={blackoutOn}
          onDay={(d) => { setAnchor(parse(d)); setView('month'); }} />
      ) : view === 'month' ? (
        <MonthView bundle={bundle} byDate={byDate} holidayBy={holidayBy}
          blackoutOn={blackoutOn} anchor={anchor} setAnchor={setAnchor}
          onOpen={setOpenId}
          onDay={(d) => { setAnchor(d); setView('week'); }} />
      ) : view === 'week' ? (
        <WeekView bundle={bundle} byDate={byDate} holidayBy={holidayBy}
          blackoutOn={blackoutOn} anchor={anchor} setAnchor={setAnchor}
          onOpen={setOpenId} />
      ) : view === 'list' ? (
        <ListView rows={filtered} bundle={bundle} filters={filters}
          setFilters={setFilters} year={year} onOpen={setOpenId} />
      ) : view === 'attention' ? (
        <AttentionView onOpen={setOpenId} />
      ) : view === 'actions' ? (
        <ActionItemsView onOpen={setOpenId} />
      ) : view === 'roles' ? (
        <RolesView onChanged={load} />
      ) : view === 'holidays' ? (
        <HolidaysView bundle={bundle} />
      ) : (
        <CalendarNextYear onDrafted={loadYears} />
      )}

      {openId && (
        <EventDrawer id={openId} onClose={() => setOpenId(null)}
          onOpen={setOpenId} onChanged={load} />
      )}
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Header                                                                    */
/* ------------------------------------------------------------------------ */

function Header({ year, years, onYear, summary, today, onPrint, onIcs }) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: space(2), flexWrap: 'wrap', marginBottom: space(2) }}>
      <div>
        <h2 style={{ margin: 0, fontSize: 22, color: color.navy, letterSpacing: '-0.02em' }}>
          Company Calendar {year}
        </h2>
        {summary && (
          <div style={{ fontSize: 12.5, color: color.textSecondary, marginTop: 4, lineHeight: 1.7 }}>
            Financial year {pretty(summary.fy_start)} to {pretty(summary.fy_end)}
            {' · '}opens {pretty(summary.year_opens_on)}
            {summary.closure_start ? ` · closed ${pretty(summary.closure_start)} to ${pretty(summary.closure_end)}` : ''}
            {summary.resumes_on ? `, resumes ${pretty(summary.resumes_on)}` : ''}
            <br />
            {summary.events} events · {summary.templates} daily routines · all times {summary.timezone || 'Africa/Lagos'}
            {today ? ` · today is ${pretty(today)}` : ''}
            {summary.status !== 'published' && <> · <Chip tone="warning">{summary.status}</Chip></>}
          </div>
        )}
      </div>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        {years.length > 1 && (
          <select value={year} onChange={(e) => onYear(Number(e.target.value))}
            style={selectStyle}>
            {years.map((y) => <option key={y.year} value={y.year}>{y.year}</option>)}
          </select>
        )}
        <Btn variant="secondary" size="sm" onClick={onIcs}>Download .ics</Btn>
        <Btn variant="secondary" size="sm" onClick={onPrint} icon="reports">Print</Btn>
      </div>
    </div>
  );
}

function RoleGap({ roles, onFix }) {
  const affected = roles.reduce((n, r) => n + (r.leads_events || 0), 0);
  const worst = roles.slice(0, 4);
  return (
    <div style={{
      border: `1px solid ${color.danger}`, background: color.dangerBg,
      borderRadius: radius.md, padding: space(2), marginBottom: space(2),
    }}>
      <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
        <Icon name="alert" size={18} color={color.danger} />
        <div style={{ flex: 1 }}>
          <div style={{ fontWeight: 700, color: color.danger, fontSize: 14 }}>
            {roles.length} {roles.length === 1 ? 'role has' : 'roles have'} nobody in {roles.length === 1 ? 'it' : 'them'} — {affected} events lead nowhere
          </div>
          <div style={{ fontSize: 12.5, color: color.text, marginTop: 6, lineHeight: 1.7 }}>
            An event whose lead is a role nobody holds reminds nobody. Worst first:{' '}
            {worst.map((r) => `${r.name} (${r.leads_events})`).join(', ')}
            {roles.length > worst.length ? `, and ${roles.length - worst.length} more.` : '.'}
          </div>
        </div>
        <Btn size="sm" variant="danger" onClick={onFix}>Assign people</Btn>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Year view -- twelve mini-months                                           */
/* ------------------------------------------------------------------------ */

function YearView({ bundle, byDate, holidayBy, blackoutOn, onDay }) {
  const year = bundle.year.year;
  const fyStart = bundle.year.fy_start;
  const fyEnd = bundle.year.fy_end;

  return (
    <div>
      <CategoryKey />
      <div className="cal-year-grid">
        {MONTHS.map((name, m) => (
          <MiniMonth key={m} year={year} month={m} name={name} byDate={byDate}
            holidayBy={holidayBy} blackoutOn={blackoutOn} today={bundle.today}
            fyStart={fyStart} fyEnd={fyEnd} onDay={onDay} />
        ))}
      </div>
      <div style={{ fontSize: 11.5, color: color.textMuted, marginTop: space(2), lineHeight: 1.8 }}>
        A shaded day is a public holiday or an election day. A hatched day is inside a
        blackout — the Christmas closure, Holy Week or Ramadan — when events are
        restricted rather than forbidden. The heavy rule marks the financial year
        boundary: FY{year} runs {pretty(fyStart)} to {pretty(fyEnd)}.
      </div>
    </div>
  );
}

function MiniMonth({ year, month, name, byDate, holidayBy, blackoutOn, today, fyStart, fyEnd, onDay }) {
  const first = new Date(year, month, 1);
  const start = mondayOf(first);
  const cells = [];
  for (let i = 0; i < 42; i += 1) {
    const d = new Date(start);
    d.setDate(d.getDate() + i);
    if (i >= 35 && d.getMonth() !== month) break;
    cells.push(d);
  }

  return (
    <div style={{
      border: `1px solid ${color.border}`, borderRadius: radius.md,
      background: color.card, padding: 10, boxShadow: shadow.xs,
    }}>
      <div style={{ fontSize: 12.5, fontWeight: 700, color: color.navy, marginBottom: 6 }}>{name}</div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(7, 1fr)', gap: 2 }}>
        {DOW.map((d) => (
          <div key={d} style={{ fontSize: 9, color: color.textMuted, textAlign: 'center', fontWeight: 600 }}>{d[0]}</div>
        ))}
        {cells.map((d, i) => {
          const key = iso(d);
          const outside = d.getMonth() !== month;
          const dayEvents = byDate[key] || [];
          const holiday = holidayBy[key];
          const blackouts = blackoutOn(key);
          const blocking = blackouts.some((b) => b.blocks_all);
          const isToday = key === today;
          // The financial year turns between 20 and 21 December; the rule is
          // drawn on the first day of the new one.
          const fyBoundary = key === fyStart || key === fyEnd;

          return (
            <button key={i} type="button" onClick={() => !outside && onDay(key)}
              title={cellTitle(key, dayEvents, holiday, blackouts)}
              style={{
                position: 'relative', border: 'none', cursor: outside ? 'default' : 'pointer',
                padding: '2px 0 5px', borderRadius: 4, minHeight: 26,
                background: outside ? 'transparent'
                  : holiday ? (holiday.confirmed ? '#FEE2E2' : '#FEF3C7')
                    : blocking ? 'repeating-linear-gradient(45deg,#F1F5F9,#F1F5F9 3px,#E2E8F0 3px,#E2E8F0 6px)'
                      : blackouts.length ? 'repeating-linear-gradient(45deg,#FFF,#FFF 4px,#F8FAFC 4px,#F8FAFC 8px)'
                        : 'transparent',
                outline: isToday ? `2px solid ${color.medical}` : 'none',
                borderRight: fyBoundary ? `2px solid ${color.navy}` : undefined,
                opacity: outside ? 0.25 : 1,
                fontFamily: font.family,
              }}>
              <div style={{ fontSize: 9.5, color: color.text, fontWeight: isToday ? 800 : 500 }}>{d.getDate()}</div>
              <div style={{ display: 'flex', justifyContent: 'center', gap: 1, flexWrap: 'wrap', lineHeight: 0 }}>
                {dayEvents.slice(0, 4).map((e) => (
                  <span key={e.id} style={{
                    width: e.is_major ? 5 : 3.5, height: e.is_major ? 5 : 3.5,
                    borderRadius: '50%', background: categoryColour(e.category),
                    display: 'inline-block',
                  }} />
                ))}
                {dayEvents.length > 4 && (
                  <span style={{ fontSize: 7, color: color.textMuted, lineHeight: '6px' }}>+{dayEvents.length - 4}</span>
                )}
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}

function cellTitle(key, events, holiday, blackouts) {
  const lines = [pretty(key)];
  if (holiday) lines.push(`${holiday.name}${holiday.confirmed ? '' : ' (not confirmed)'}`);
  blackouts.forEach((b) => lines.push(b.name));
  if (events.length) {
    lines.push('');
    events.slice(0, 8).forEach((e) => lines.push(`${timeRange(e.start_time, e.end_time)}  ${e.title}`));
    if (events.length > 8) lines.push(`and ${events.length - 8} more`);
  }
  return lines.join('\n');
}

function CategoryKey() {
  return (
    <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginBottom: space(2), alignItems: 'center' }}>
      {Object.keys(CATEGORY_COLOUR).map((c) => (
        <span key={c} style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 11.5, color: color.textSecondary }}>
          <span style={{
            width: c === 'Academic' || c === 'Outreach' ? 11 : 9,
            height: c === 'Academic' || c === 'Outreach' ? 11 : 9,
            borderRadius: '50%', background: categoryColour(c),
            border: c === 'Academic' || c === 'Outreach' ? `2px solid ${color.card}` : 'none',
            boxShadow: c === 'Academic' || c === 'Outreach' ? `0 0 0 1.5px ${categoryColour(c)}` : 'none',
          }} />
          {c}
        </span>
      ))}
      <span style={{ fontSize: 11, color: color.textMuted }}>· a larger dot is a major event</span>
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Month view                                                                */
/* ------------------------------------------------------------------------ */

function MonthView({ bundle, byDate, holidayBy, blackoutOn, anchor, setAnchor, onOpen, onDay }) {
  const d = anchor || new Date(bundle.year.year, 0, 4);
  const year = d.getFullYear();
  const month = d.getMonth();
  const start = mondayOf(new Date(year, month, 1));
  const weeks = [];
  for (let w = 0; w < 6; w += 1) {
    const row = [];
    for (let i = 0; i < 7; i += 1) {
      const cell = new Date(start);
      cell.setDate(cell.getDate() + w * 7 + i);
      row.push(cell);
    }
    if (w >= 4 && row.every((c) => c.getMonth() !== month)) break;
    weeks.push(row);
  }

  const step = (n) => setAnchor(new Date(year, month + n, 1));

  return (
    <div>
      <Nav title={`${MONTHS[month]} ${year}`} onPrev={() => step(-1)} onNext={() => step(1)} />
      <CategoryKey />
      <div style={{ border: `1px solid ${color.border}`, borderRadius: radius.md, overflow: 'hidden', background: color.card }}>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(7, 1fr)', background: '#FbFcFe' }}>
          {DOW.map((x) => (
            <div key={x} style={{ padding: '8px 10px', fontSize: 11, fontWeight: 600, color: color.textSecondary, textTransform: 'uppercase', letterSpacing: '0.04em', borderBottom: `1px solid ${color.border}` }}>{x}</div>
          ))}
        </div>
        {weeks.map((row, w) => (
          <div key={w} style={{ display: 'grid', gridTemplateColumns: 'repeat(7, 1fr)' }}>
            {row.map((cell, i) => {
              const key = iso(cell);
              const outside = cell.getMonth() !== month;
              const dayEvents = byDate[key] || [];
              const holiday = holidayBy[key];
              const blackouts = blackoutOn(key);
              const blocking = blackouts.some((b) => b.blocks_all);
              return (
                <div key={i} style={{
                  minHeight: 108, padding: 6, borderRight: i < 6 ? `1px solid ${color.border}` : 'none',
                  borderBottom: `1px solid ${color.border}`,
                  background: outside ? '#FAFBFD'
                    : holiday ? (holiday.confirmed ? '#FEF2F2' : '#FFFBEB')
                      : blocking ? 'repeating-linear-gradient(45deg,#F8FAFC,#F8FAFC 5px,#EFF3F8 5px,#EFF3F8 10px)'
                        : color.card,
                  opacity: outside ? 0.5 : 1,
                }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
                    <span style={{ fontSize: 12, fontWeight: key === bundle.today ? 800 : 600, color: key === bundle.today ? color.medical : color.text }}>
                      {cell.getDate()}
                    </span>
                    {dayEvents.length > 3 && <span style={{ fontSize: 10, color: color.textMuted }}>{dayEvents.length}</span>}
                  </div>
                  {holiday && (
                    <div style={{ fontSize: 9.5, color: holiday.confirmed ? color.danger : color.warning, fontWeight: 600, marginTop: 2, lineHeight: 1.3 }}>
                      {holiday.name}{holiday.confirmed ? '' : ' (?)'}
                    </div>
                  )}
                  {!holiday && blackouts.map((b) => (
                    <div key={b.name} style={{ fontSize: 9, color: color.textMuted, marginTop: 2, lineHeight: 1.3 }}>{b.name.split(':')[0]}</div>
                  ))}
                  <div style={{ marginTop: 3, display: 'flex', flexDirection: 'column', gap: 2 }}>
                    {dayEvents.slice(0, 3).map((e) => <Pip key={e.id} e={e} onOpen={onOpen} />)}
                    {dayEvents.length > 3 && (
                      <button type="button" onClick={() => onDay(cell)}
                        style={{ ...linkStyle, fontSize: 9.5 }}>
                        +{dayEvents.length - 3} more
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}

function Pip({ e, onOpen }) {
  return (
    <button type="button" onClick={() => onOpen(e.id)} title={`${e.event_id} · ${e.title}`}
      style={{
        textAlign: 'left', border: 'none', cursor: 'pointer', width: '100%',
        background: e.status === 'cancelled' ? '#F1F5F9' : `${categoryColour(e.category)}14`,
        borderLeft: `3px solid ${categoryColour(e.category)}`,
        borderRadius: 3, padding: '2px 4px', fontFamily: font.family,
        fontSize: 10, lineHeight: 1.3, color: color.text,
        textDecoration: e.status === 'cancelled' ? 'line-through' : 'none',
        fontWeight: e.is_major ? 700 : 500,
      }}>
      {e.start_time ? `${hhmm(e.start_time)} ` : ''}{e.title.length > 40 ? `${e.title.slice(0, 38)}…` : e.title}
    </button>
  );
}

function Nav({ title, onPrev, onNext }) {
  return (
    <div className="cal-noprint" style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: space(2) }}>
      <Btn size="sm" variant="secondary" onClick={onPrev}>&larr;</Btn>
      <div style={{ fontSize: 15, fontWeight: 700, color: color.navy, minWidth: 220 }}>{title}</div>
      <Btn size="sm" variant="secondary" onClick={onNext}>&rarr;</Btn>
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Week / agenda view                                                        */
/* ------------------------------------------------------------------------ */

function WeekView({ bundle, byDate, holidayBy, blackoutOn, anchor, setAnchor, onOpen }) {
  const [showRoutines, setShowRoutines] = useState(false);
  const start = mondayOf(anchor || new Date(bundle.year.year, 0, 4));
  const days = [];
  for (let i = 0; i < 6; i += 1) {    // Mon-Sat; Sunday has no events at all
    const d = new Date(start);
    d.setDate(d.getDate() + i);
    days.push(d);
  }
  const step = (n) => {
    const next = new Date(start);
    next.setDate(next.getDate() + n * 7);
    setAnchor(next);
  };
  const routines = bundle.routines || [];

  return (
    <div>
      <Nav title={`Week of ${pretty(iso(start))}`} onPrev={() => step(-1)} onNext={() => step(1)} />

      <Card pad={0} style={{ marginBottom: space(2) }}>
        <button type="button" onClick={() => setShowRoutines((v) => !v)}
          style={{
            width: '100%', textAlign: 'left', border: 'none', background: '#FbFcFe',
            padding: `${space(1.5)} ${space(2)}`, cursor: 'pointer', fontFamily: font.family,
            borderRadius: radius.md, display: 'flex', justifyContent: 'space-between', alignItems: 'center',
          }}>
          <span style={{ fontSize: 13, fontWeight: 700, color: color.navy }}>
            Daily routines — {routines.length} every working day
          </span>
          <span style={{ fontSize: 11.5, color: color.textSecondary }}>
            {showRoutines ? 'Hide' : 'Show'}
          </span>
        </button>
        {showRoutines && (
          <div style={{ padding: space(2), paddingTop: 0 }}>
            <div style={{ fontSize: 11.5, color: color.textMuted, margin: `${space(1)} 0 ${space(1.5)}`, lineHeight: 1.7 }}>
              These are rules, not entries. Writing them out as events would be about
              {' '}{routines.length * 260} rows a year and would bury the {bundle.year.events} that
              are actually scheduled. They do not run on a holiday or during the closure.
            </div>
            <DataTable
              cols={[
                { key: 'when', label: 'When' },
                { key: 'title', label: 'Routine', wrap: true },
                { key: 'lead_role', label: 'Lead' },
                { key: 'output_record', label: 'Record', wrap: true },
              ]}
              rows={routines}
              render={(r, c) => {
                if (c.key === 'when') return timeRange(r.start_time, r.end_time);
                if (c.key === 'lead_role') return r.lead_role || '—';
                if (c.key === 'output_record') return r.output_record || '—';
                return r[c.key];
              }}
            />
          </div>
        )}
      </Card>

      <div className="cal-week-grid">
        {days.map((d) => {
          const key = iso(d);
          const dayEvents = byDate[key] || [];
          const holiday = holidayBy[key];
          const blackouts = blackoutOn(key);
          return (
            <Card key={key} pad={2} style={{
              background: holiday ? '#FEF2F2' : color.card,
              border: key === bundle.today ? `2px solid ${color.medical}` : undefined,
            }}>
              <div style={{ fontSize: 12.5, fontWeight: 700, color: color.navy }}>
                {DOW[(d.getDay() + 6) % 7]} {d.getDate()} {MONTHS[d.getMonth()].slice(0, 3)}
              </div>
              {holiday && (
                <div style={{ fontSize: 11, color: color.danger, fontWeight: 600, marginTop: 3 }}>
                  {holiday.name}{holiday.confirmed ? '' : ' — not confirmed'}
                </div>
              )}
              {blackouts.map((b) => (
                <div key={b.name} style={{ fontSize: 10.5, color: color.textMuted, marginTop: 3, lineHeight: 1.4 }}>{b.name}</div>
              ))}
              <div style={{ marginTop: space(1), display: 'flex', flexDirection: 'column', gap: 6 }}>
                {dayEvents.length === 0 ? (
                  <div style={{ fontSize: 11.5, color: color.textMuted }}>Nothing scheduled.</div>
                ) : dayEvents.map((e) => (
                  <button key={e.id} type="button" onClick={() => onOpen(e.id)} style={{
                    textAlign: 'left', border: `1px solid ${color.border}`, cursor: 'pointer',
                    borderLeft: `3px solid ${categoryColour(e.category)}`,
                    borderRadius: radius.sm, padding: '6px 8px', background: color.card,
                    fontFamily: font.family,
                  }}>
                    <div style={{ fontSize: 10.5, color: color.textMuted, fontFamily: font.mono }}>
                      {timeRange(e.start_time, e.end_time)} · {e.event_id}
                    </div>
                    <div style={{ fontSize: 12, fontWeight: e.is_major ? 700 : 600, color: color.text, lineHeight: 1.35, marginTop: 2 }}>
                      {e.title}
                    </div>
                    <div style={{ fontSize: 10.5, color: color.textSecondary, marginTop: 3 }}>
                      {e.lead_role || 'no lead'}{e.lead_user_name ? ` — ${e.lead_user_name}` : ''}
                    </div>
                  </button>
                ))}
              </div>
            </Card>
          );
        })}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* List view                                                                 */
/* ------------------------------------------------------------------------ */

function ListView({ rows, bundle, filters, setFilters, year, onOpen }) {
  const set = (k) => (e) => setFilters((f) => ({ ...f, [k]: e.target.value }));
  const params = new URLSearchParams({
    start: `${year}-01-01`, end: `${year}-12-31`,
    ...(filters.category ? { category: filters.category } : {}),
    ...(filters.department ? { department: filters.department } : {}),
    ...(filters.status ? { status: filters.status } : {}),
  });

  return (
    <div>
      <div className="cal-noprint" style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: space(2), alignItems: 'center' }}>
        <input placeholder="Search title, id, lead, record" value={filters.q}
          onChange={set('q')} style={{ ...selectStyle, minWidth: 260 }} />
        <select value={filters.category} onChange={set('category')} style={selectStyle}>
          <option value="">All categories</option>
          {(bundle.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
        <select value={filters.department} onChange={set('department')} style={selectStyle}>
          <option value="">All departments</option>
          {(bundle.departments || []).map((d) => <option key={d} value={d}>{d}</option>)}
        </select>
        <select value={filters.status} onChange={set('status')} style={selectStyle}>
          <option value="">Any status</option>
          {(bundle.statuses || []).map((s) => <option key={s} value={s}>{s.replace('_', ' ')}</option>)}
        </select>
        <div style={{ flex: 1 }} />
        <span style={{ fontSize: 12, color: color.textSecondary }}>{rows.length} of {bundle.events.length}</span>
        <Btn size="sm" variant="secondary"
          onClick={() => openAuthed(`/api/calendar/export.csv?${params.toString()}`, { filename: `bonnesante_calendar_${year}.csv` })}>
          Export CSV
        </Btn>
        <Btn size="sm" variant="secondary" onClick={() => window.print()}>Print</Btn>
      </div>

      {/* The free-text search is applied in the browser, so the CSV export
          -- which goes back to the server -- cannot honour it. Saying so is
          better than handing somebody a file with more rows than the screen
          they exported it from. */}
      {filters.q.trim() && (
        <div className="cal-noprint" style={{ fontSize: 11.5, color: color.warning, marginBottom: space(1) }}>
          The CSV export applies the dropdown filters but not the search box.
        </div>
      )}

      <DataTable
        maxHeight="calc(100vh - 340px)"
        cols={[
          { key: 'event_id', label: 'ID' },
          { key: 'on_date', label: 'Date' },
          { key: 'time', label: 'Time' },
          { key: 'title', label: 'Event', wrap: true },
          { key: 'category', label: 'Category' },
          { key: 'department', label: 'Department' },
          { key: 'lead_role', label: 'Lead' },
          { key: 'output_record', label: 'Record', wrap: true },
          { key: 'status', label: 'Status' },
        ]}
        rows={rows}
        empty="No events match those filters."
        render={(r, c) => {
          switch (c.key) {
            case 'event_id':
              return (
                <button type="button" onClick={() => onOpen(r.id)} style={{ ...linkStyle, fontFamily: font.mono }}>
                  {r.event_id}
                </button>
              );
            case 'on_date': return pretty(r.on_date);
            case 'time': return timeRange(r.start_time, r.end_time);
            case 'title':
              return (
                <span style={{ fontWeight: r.is_major ? 700 : 400 }}>
                  {r.title}{r.allow_weekend ? ' · Saturday' : ''}
                </span>
              );
            case 'category':
              return (
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                  <span style={{ width: 8, height: 8, borderRadius: '50%', background: categoryColour(r.category) }} />
                  {r.category}
                </span>
              );
            case 'status': return <StatusChip e={r} />;
            default: return r[c.key] || '—';
          }
        }}
      />
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Event drawer                                                              */
/* ------------------------------------------------------------------------ */

function EventDrawer({ id, onClose, onOpen, onChanged }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState('');
  // Which pane. Logging an outcome needs more width than the details do, so
  // the drawer grows when that pane is open rather than making a fourteen-
  // field form share 560px with a two-column label list.
  const [pane, setPane] = useState('details');

  const reload = useCallback(async () => {
    try {
      const r = await authedFetch(`/api/calendar/events/${id}`);
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Could not read that event.');
      setData(await r.json());
    } catch (e) { setErr(e.message); }
  }, [id]);

  useEffect(() => {
    setData(null); setErr(''); setPane('details');
    reload();
  }, [id, reload]);

  const changed = () => { reload(); if (onChanged) onChanged(); };

  return (
    <div className="cal-noprint" onClick={onClose} style={{
      position: 'fixed', inset: 0, background: 'rgba(8,29,79,0.35)', zIndex: 900,
      display: 'flex', justifyContent: 'flex-end',
    }}>
      <div onClick={(e) => e.stopPropagation()} style={{
        width: pane === 'log' ? 'min(880px, 100%)' : 'min(560px, 100%)',
        background: color.bg, height: '100%', transition: 'width 120ms ease',
        overflowY: 'auto', boxShadow: shadow.md, padding: space(3),
      }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: space(2) }}>
          <span style={{ fontSize: 11.5, fontFamily: font.mono, color: color.textMuted }}>
            {data?.event_id || 'Loading'}
          </span>
          <Btn size="sm" variant="ghost" onClick={onClose}>Close</Btn>
        </div>

        {err && <ErrorBox msg={err} />}
        {!data && !err && <SkeletonCards n={2} />}

        {data && (
          <>
            <div style={{ display: 'flex', gap: 6, marginBottom: space(2), flexWrap: 'wrap' }}>
              {[['details', 'Details'],
                ['log', data.log ? 'The record' : 'Log the outcome'],
                ['date', 'Move or cancel']].map(([key, label]) => (
                  <Btn key={key} size="sm"
                    variant={pane === key ? 'primary' : 'secondary'}
                    onClick={() => setPane(key)}>{label}</Btn>
              ))}
            </div>
          </>
        )}

        {data && pane === 'log' && (
          <LogOutcome eventId={data.id} onChanged={changed} />
        )}

        {data && pane === 'date' && (
          <Card pad={3}>
            <SectionTitle>Move or cancel</SectionTitle>
            <div style={{ fontSize: 12.5, color: color.textSecondary, marginBottom: space(2), lineHeight: 1.7 }}>
              {data.title} keeps its id, {data.event_id}, whatever happens to
              its date. A reason is required either way, and both are written
              into the history below.
            </div>
            <MoveOrCancel event={data} onChanged={changed} />
          </Card>
        )}

        {data && pane === 'details' && (
          <>
            <Card pad={3} style={{ marginBottom: space(2) }}>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 8, flexWrap: 'wrap' }}>
                <span style={{ width: 10, height: 10, borderRadius: '50%', background: categoryColour(data.category) }} />
                <Chip tone="neutral">{data.category}</Chip>
                {data.is_major && <Chip tone="info">major</Chip>}
                {data.allow_weekend && <Chip tone="warning">weekend</Chip>}
                <StatusChip e={data} />
              </div>
              <h3 style={{ margin: 0, fontSize: 17, color: color.navy, lineHeight: 1.35 }}>{data.title}</h3>
              <div style={{ fontSize: 12.5, color: color.textSecondary, marginTop: 8, lineHeight: 1.9 }}>
                <Field label="When">{pretty(data.on_date)} · {timeRange(data.start_time, data.end_time)}</Field>
                {data.original_date && (
                  <Field label="Moved from">
                    {pretty(data.original_date)}{data.move_reason ? ` — ${data.move_reason}` : ''}
                  </Field>
                )}
                <Field label="Department">{data.department || '—'}</Field>
                <Field label="Cadence">{data.cadence || '—'}</Field>
                <Field label="Venue">{data.venue || 'not stated'}</Field>
                <Field label="Output record">{data.output_record || 'none named'}</Field>
                {data.notes && <Field label="Notes">{data.notes}</Field>}
              </div>
            </Card>

            <Card pad={3} style={{ marginBottom: space(2) }}>
              <SectionTitle>Who</SectionTitle>
              <div style={{ fontSize: 12.5, color: color.textSecondary, lineHeight: 1.9 }}>
                <Field label="Lead role">{data.lead_role || 'none'}</Field>
                <Field label="Held by">
                  {data.lead_role_holders?.length
                    ? data.lead_role_holders.map((h) => h.full_name || h.email).join(', ')
                    : (
                      <span style={{ color: color.danger, fontWeight: 600 }}>
                        nobody — this event reminds no one until somebody is assigned
                      </span>
                    )}
                </Field>
                <Field label="Participants">{data.participant_roles || '—'}</Field>
              </div>
            </Card>

            {!!data.prep_events?.length && (
              <Card pad={3} style={{ marginBottom: space(2) }}>
                <SectionTitle>Preparation</SectionTitle>
                {data.prep_events.map((p) => (
                  <button key={p.id} type="button" onClick={() => onOpen(p.id)} style={{
                    ...linkStyle, display: 'block', textAlign: 'left', fontSize: 12.5, marginTop: 6, lineHeight: 1.5,
                  }}>
                    {pretty(p.on_date)} — {p.title}
                  </button>
                ))}
              </Card>
            )}

            {data.prepares_for_ref && (
              <Card pad={3} style={{ marginBottom: space(2) }}>
                <SectionTitle>Prepares for</SectionTitle>
                <div style={{ fontSize: 12.5, color: color.textSecondary, lineHeight: 1.6 }}>
                  {data.prepares_for_title}
                  <br />
                  <span style={{ fontFamily: font.mono, fontSize: 11 }}>{data.prepares_for_ref}</span>
                  {' · '}{pretty(data.prepares_for_date)}
                </div>
              </Card>
            )}

            <Card pad={3} style={{ marginBottom: space(2) }}>
              <SectionTitle>Outcome</SectionTitle>
              {data.log ? (
                <div style={{ fontSize: 12.5, color: color.textSecondary, lineHeight: 1.9 }}>
                  <Field label="Held on">{pretty(data.log.held_on)}</Field>
                  <Field label="Outcome">{String(data.log.outcome || '').replace(/_/g, ' ')}</Field>
                  <Field label="Attendance">{data.log.attendance_count ?? '—'}</Field>
                  <Field label="Logged by">{data.log.logged_by_name || '—'}</Field>
                  <Field label="Approved">
                    {data.log.approved_at ? `by ${data.log.approved_by_name || 'an approver'}` : 'not yet'}
                  </Field>
                  {data.log.summary && <Field label="Summary">{data.log.summary}</Field>}
                </div>
              ) : (
                <div style={{ fontSize: 12.5, color: color.textMuted, lineHeight: 1.7 }}>
                  Nothing has been logged against this event.
                  {' '}
                  <button type="button" style={linkStyle} onClick={() => setPane('log')}>
                    Log what happened
                  </button>.
                </div>
              )}
              {data.log && !data.log.approved_at && (
                <div style={{ marginTop: space(1.5) }}>
                  <Btn size="sm" variant="secondary" onClick={() => setPane('log')}>
                    Open the record
                  </Btn>
                </div>
              )}
            </Card>

            <Card pad={3}>
              <SectionTitle>History</SectionTitle>
              {data.history?.length ? data.history.map((h, i) => (
                <div key={i} style={{ fontSize: 12, color: color.textSecondary, paddingBottom: 8, marginTop: 8, borderBottom: i < data.history.length - 1 ? `1px solid ${color.border}` : 'none', lineHeight: 1.6 }}>
                  <span style={{ fontWeight: 600, color: color.text }}>{h.action.replace(/_/g, ' ')}</span>
                  {h.actor_label ? ` by ${h.actor_label}` : ''}
                  <br />
                  <span style={{ fontSize: 11, color: color.textMuted }}>
                    {h.created_at ? new Date(h.created_at).toLocaleString() : ''}
                  </span>
                  {h.reason && <><br />{h.reason}</>}
                </div>
              )) : (
                <div style={{ fontSize: 12.5, color: color.textMuted }}>
                  Nothing has been changed about this event since it was imported.
                </div>
              )}
            </Card>
          </>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Roles                                                                     */
/* ------------------------------------------------------------------------ */

function RolesView({ onChanged }) {
  const [roles, setRoles] = useState(null);
  const [users, setUsers] = useState([]);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState('');
  const [pick, setPick] = useState({});

  const load = useCallback(async () => {
    setErr('');
    try {
      const [a, b] = await Promise.all([
        authedFetch('/api/calendar/roles'),
        authedFetch('/api/calendar/roles/candidates'),
      ]);
      if (!a.ok) throw new Error((await a.json().catch(() => ({}))).detail || 'Could not read the roles.');
      const rolesBody = await a.json();
      setRoles(rolesBody.roles || []);
      if (b.ok) setUsers((await b.json()).users || []);
    } catch (e) { setErr(e.message); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const assign = async (role) => {
    const userId = pick[role.id];
    if (!userId) return;
    setBusy(role.id); setErr('');
    try {
      const r = await authedFetch(`/api/calendar/roles/${role.id}/members`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: userId, is_primary: !role.members.length }),
      });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Could not assign.');
      setPick((p) => ({ ...p, [role.id]: '' }));
      await load();
      if (onChanged) onChanged();
    } catch (e) { setErr(e.message); }
    setBusy('');
  };

  const end = async (member) => {
    const reason = window.prompt('Why is this person no longer in the role? (optional)');
    if (reason === null) return;      // cancelled; do nothing
    setBusy(member.id); setErr('');
    try {
      const query = reason ? `?reason=${encodeURIComponent(reason)}` : '';
      const r = await authedFetch(`/api/calendar/roles/members/${member.id}${query}`, { method: 'DELETE' });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Could not end that assignment.');
      await load();
      if (onChanged) onChanged();
    } catch (e) { setErr(e.message); }
    setBusy('');
  };

  if (!roles) return <SkeletonCards n={3} />;

  const internal = roles.filter((r) => !r.is_external);
  const external = roles.filter((r) => r.is_external);

  return (
    <div>
      <Banner tone="info" title="A role is held by a login, not by a staff record">
        The calendar names roles — "Managing Director", "QC Officer" — because that is
        how the company wrote it. Anything that has to reach a person resolves through
        this page. A member of staff without an account cannot hold a role, which is
        why this list is shorter than the staff list.
      </Banner>

      {err && <div style={{ marginTop: space(2) }}><ErrorBox msg={err} /></div>}

      <div style={{ marginTop: space(2) }}>
        <DataTable
          cols={[
            { key: 'name', label: 'Role' },
            { key: 'leads_events', label: 'Leads', align: 'right' },
            { key: 'participates_events', label: 'Takes part', align: 'right' },
            { key: 'members', label: 'Held by', wrap: true },
            { key: 'assign', label: 'Assign' },
          ]}
          rows={internal}
          render={(r, c) => {
            switch (c.key) {
              case 'name':
                return (
                  <span style={{ fontWeight: r.members.length ? 500 : 700, color: r.members.length ? color.text : color.danger }}>
                    {r.name}
                  </span>
                );
              case 'leads_events': return r.leads_events;
              case 'participates_events': return r.participates_events;
              case 'members':
                return r.members.length ? (
                  <span style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {r.members.map((m) => (
                      <span key={m.id} style={{
                        display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 11.5,
                        border: `1px solid ${color.border}`, borderRadius: radius.pill, padding: '2px 8px',
                      }}>
                        {m.full_name || m.email}{m.is_primary ? ' ·' : ''}
                        <button type="button" onClick={() => end(m)} disabled={busy === m.id}
                          style={{ ...linkStyle, color: color.danger, fontSize: 11 }}>remove</button>
                      </span>
                    ))}
                  </span>
                ) : (
                  <span style={{ color: color.danger, fontSize: 11.5 }}>
                    nobody — {r.leads_events} events reach no one
                  </span>
                );
              case 'assign':
                return (
                  <span style={{ display: 'flex', gap: 6 }}>
                    <select value={pick[r.id] || ''} onChange={(e) => setPick((p) => ({ ...p, [r.id]: e.target.value }))}
                      style={{ ...selectStyle, padding: '4px 8px', fontSize: 11.5 }}>
                      <option value="">Choose a person…</option>
                      {users.map((u) => <option key={u.id} value={u.id}>{u.full_name || u.email} ({u.role})</option>)}
                    </select>
                    <Btn size="sm" onClick={() => assign(r)} disabled={!pick[r.id] || busy === r.id}>Add</Btn>
                  </span>
                );
              default: return r[c.key];
            }
          }}
        />
      </div>

      {!!external.length && (
        <div style={{ marginTop: space(3) }}>
          <SectionTitle>Outside parties</SectionTitle>
          <div style={{ fontSize: 12, color: color.textMuted, marginBottom: space(1), lineHeight: 1.7 }}>
            These are not positions in the company and cannot be given to an account.
            They are listed so that an event naming one does not look like an unfilled
            vacancy for the rest of the year.
          </div>
          <DataTable
            cols={[{ key: 'name', label: 'Party' }, { key: 'leads_events', label: 'Leads', align: 'right' }]}
            rows={external}
            render={(r, c) => r[c.key]}
          />
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Holidays and rules                                                        */
/* ------------------------------------------------------------------------ */

function HolidaysView({ bundle }) {
  const holidays = bundle.holidays || [];
  const unconfirmed = holidays.filter((h) => !h.confirmed);

  return (
    <div>
      {!!unconfirmed.length && (
        <Banner tone="warning" title={`${unconfirmed.length} of ${holidays.length} dates are not confirmed`}>
          Islamic holidays are computed from a Hijri conversion and a weekend substitute
          is a convention, not a declaration. Neither is official until the Federal
          Government declares it, so events placed around them may still move. Nothing
          here is treated as settled.
        </Banner>
      )}

      <div style={{ marginTop: space(2) }}>
        <SectionTitle>Holidays and election days</SectionTitle>
        <DataTable
          cols={[
            { key: 'on_date', label: 'Date' },
            { key: 'name', label: 'Holiday', wrap: true },
            { key: 'kind', label: 'Kind' },
            { key: 'confirmed', label: 'Confirmed' },
          ]}
          rows={holidays}
          render={(r, c) => {
            if (c.key === 'on_date') return pretty(r.on_date);
            if (c.key === 'kind') return String(r.kind || '').replace(/_/g, ' ');
            if (c.key === 'confirmed') {
              return r.confirmed
                ? <Chip tone="success">confirmed</Chip>
                : <Chip tone="warning">not declared</Chip>;
            }
            return r[c.key];
          }}
        />
      </div>

      <div style={{ marginTop: space(3) }}>
        <SectionTitle>Blackout periods</SectionTitle>
        <div style={{ fontSize: 12, color: color.textMuted, marginBottom: space(1), lineHeight: 1.7 }}>
          A blackout restricts what may be scheduled rather than closing the company.
          "Blocks everything" is the Christmas and New Year closure; the others keep
          major events and late sittings out of Holy Week and Ramadan.
        </div>
        <DataTable
          cols={[
            { key: 'starts_on', label: 'From' },
            { key: 'ends_on', label: 'To' },
            { key: 'name', label: 'Period', wrap: true },
            { key: 'blocks', label: 'Effect' },
          ]}
          rows={bundle.blackouts || []}
          render={(r, c) => {
            if (c.key === 'starts_on') return pretty(r.starts_on);
            if (c.key === 'ends_on') return pretty(r.ends_on);
            if (c.key === 'blocks') {
              return r.blocks_all
                ? <Chip tone="danger">blocks everything</Chip>
                : r.blocks_major ? <Chip tone="warning">no major events</Chip>
                  : <Chip tone="neutral">advisory</Chip>;
            }
            return r[c.key];
          }}
        />
      </div>

      <div style={{ marginTop: space(3) }}>
        <SectionTitle>Working rules</SectionTitle>
        <Card pad={3}>
          <ul style={{ margin: 0, paddingLeft: 20, fontSize: 12.5, color: color.textSecondary, lineHeight: 2 }}>
            <li>Monday to Friday are working days. A Saturday carries an event only when it is flagged for the weekend — the four community outreaches.</li>
            <li>All times are {bundle.year.timezone || 'Africa/Lagos'}, which is UTC+1 all year with no daylight saving.</li>
            <li>The financial year runs 21 December to 20 December. FY{bundle.year.year} is {pretty(bundle.year.fy_start)} to {pretty(bundle.year.fy_end)}.</li>
            <li>The company closes on 24 December and resumes on the first working day after New Year — {pretty(bundle.year.resumes_on)} for this year.</li>
            <li>The year opens on the first working day of January, {pretty(bundle.year.year_opens_on)}.</li>
            <li>Event ids are permanent. Moving an event keeps its id and records the date it came from.</li>
          </ul>
        </Card>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------------ */
/* Shared bits                                                               */
/* ------------------------------------------------------------------------ */

/**
 * Print rules. The letterhead only appears on paper, so the screen is not
 * carrying a logo it does not need, and the twelve mini-months are forced to
 * three across so a year fits one A4 sheet in landscape.
 */
function PrintStyles() {
  return (
    <>
      <div className="cal-printonly" style={{ display: 'none' }}>
        <img src="/letterhead-logo.png" alt="AstroBSM — BonneSante Medicals" style={{ height: 54 }} />
        <div style={{ fontSize: 10, color: '#444', marginTop: 4 }}>
          AstroBSM — BonneSante Medicals · Company Calendar · www.bonnesantemedicals.com
        </div>
      </div>
      <style>{`
        .cal-year-grid {
          display: grid;
          grid-template-columns: repeat(auto-fill, minmax(215px, 1fr));
          gap: ${space(2)};
        }
        .cal-week-grid {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
          gap: ${space(2)};
        }
        .cal-printonly { display: none; }
        @media print {
          @page { size: A4 landscape; margin: 10mm; }
          .cal-noprint, .sidebar, nav, header, .app-sidebar { display: none !important; }
          .cal-printonly { display: block !important; margin-bottom: 8mm; }
          .cal-year-grid { grid-template-columns: repeat(3, 1fr); gap: 4mm; }
          .cal-week-grid { grid-template-columns: repeat(3, 1fr); gap: 4mm; }
          body { background: #fff !important; }
          button { text-decoration: none !important; }
        }
      `}</style>
    </>
  );
}

/**
 * The dashboard widget. Exported separately so the executive dashboard can
 * show it without loading the whole calendar module.
 */
export function UpcomingEventsWidget({ days = 14, limit = 6, department = null, onOpenModule }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState('');

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const params = new URLSearchParams({ days: String(days), limit: String(limit) });
        if (department) params.set('department', department);
        const r = await authedFetch(`/api/calendar/upcoming?${params.toString()}`);
        if (!r.ok) {
          // A 403 here is normal: not everybody is granted the calendar.
          // The widget goes quiet rather than showing an error on a
          // dashboard it is only a corner of.
          if (alive) setErr(r.status === 403 ? 'hidden' : 'Could not read the calendar.');
          return;
        }
        if (alive) setData(await r.json());
      } catch (e) { if (alive) setErr('Could not read the calendar.'); }
    })();
    return () => { alive = false; };
  }, [days, limit, department]);

  if (err === 'hidden') return null;

  return (
    <Card pad={3}>
      <SectionTitle right={data?.unlogged_past_events
        ? <Chip tone="danger">{data.unlogged_past_events} unlogged</Chip>
        : null}>
        Upcoming company events
      </SectionTitle>

      {err && <ErrorBox msg={err} />}
      {!data && !err && <SkeletonCards n={2} />}

      {data && (data.items.length === 0 ? (
        <div style={{ fontSize: 12.5, color: color.textMuted, lineHeight: 1.7 }}>
          Nothing scheduled in the next {data.window_days} days.
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {data.items.map((e) => (
            <div key={e.id} style={{
              display: 'flex', gap: 10, alignItems: 'flex-start',
              borderLeft: `3px solid ${categoryColour(e.category)}`,
              paddingLeft: 10, paddingBottom: 2,
            }}>
              <div style={{ minWidth: 62 }}>
                <div style={{ fontSize: 11.5, fontWeight: 700, color: color.navy }}>
                  {e.days_away === 0 ? 'Today' : e.days_away === 1 ? 'Tomorrow' : `in ${e.days_away} days`}
                </div>
                <div style={{ fontSize: 10.5, color: color.textMuted, fontFamily: font.mono }}>
                  {timeRange(e.start_time, e.end_time)}
                </div>
              </div>
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 12.5, fontWeight: e.is_major ? 700 : 500, color: color.text, lineHeight: 1.4 }}>
                  {e.title}
                </div>
                <div style={{ fontSize: 10.5, color: color.textSecondary, marginTop: 2 }}>
                  {e.lead_role || 'no lead'}
                  {e.lead_user_name ? ` — ${e.lead_user_name}` : ''}
                  {e.venue ? ` · ${e.venue}` : ''}
                </div>
              </div>
            </div>
          ))}
        </div>
      ))}

      {data && onOpenModule && (
        <div style={{ marginTop: space(2) }}>
          <Btn size="sm" variant="secondary" onClick={onOpenModule}>Open the calendar</Btn>
        </div>
      )}
    </Card>
  );
}
