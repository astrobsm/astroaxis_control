import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Banner, Btn, Card, Chip, DataTable, SectionTitle, Skeleton,
} from './ui/kit';
import { color, space } from './ui/theme';
import { openAuthed } from './utils/api';
import { formatSeconds } from './utils/duration';
import { parseQuestions, forImport, SAMPLE } from './utils/questionMarkdown';

/**
 * Writing a paper, and marking what comes back.
 *
 * TWO SCREENS, ONE REASON TO BE IN THE SAME FILE
 * ----------------------------------------------
 * A paper that mixes multiple choice with essays is only usable if both
 * exist: authoring essays without a way to mark them would leave papers
 * that can never produce a result. They ship together and they are read
 * together.
 *
 * WHY THESE TAKE `api` AS A PROP
 * ------------------------------
 * The configured fetch wrapper lives in Recruitment.js, which imports this
 * file. Importing it back would be a cycle. Passing it down keeps one
 * definition of how this module talks to the server, with no second copy
 * of the base path or the error flattening to drift.
 *
 * THE RULE THESE SCREENS EXIST TO HOLD
 * ------------------------------------
 * A paper with an unmarked essay has NO percentage. Not a provisional one,
 * not the multiple-choice half: none. A partial percentage reads as a mark
 * out of a hundred and would flow into the composite and the ranking as
 * one. Both screens say that in words wherever a number is missing,
 * because a blank with no explanation is read as a bug and worked around.
 */

const KIND_LABEL = { mcq: 'Multiple choice', essay: 'Essay', oral: 'Oral' };

/* ------------------------------------------------------------------ *
 * Writing a paper from markdown
 * ------------------------------------------------------------------ */

export function QuestionWriter({ bank, api, busy, onClose, onSaved }) {
  const [text, setText] = useState('');
  const [mode, setMode] = useState('append');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);
  const [showHelp, setShowHelp] = useState(false);

  // Parsed on every keystroke. The parser is pure and does no I/O, so the
  // preview is honest about what would be saved without a round trip --
  // and the author finds a broken block while they are still looking at
  // it, not after a failed save.
  const parsed = useMemo(() => parseQuestions(text), [text]);
  const existing = bank.question_count || 0;
  const sat = bank.attempt_count || 0;

  const save = async () => {
    setSaving(true);
    setError('');
    try {
      const out = await api(`/banks/${bank.id}/questions/import`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          questions: forImport(parsed.questions), mode,
        }),
      });
      setResult(out);
      onSaved();
    } catch (e) {
      setError(e.message);
    } finally {
      setSaving(false);
    }
  };

  if (result) {
    return (
      <Modal title="Saved" onClose={onClose} wide>
        <Banner tone="success" title={`${result.added} question(s) saved`}>
          {result.note}
        </Banner>
        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
          <Btn onClick={onClose}>Close</Btn>
        </div>
      </Modal>
    );
  }

  const blocked = parsed.errors.length > 0 || parsed.questions.length === 0;

  return (
    <Modal title={`Write questions — ${bank.title}`} onClose={onClose} wide>
      {bank.status !== 'draft' && (
        <Banner tone="warning" title={`This paper is ${bank.status}`}>
          {sat > 0 ? (
            <>
              {sat} candidate(s) have already sat it. You may add questions,
              but you cannot replace them: the next candidate would sit a
              different paper under the same title and pass mark, and the
              two marks would look comparable without being so. Retire it
              and generate a new one instead.
            </>
          ) : (
            <>
              It is already published, so anything you add here can be
              served to a candidate as soon as it is saved. Read it twice.
            </>
          )}
        </Banner>
      )}

      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: space(1) }}>
        <Label>Paste or type the questions</Label>
        <div style={{ flex: 1 }} />
        <Btn size="sm" variant="ghost"
          onClick={() => setShowHelp((v) => !v)}>
          {showHelp ? 'Hide the format' : 'How do I write these?'}
        </Btn>
        <Btn size="sm" variant="secondary"
          onClick={() => setText(SAMPLE)}>
          Load a worked example
        </Btn>
      </div>

      {showHelp && <FormatHelp />}

      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        spellCheck
        placeholder={'1. What does FIFO mean?\n   A) Fastest in, first out\n  *B) First in, first out\n\n2. [essay 10] Describe how you receive a delivery.\n   Scheme:\n   0-3 nothing checked\n   4-7 waybill and count\n   8-10 waybill, count, batch, expiry'}
        style={{
          width: '100%', boxSizing: 'border-box', minHeight: 260,
          padding: '11px 13px', border: `1px solid ${color.border}`,
          borderRadius: 8, fontSize: 13,
          fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
          lineHeight: 1.55, resize: 'vertical', background: '#fff',
          color: '#0F172A', whiteSpace: 'pre', overflowWrap: 'normal',
          overflowX: 'auto',
        }} />

      <Preview parsed={parsed} />

      {error && (
        <div style={{ marginTop: space(1) }}>
          <Banner tone="danger" title="The server refused the paste">
            {error}
          </Banner>
        </div>
      )}

      <div style={{ marginTop: space(2), display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <label style={{ display: 'flex', alignItems: 'center', gap: 7, fontSize: 13.5 }}>
          <input type="radio" checked={mode === 'append'}
            onChange={() => setMode('append')} />
          Add to the {existing} question(s) already in this paper
        </label>
        <label style={{
          display: 'flex', alignItems: 'center', gap: 7, fontSize: 13.5,
          opacity: sat > 0 ? 0.5 : 1,
        }}>
          <input type="radio" checked={mode === 'replace'} disabled={sat > 0}
            onChange={() => setMode('replace')} />
          Replace every question in this paper
          {sat > 0 && ' (not possible — it has been sat)'}
        </label>
      </div>

      <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: space(2) }}>
        <Btn variant="ghost" onClick={onClose}>Cancel</Btn>
        <Btn disabled={busy || saving || blocked} onClick={save}>
          {saving ? 'Saving...' : (
            mode === 'replace'
              ? `Replace with these ${parsed.questions.length}`
              : `Add these ${parsed.questions.length}`)}
        </Btn>
      </div>
      {parsed.errors.length > 0 && (
        <div style={{ fontSize: 12.5, color: color.textSecondary, marginTop: space(1), textAlign: 'right' }}>
          Fix the {parsed.errors.length} problem(s) above first. A paste with
          an error in it is refused whole &mdash; half a paper looks like a
          paper, and somebody would publish it.
        </div>
      )}
    </Modal>
  );
}

function Preview({ parsed }) {
  const { questions, errors, counts, totalMarks } = parsed;
  const essays = counts.essay || 0;

  return (
    <div style={{ marginTop: space(2) }}>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginBottom: space(1) }}>
        <Label>What would be saved</Label>
        <div style={{ flex: 1 }} />
        {counts.mcq ? <Chip tone="info">{counts.mcq} multiple choice</Chip> : null}
        {essays ? <Chip tone="warning">{essays} essay</Chip> : null}
        {questions.length > 0 && <Chip>{totalMarks} marks in all</Chip>}
        {errors.length > 0 && <Chip tone="danger">{errors.length} problem(s)</Chip>}
      </div>

      {errors.length > 0 && (
        <div style={{ marginBottom: space(1) }}>
          {errors.map((e, i) => (
            <div key={i} style={{
              fontSize: 13, background: '#FEF2F2', border: '1px solid #FECACA',
              color: '#991B1B', borderRadius: 7, padding: '8px 11px',
              marginBottom: 6,
            }}>
              <strong>Line {e.line}</strong>
              {e.number ? ` (question ${e.number})` : ''}: {e.error}
            </div>
          ))}
        </div>
      )}

      {essays > 0 && (
        <Banner tone="warning" title="An essay has to be marked by a person">
          A paper with an essay in it has <strong>no percentage</strong>
          {' '}until every essay on it has been marked &mdash; not even the
          multiple-choice half. A part-marked percentage would read as a
          mark out of a hundred and would feed the ranking as one. Marking
          is on the <strong>Marking</strong> tab once candidates submit.
        </Banner>
      )}

      {questions.length === 0 && errors.length === 0 ? (
        <div style={{ fontSize: 13, color: color.textSecondary, padding: '10px 0' }}>
          Nothing yet. Type a question, or load the worked example.
        </div>
      ) : (
        questions.map((q, i) => (
          <div key={i} style={{
            border: `1px solid ${color.border}`, borderRadius: 8,
            padding: '10px 12px', marginBottom: 8, background: '#fff',
          }}>
            <div style={{ display: 'flex', gap: 6, alignItems: 'baseline', flexWrap: 'wrap' }}>
              <Chip tone={q.kind === 'essay' ? 'warning' : 'info'}>
                {KIND_LABEL[q.kind]}
              </Chip>
              {q.competency && <Chip>{q.competency}</Chip>}
              <Chip>{q.max_marks} mark{q.max_marks === 1 ? '' : 's'}</Chip>
            </div>
            <div style={{ fontSize: 14, margin: '7px 0 5px', color: '#0F172A' }}>
              {q.prompt}
            </div>
            {q.options && (
              <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13.5, lineHeight: 1.6 }}>
                {q.options.map((o) => (
                  <li key={o.key} style={{
                    color: o.key === q.correct_option ? '#15803D' : '#334155',
                    fontWeight: o.key === q.correct_option ? 700 : 400,
                  }}>
                    {o.key}) {o.text}
                    {o.key === q.correct_option && ' ← correct'}
                  </li>
                ))}
              </ul>
            )}
            {q.marking_guide && (
              <div style={{ marginTop: 6 }}>
                <div style={{ fontSize: 11.5, textTransform: 'uppercase', letterSpacing: '0.05em', color: color.textSecondary }}>
                  Marking scheme
                </div>
                <div style={{ whiteSpace: 'pre-wrap', fontSize: 13, color: '#334155' }}>
                  {q.marking_guide}
                </div>
              </div>
            )}
            {q.model_answer && (
              <div style={{ marginTop: 6 }}>
                <div style={{ fontSize: 11.5, textTransform: 'uppercase', letterSpacing: '0.05em', color: color.textSecondary }}>
                  Model answer (marker only)
                </div>
                <div style={{ whiteSpace: 'pre-wrap', fontSize: 13, color: '#334155' }}>
                  {q.model_answer}
                </div>
              </div>
            )}
          </div>
        ))
      )}
    </div>
  );
}

function FormatHelp() {
  return (
    <div style={{
      border: `1px solid ${color.border}`, borderRadius: 8,
      padding: '11px 13px', marginBottom: space(1), background: '#F8FAFC',
      fontSize: 13, lineHeight: 1.6,
    }}>
      <p style={{ margin: '0 0 7px' }}>
        <strong>Multiple choice.</strong> Number the question, then put each
        option on its own line starting <code>A)</code>, <code>B)</code> and
        so on. Mark the right one with a <code>*</code> in front of it, or
        add a line <code>Answer: B</code>. Either works. If you use both and
        they disagree, the paste is refused rather than guessed at.
      </p>
      <p style={{ margin: '0 0 7px' }}>
        <strong>Essay.</strong> Write <code>[essay 10]</code> after the
        number to say it is an essay worth ten marks, then a line{' '}
        <code>Scheme:</code> followed by what earns what. A{' '}
        <code>Model answer:</code> section is optional and is never shown to
        a candidate.
      </p>
      <p style={{ margin: '0 0 7px' }}>
        <strong>Competencies.</strong> A line starting <code>##</code> names
        a competency, and every question after it carries that label until
        the next <code>##</code>. The scorecard groups marks by it.
      </p>
      <p style={{ margin: 0, color: color.textSecondary }}>
        A multiple-choice question is worth 1 mark unless you write{' '}
        <code>[2 marks]</code>. An essay must say what it is worth: one
        carrying the same as a tick-box would make the paper almost all
        multiple choice however much is written.
      </p>
    </div>
  );
}

/* ------------------------------------------------------------------ *
 * Marking what came back
 * ------------------------------------------------------------------ */

export function MarkingDesk({ api, act, busy, openings }) {
  const [rows, setRows] = useState(null);
  const [openingId, setOpeningId] = useState('');
  const [paper, setPaper] = useState(null);

  const load = useCallback(async () => {
    const q = openingId ? `?opening_id=${openingId}` : '';
    try { setRows(await api(`/marking${q}`)); } catch (e) { setRows([]); }
  }, [api, openingId]);

  useEffect(() => { load(); }, [load]);

  const openPaper = async (attemptId) => {
    const d = await act(() => api(`/marking/${attemptId}`));
    if (d) setPaper(d);
  };

  return (
    <>
      <Card>
        <SectionTitle right={(
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            <select style={select} value={openingId}
              onChange={(e) => setOpeningId(e.target.value)}>
              <option value="">All positions</option>
              {(openings || []).map((o) => (
                <option key={o.id} value={o.id}>{o.ref} — {o.title}</option>
              ))}
            </select>
            <Btn size="sm" variant="ghost" icon="refresh" onClick={load}>
              Refresh
            </Btn>
          </div>
        )}>
          Papers waiting to be marked
        </SectionTitle>

        <Banner tone="info" title="Why these have no score yet">
          A multiple-choice paper is finished the moment it is submitted. A
          paper with an essay in it is not: somebody has to read what was
          written and award marks against the scheme. Until then the paper
          carries <strong>no percentage at all</strong> &mdash; not even the
          multiple-choice half &mdash; because a part-marked percentage
          reads as a mark out of a hundred and would feed the composite and
          the ranking as one. The candidate is not shown a score either way.
        </Banner>

        {!rows ? <Skeleton h={120} /> : (
          <DataTable
            cols={[
              { key: 'who', label: 'Candidate' },
              { key: 'post', label: 'Position' },
              { key: 'paper', label: 'Paper' },
              { key: 'auto', label: 'Auto-scored', align: 'right' },
              { key: 'left', label: 'Marks to award', align: 'right' },
              { key: 'when', label: 'Submitted' },
              { key: 'do', label: '', align: 'right' },
            ]}
            rows={rows}
            empty="Nothing waiting. Every submitted paper is fully marked."
            render={(r, c) => {
              if (c.key === 'who') {
                return (
                  <span>
                    <strong>{r.full_name}</strong>
                    <div style={{ fontSize: 12, color: color.textSecondary }}>
                      {r.application_ref}
                    </div>
                  </span>
                );
              }
              if (c.key === 'post') return r.category_label || r.opening_title;
              if (c.key === 'paper') return r.bank_title;
              if (c.key === 'auto') {
                return `${r.score ?? 0} / ${r.max_score ?? '?'}`;
              }
              if (c.key === 'left') {
                return (
                  <Chip tone="warning">
                    {r.pending_marks} in {r.essays_to_mark} essay(s)
                  </Chip>
                );
              }
              if (c.key === 'when') {
                return r.submitted_at
                  ? new Date(r.submitted_at).toLocaleString() : '—';
              }
              return (
                <Btn size="sm" disabled={busy}
                  onClick={() => openPaper(r.id)}>
                  Mark it
                </Btn>
              );
            }} />
        )}
      </Card>

      {paper && (
        <MarkPaper
          paper={paper}
          api={api}
          act={act}
          busy={busy}
          onClose={() => { setPaper(null); load(); }}
          onMarked={async () => {
            const fresh = await act(() => api(`/marking/${paper.id}`));
            if (fresh) setPaper(fresh);
            load();
          }} />
      )}
    </>
  );
}

function MarkPaper({ paper, api, act, busy, onClose, onMarked }) {
  const left = paper.essays_to_mark || 0;

  return (
    <Modal
      title={`${paper.full_name} — ${paper.bank_title}`}
      onClose={onClose} wide>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: space(2) }}>
        <Chip>{paper.application_ref}</Chip>
        <Chip>{paper.opening_ref}</Chip>
        <Chip tone="info">
          auto-scored {paper.score ?? 0} / {paper.max_score ?? '?'}
        </Chip>
        {(paper.pending_marks || 0) > 0
          ? <Chip tone="warning">{paper.pending_marks} marks to award</Chip>
          : <Chip tone="success">fully marked</Chip>}
        {paper.percent != null && (
          <Chip tone={paper.passed ? 'success' : 'danger'}>
            {paper.percent}% {paper.passed ? 'pass' : 'below the pass mark'}
          </Chip>
        )}
      </div>

      <Banner tone={left > 0 ? 'warning' : 'success'}
        title={left > 0
          ? `${left} essay answer(s) still to mark`
          : 'This paper is fully marked'}>
        {paper.note}
      </Banner>

      {(paper.questions || []).map((q) => (
        <QuestionToMark
          key={q.id}
          attemptId={paper.id}
          q={q}
          api={api}
          act={act}
          busy={busy}
          onMarked={onMarked} />
      ))}

      <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: space(2) }}>
        <Btn onClick={onClose}>Done</Btn>
      </div>
    </Modal>
  );
}

function QuestionToMark({ attemptId, q, api, act, busy, onMarked }) {
  const [marks, setMarks] = useState(
    q.marks == null ? '' : String(q.marks));
  const [note, setNote] = useState(q.marker_note || '');
  const isEssay = q.kind === 'essay';
  const written = (q.answer_text || '').trim();

  const submit = async () => {
    const out = await act(
      () => api(`/marking/${attemptId}/questions/${q.id}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ marks: Number(marks), note }),
      }),
      'Mark recorded.');
    if (out) onMarked();
  };

  return (
    <div style={{
      border: `1px solid ${q.awaiting_mark ? '#FCD34D' : color.border}`,
      background: q.awaiting_mark ? '#FFFBEB' : '#fff',
      borderRadius: 8, padding: '11px 13px', marginBottom: 9,
    }}>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'baseline' }}>
        <strong style={{ fontSize: 13 }}>Q{q.seq}</strong>
        <Chip tone={isEssay ? 'warning' : 'info'}>{KIND_LABEL[q.kind]}</Chip>
        {q.competency && <Chip>{q.competency}</Chip>}
        <Chip>
          {q.marks == null ? '—' : q.marks} / {q.max_marks}
        </Chip>
        {q.marked_at && (
          <span style={{ fontSize: 12, color: color.textSecondary }}>
            marked by {q.marked_by_name || 'somebody no longer on the system'}
            {' on '}{new Date(q.marked_at).toLocaleString()}
          </span>
        )}
      </div>

      <div style={{ fontSize: 14, margin: '7px 0', color: '#0F172A', whiteSpace: 'pre-wrap' }}>
        {q.prompt}
      </div>

      {!isEssay ? (
        <div style={{ fontSize: 13, color: color.textSecondary }}>
          Chose <strong>{q.chosen_option || 'nothing'}</strong>; the correct
          option is <strong>{q.correct_option}</strong>. Scored by the
          server, and not editable here &mdash; a hand-entered mark on a
          multiple-choice question would be a way to quietly change a result
          the key already decided.
        </div>
      ) : (
        <>
          <div style={{ marginBottom: 8 }}>
            <Label>What the candidate wrote</Label>
            <div style={{
              whiteSpace: 'pre-wrap', fontSize: 13.5, lineHeight: 1.6,
              background: '#F8FAFC', border: `1px solid ${color.border}`,
              borderRadius: 7, padding: '9px 11px', color: '#0F172A',
            }}>
              {written || (
                <em style={{ color: color.textSecondary }}>
                  Nothing was written. This scored zero without being queued
                  for marking &mdash; there is no answer to read.
                </em>
              )}
            </div>
          </div>

          {q.marking_guide && (
            <div style={{ marginBottom: 8 }}>
              <Label>Marking scheme</Label>
              <div style={{ whiteSpace: 'pre-wrap', fontSize: 13, color: '#334155' }}>
                {q.marking_guide}
              </div>
            </div>
          )}
          {q.model_answer && (
            <div style={{ marginBottom: 8 }}>
              <Label>Model answer</Label>
              <div style={{ whiteSpace: 'pre-wrap', fontSize: 13, color: '#334155' }}>
                {q.model_answer}
              </div>
            </div>
          )}

          {written ? (
            <div style={{ display: 'flex', gap: 8, alignItems: 'flex-end', flexWrap: 'wrap' }}>
              <div style={{ width: 130 }}>
                <Label>Marks (of {q.max_marks})</Label>
                <input style={textInput} type="number" min="0"
                  max={q.max_marks} step="0.5" value={marks}
                  onChange={(e) => setMarks(e.target.value)} />
              </div>
              <div style={{ flex: '1 1 260px', minWidth: 0 }}>
                <Label>Why this mark (optional, kept on the record)</Label>
                <input style={textInput} value={note}
                  onChange={(e) => setNote(e.target.value)} />
              </div>
              <Btn size="sm" disabled={busy || marks === ''}
                onClick={submit}>
                {q.marked_at ? 'Change the mark' : 'Award'}
              </Btn>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ *
 * The acceptance, for the office
 *
 * One screen answering the questions somebody actually asks months later:
 * did they accept, when, what did they sign, what policy were they shown,
 * and is the letter on file still the letter they signed?
 *
 * THE LINE THIS SCREEN WILL NOT CROSS
 * -----------------------------------
 * Every figure here is reported by the candidate's own device and says how
 * long something was on their screen. It is not evidence of reading, and
 * this screen says so in those words next to the figures -- because a
 * column headed "time spent reading" gets quoted in a disciplinary or a
 * tribunal by somebody who was not here and does not know what it is.
 *
 * There is no edit control anywhere on this screen, and that is the point.
 * The table is append-only in the database; a correction is a new
 * acceptance that supersedes the old one, and the old one stays readable.
 * ------------------------------------------------------------------ */

export function AcceptanceRecord({ applicationId, name, api, onClose }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [downloading, setDownloading] = useState(false);

  useEffect(() => {
    let live = true;
    api(`/applications/${applicationId}/acceptance`)
      .then((d) => { if (live) { setData(d); setError(''); } })
      .catch((e) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [api, applicationId]);

  const title = `Acceptance — ${name || ''}`;

  if (error) {
    return (
      <Modal title={title} onClose={onClose} wide>
        <Banner tone="warning" title="Nothing to show yet">{error}</Banner>
        <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
          <Btn onClick={onClose}>Close</Btn>
        </div>
      </Modal>
    );
  }

  if (!data) {
    return (
      <Modal title={title} onClose={onClose} wide>
        <Skeleton h={180} />
      </Modal>
    );
  }

  const live = data.acceptance;
  const superseded = (data.history || []).filter((h) => h.id !== live?.id);

  return (
    <Modal title={title} onClose={onClose} wide>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: space(2) }}>
        <Chip>{data.letter_ref || 'no reference'}</Chip>
        <Chip tone={data.decision === 'offer' ? 'info' : undefined}>
          {data.decision}
        </Chip>
        {data.candidate_response ? (
          <Chip tone={data.candidate_response === 'accepted' ? 'success' : 'warning'}>
            {data.candidate_response}
            {data.responded_at
              && ` ${new Date(data.responded_at).toLocaleString()}`}
          </Chip>
        ) : <Chip tone="warning">no answer yet</Chip>}
      </div>

      {/* The check nothing else in the app performs. */}
      {live && (
        <Banner
          tone={data.letter_matches_signed ? 'success' : 'danger'}
          title={data.letter_matches_signed
            ? 'The letter on file is the letter that was signed'
            : 'The letter on file has been changed since it was signed'}>
          {data.integrity_note}
        </Banner>
      )}

      {!live ? (
        <Banner tone="info" title="Not signed">
          This offer has not been signed on the candidate's link. If a
          response is shown above, it came through the older one-click
          route, which records the answer but no signature, no declaration
          and no policy.
        </Banner>
      ) : (
        <>
          <Label>What was signed</Label>
          <div style={{
            border: `1px solid ${color.border}`, borderRadius: 8,
            padding: '11px 13px', marginBottom: space(2), background: '#fff',
          }}>
            <Pair k="Response" v={live.response} />
            <Pair k="Typed name (the signature)" v={live.typed_name} />
            <Pair k="Signed at"
              v={live.signed_at ? new Date(live.signed_at).toLocaleString() : '—'} />
            <Pair k="Drawn signature"
              v={live.has_drawn_signature
                ? 'yes — supporting evidence only; the typed name is what binds'
                : 'none'} />
            <Pair k="Their note" v={live.response_note || '—'} />
            <Pair k="From" v={[live.signed_ip, live.user_agent]
              .filter(Boolean).join(' · ') || 'not recorded'} />
            {(live.signed_lat || live.signed_lng) && (
              <Pair k="Location given by the device"
                v={`${live.signed_lat}, ${live.signed_lng}`
                  + (live.signed_gps_status ? ` (${live.signed_gps_status})` : '')} />
            )}
            <div style={{ marginTop: 9 }}>
              <Label>The declaration they agreed to, as it stood that day</Label>
              <div style={{
                whiteSpace: 'pre-wrap', fontSize: 13, lineHeight: 1.6,
                background: '#F8FAFC', border: `1px solid ${color.border}`,
                borderRadius: 7, padding: '9px 11px', color: '#0F172A',
              }}>
                {live.declaration}
              </div>
            </div>
          </div>

          <Label>The policy they were shown</Label>
          {live.policies_shown === 0 ? (
            <Banner tone="warning" title="No policy was shown">
              No company policy was active when this offer was signed, so
              none was put in front of them. They accepted the letter alone.
              That is recorded on the acceptance itself and is not something
              this screen is inferring.
            </Banner>
          ) : (
            <>
              <div style={{ fontSize: 13, color: color.textSecondary, marginBottom: 6 }}>
                {live.policies_read} of {live.policies_shown} confirmed read
                {' · '}{formatSeconds(live.policy_seconds_on_screen)} on screen in all
              </div>
              <DataTable
                cols={[
                  { key: 'code', label: 'Policy' },
                  { key: 'ver', label: 'Version' },
                  { key: 'opens', label: 'Opened', align: 'right' },
                  { key: 'secs', label: 'On screen', align: 'right' },
                  { key: 'conf', label: 'Confirmed read' },
                ]}
                rows={data.policy_reads || []}
                empty="No policy was opened on the candidate's link."
                render={(r, c) => {
                  if (c.key === 'code') {
                    return (
                      <span>
                        <strong>{r.policy_code}</strong>
                        <div style={{ fontSize: 12, color: color.textSecondary }}>
                          {r.policy_title}
                        </div>
                      </span>
                    );
                  }
                  if (c.key === 'ver') return r.policy_version ?? '—';
                  if (c.key === 'opens') return r.opens ?? 0;
                  if (c.key === 'secs') return formatSeconds(r.seconds_on_screen);
                  return r.confirmed_at
                    ? <Chip tone="success">{new Date(r.confirmed_at).toLocaleString()}</Chip>
                    : <Chip tone="warning">not confirmed</Chip>;
                }} />
            </>
          )}

          <div style={{
            fontSize: 12.5, color: color.textSecondary, margin: `${space(1)}px 0 ${space(2)}px`,
          }}>
            {data.timing_note}
          </div>

          <Label>The letter, and the scan</Label>
          <div style={{
            border: `1px solid ${color.border}`, borderRadius: 8,
            padding: '11px 13px', marginBottom: space(2), background: '#fff',
          }}>
            <Pair k="First opened"
              v={data.letter_first_opened_at
                ? new Date(data.letter_first_opened_at).toLocaleString()
                : 'never opened'} />
            <Pair k="Times opened" v={data.letter_opened_count ?? 0} />
            <Pair k="Read on screen before signing"
              v={formatSeconds(live.letter_seconds_on_screen)} />
            {live.has_scan ? (
              <>
                <Pair k="Hand-signed copy"
                  v={`${live.scan_filename} · ${Math.round(
                    (live.scan_size_bytes || 0) / 1024)} KB`} />
                <div style={{ marginTop: 8 }}>
                  <Btn size="sm" variant="secondary" disabled={downloading}
                    onClick={async () => {
                      setDownloading(true);
                      try {
                        await openAuthed(
                          `/api/recruitment/acceptances/${live.id}/signed-copy`,
                          { filename: live.scan_filename });
                        setError('');
                      } catch (e) {
                        setError(e.message);
                      } finally {
                        setDownloading(false);
                      }
                    }}>
                    {downloading ? 'Fetching...' : 'Download the signed copy'}
                  </Btn>
                </div>
              </>
            ) : (
              <Pair k="Hand-signed copy"
                v="none uploaded — not required; the typed signature accepted the offer" />
            )}
          </div>
        </>
      )}

      {superseded.length > 0 && (
        <>
          <Label>Earlier versions of this record</Label>
          <div style={{ fontSize: 13, color: color.textSecondary, marginBottom: 6 }}>
            This table is append-only. A scan added after signing, or any
            later correction, is a new row that supersedes the one before
            it &mdash; so what the record said at each point stays
            answerable.
          </div>
          {superseded.map((h) => (
            <div key={h.id} style={{
              border: `1px solid ${color.border}`, borderRadius: 8,
              padding: '9px 11px', marginBottom: 6, fontSize: 13,
              background: '#F8FAFC',
            }}>
              <strong>{h.response}</strong> as {h.typed_name}
              {h.signed_at && ` · ${new Date(h.signed_at).toLocaleString()}`}
              {h.has_scan ? ' · with a scan' : ' · no scan'}
              {h.letter_digest && (
                <div style={{ fontSize: 11.5, color: color.textMuted, fontFamily: 'ui-monospace, Menlo, Consolas, monospace' }}>
                  letter {h.letter_digest.slice(0, 16)}...
                </div>
              )}
            </div>
          ))}
        </>
      )}

      <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: space(2) }}>
        <Btn onClick={onClose}>Close</Btn>
      </div>
    </Modal>
  );
}

function Pair({ k, v }) {
  return (
    <div style={{
      display: 'flex', gap: 10, padding: '4px 0', fontSize: 13.5,
      flexWrap: 'wrap',
    }}>
      <span style={{ color: color.textSecondary, minWidth: 210 }}>{k}</span>
      <span style={{ color: '#0F172A', flex: '1 1 200px', minWidth: 0 }}>{v}</span>
    </div>
  );
}

/* ------------------------------------------------------------------ *
 * Local furniture. Deliberately not imported from Recruitment.js: that
 * file imports this one, and a cycle between them would be resolved
 * differently by the dev server and the production build.
 * ------------------------------------------------------------------ */

function Modal({ title, children, onClose, wide }) {
  return (
    <div
      onClick={onClose}
      style={{
        position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.55)',
        display: 'flex', alignItems: 'flex-start', justifyContent: 'center',
        padding: space(3), zIndex: 1200, overflowY: 'auto',
      }}>
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: '#fff', borderRadius: 12, padding: space(3),
          width: '100%', maxWidth: wide ? 920 : 560,
          boxShadow: '0 20px 50px rgba(15,23,42,0.28)',
        }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: space(2) }}>
          <h3 style={{ margin: 0, fontSize: 17, color: '#1B2170', flex: 1 }}>
            {title}
          </h3>
          <Btn size="sm" variant="ghost" onClick={onClose}>Close</Btn>
        </div>
        {children}
      </div>
    </div>
  );
}

function Label({ children }) {
  return (
    <div style={{
      fontSize: 11.5, textTransform: 'uppercase', letterSpacing: '0.05em',
      color: color.textSecondary, fontWeight: 700, marginBottom: 4,
    }}>
      {children}
    </div>
  );
}

const textInput = {
  width: '100%', boxSizing: 'border-box', padding: '9px 11px',
  border: `1px solid ${color.border}`, borderRadius: 8, fontSize: 13.5,
  fontFamily: 'inherit', background: '#fff', color: '#0F172A',
};

const select = { ...textInput, width: 'auto' };
