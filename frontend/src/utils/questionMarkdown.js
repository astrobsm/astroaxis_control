/**
 * Markdown in, questions out.
 *
 * WHY A PARSER AND NOT A FORM
 * ---------------------------
 * A twenty-question paper through a form is twenty dialogs. The people who
 * write these papers already have the questions written down somewhere --
 * in Word, in a WhatsApp message, in a notebook. Pasting is the fast path,
 * and a form is the slow one.
 *
 * WHY THE SYNTAX LIVES HERE AND THE RULES LIVE ON THE SERVER
 * ----------------------------------------------------------
 * This file decides what the text MEANS. `validate_question` in
 * hiring.py decides whether a question is usable -- two options minimum, a
 * correct key that exists, a marking scheme on every essay. Neither
 * duplicates the other: the browser can show a preview as you type with no
 * round trip, and a request built by hand still cannot get past the
 * server's rules by skipping this editor.
 *
 * WHY ERRORS CARRY LINE NUMBERS
 * -----------------------------
 * "Question 14 has no correct answer" in a 300-line paste is a hunt.
 * "Line 142" is not. Every problem this returns names the line it came
 * from, and the import refuses the whole paste if any block is broken --
 * half a paper looks like a paper, and somebody would publish it.
 *
 * THE SYNTAX
 * ----------
 *   ## Stock control            a competency, applied to every question
 *                               after it until the next ##
 *
 *   1. What does FIFO mean?     a question starts with a number and . or )
 *      A) First in, first out   options start with a letter and . or )
 *     *B) Fastest in first      an asterisk marks the correct option
 *      C) Full inventory
 *      Answer: B                an alternative to the asterisk. Both is
 *                               fine; the two disagreeing is an error,
 *                               because guessing which one the author
 *                               meant is how a wrong answer key ships
 *
 *   2. [essay 10] Describe how you receive a delivery.
 *      Scheme:                  everything after Scheme: is the marking
 *      0-3  waybill not checked scheme, up to Model answer: or the next
 *      4-7  waybill and count   question
 *      8-10 waybill, count, batch, expiry, signature
 *      Model answer:            optional, for the marker's eye only
 *      A good answer names ...
 *
 * Marks: [5 marks] on any question, or the number inside [essay 10].
 * A question with no marks given is worth 1 if multiple choice, and is an
 * error if an essay -- an essay worth the same as a tick-box would make a
 * paper almost all multiple choice however much is written.
 */

// A question opens with "1." / "1)" / "Q1." / "Q1)".
const QUESTION_LINE = /^\s{0,3}(?:Q\s*)?(\d{1,3})\s*[.)]\s*(.*)$/i;
// An option opens with "A)" / "A." / "A:" / "(A)", optionally starred as
// correct, and its text may be empty -- an author who typed the letter and
// no text has made a mistake worth REPORTING. The looser pattern this
// replaced required a space before the text, so "   B)" with nothing after
// it matched nothing at all and the option vanished from the paper
// silently: the candidate would have been shown A and C only.
//
// The separator after the letter is required, and so is whitespace or the
// end of the line after it. Without both, a prompt running onto a second
// line was read as an option: "A delivery arrives with..." became option A
// holding "delivery arrives with...", and "e.g. the waybill" became option
// E holding "g. the waybill".
const OPTION_LINE =
  /^\s*(\*?)\s*(?:\(\s*([A-Ha-h])\s*\)|([A-Ha-h])\s*[.):])(?:\s+(.*)|\s*)$/;
const COMPETENCY_LINE = /^\s*#{1,6}\s+(.*)$/;
const ANSWER_LINE = /^\s*(?:answer|correct)\s*[:=]\s*\(?\s*([A-Ha-h])\s*\)?\s*$/i;
const SCHEME_LINE = /^\s*(?:marking\s+)?(?:scheme|guide|marking\s+guide)\s*:\s*(.*)$/i;
const MODEL_LINE = /^\s*(?:model\s+answer|model|ideal\s+answer)\s*:\s*(.*)$/i;
// [essay], [essay 10], [10 marks], [essay, 10 marks] -- all mean the same
// two things in whichever order the author wrote them.
const TAG_BLOCK = /\[([^\]]*)\]/g;

function readTags(text) {
  let kind = null;
  let marks = null;
  let rest = text;
  const found = text.match(TAG_BLOCK) || [];
  found.forEach((raw) => {
    const inner = raw.slice(1, -1).toLowerCase();
    let used = false;
    if (/\bessay\b|\bwritten\b|\blong\b/.test(inner)) { kind = 'essay'; used = true; }
    if (/\bmcq\b|\bmultiple\b|\bchoice\b/.test(inner)) { kind = 'mcq'; used = true; }
    const n = inner.match(/(\d+(?:\.\d+)?)/);
    if (n && (/\bmark/.test(inner) || kind === 'essay' || /^\s*\d/.test(inner))) {
      marks = Number(n[1]);
      used = true;
    }
    if (used) rest = rest.replace(raw, ' ');
  });
  return { kind, marks, text: rest.replace(/\s+/g, ' ').trim() };
}

/**
 * Parse a paste into questions.
 *
 * Returns `{ questions, errors, counts, totalMarks }`. `errors` is never
 * merged into `questions`: a caller must be able to show both, because a
 * paste with one bad block is the normal case while somebody is typing and
 * showing nothing until it is perfect is useless.
 */
export function parseQuestions(markdown) {
  const lines = String(markdown == null ? '' : markdown).split(/\r?\n/);
  const blocks = [];
  let competency = null;
  let current = null;

  const close = () => { if (current) { blocks.push(current); current = null; } };

  lines.forEach((line, i) => {
    const lineNo = i + 1;
    const heading = line.match(COMPETENCY_LINE);
    if (heading) {
      close();
      competency = heading[1].trim() || null;
      return;
    }

    const opener = line.match(QUESTION_LINE);
    // A line like "8-10 waybill, count" inside a marking scheme also starts
    // with digits. Inside a scheme, text wins: a scheme is prose and may
    // say anything, so only a blank line or a new ## can end one.
    const insideScheme = current && current.reading === 'scheme';
    if (opener && !insideScheme) {
      close();
      current = {
        number: Number(opener[1]),
        line: lineNo,
        competency,
        promptLines: [opener[2]],
        options: [],
        answerKey: null,
        starred: [],
        schemeLines: [],
        modelLines: [],
        reading: 'prompt',
      };
      return;
    }

    if (!current) {
      // Prose before the first question: a title, a note to self, a blank.
      // Not an error -- the author is writing, not filling in a form.
      return;
    }

    const scheme = line.match(SCHEME_LINE);
    if (scheme) {
      current.reading = 'scheme';
      if (scheme[1].trim()) current.schemeLines.push(scheme[1].trim());
      return;
    }
    const model = line.match(MODEL_LINE);
    if (model) {
      current.reading = 'model';
      if (model[1].trim()) current.modelLines.push(model[1].trim());
      return;
    }
    const answer = line.match(ANSWER_LINE);
    if (answer && current.reading !== 'scheme' && current.reading !== 'model') {
      current.answerKey = answer[1].toUpperCase();
      return;
    }

    if (current.reading === 'scheme') {
      if (!line.trim()) { current.reading = 'after'; return; }
      current.schemeLines.push(line.trim());
      return;
    }
    if (current.reading === 'model') {
      if (!line.trim()) { current.reading = 'after'; return; }
      current.modelLines.push(line.trim());
      return;
    }

    const option = line.match(OPTION_LINE);
    if (option && current.reading !== 'after') {
      const key = (option[2] || option[3]).toUpperCase();
      if (option[1] === '*') current.starred.push(key);
      current.options.push({
        key, text: (option[4] || '').trim(), line: lineNo,
      });
      current.reading = 'options';
      return;
    }

    if (!line.trim()) {
      if (current.reading === 'options') current.reading = 'after';
      return;
    }
    if (current.reading === 'prompt') {
      current.promptLines.push(line.trim());
    }
    // Anything else after the options is ignored rather than guessed at.
  });
  close();

  const questions = [];
  const errors = [];
  const seenNumbers = new Set();

  blocks.forEach((b) => {
    const at = (msg, line) => errors.push({
      line: line || b.line, number: b.number, error: msg,
    });

    const tags = readTags(b.promptLines.join(' '));
    const prompt = tags.text;
    const scheme = b.schemeLines.join('\n').trim();
    const model = b.modelLines.join('\n').trim();
    const hasOptions = b.options.length > 0;

    // What kind of question is this? The tag wins; otherwise the shape of
    // what was written decides, and a block whose shape says both is an
    // error rather than a guess.
    let kind = tags.kind;
    if (!kind) {
      if (hasOptions && scheme) {
        at('This has options AND a marking scheme, so it could be either a '
           + 'multiple-choice question or an essay. Mark it [mcq] or '
           + '[essay 10].');
        return;
      }
      if (hasOptions) kind = 'mcq';
      else if (scheme) kind = 'essay';
      else {
        at('This is neither: no options, so it is not multiple choice, and '
           + 'no "Scheme:" line, so it cannot be marked as an essay.');
        return;
      }
    }

    if (!prompt || prompt.length < 5) {
      at('The question itself is missing or too short to be a question.');
      return;
    }
    if (seenNumbers.has(b.number)) {
      at(`Question number ${b.number} is used twice. Renumber, or the `
         + 'paper will read as though a question is missing.');
      return;
    }
    seenNumbers.add(b.number);

    if (kind === 'mcq') {
      if (b.options.length < 2) {
        at('A multiple-choice question needs at least two options, each on '
           + 'its own line starting "A)", "B)" and so on.');
        return;
      }
      const keys = b.options.map((o) => o.key);
      const duplicate = keys.find((k, i) => keys.indexOf(k) !== i);
      if (duplicate) {
        at(`Two options are both lettered ${duplicate}.`);
        return;
      }
      const blank = b.options.find((o) => !o.text);
      if (blank) {
        at(`Option ${blank.key} has no text. An empty option is one a `
           + 'candidate cannot choose between.', blank.line);
        return;
      }
      if (b.starred.length > 1) {
        at(`${b.starred.length} options are starred as correct. A `
           + 'multiple-choice question scored here has exactly one right '
           + 'answer.');
        return;
      }
      const starred = b.starred[0] || null;
      if (starred && b.answerKey && starred !== b.answerKey) {
        at(`The star is on ${starred} but the Answer line says `
           + `${b.answerKey}. Which one is right? Guessing is how a wrong `
           + 'answer key ships.');
        return;
      }
      const correct = starred || b.answerKey;
      if (!correct) {
        at('No correct answer is marked. Put a * before the right option, '
           + 'or add a line "Answer: B". A question with no answer key '
           + 'cannot be scored.');
        return;
      }
      if (!keys.includes(correct)) {
        at(`The answer is given as ${correct}, but there is no option `
           + `${correct}.`);
        return;
      }
      if (scheme) {
        at('A multiple-choice question is scored against its correct '
           + 'option, so a marking scheme on it would never be read. '
           + 'Remove it, or make this an [essay].');
        return;
      }
      questions.push({
        kind: 'mcq',
        prompt,
        competency: b.competency || undefined,
        options: b.options.map((o) => ({ key: o.key, text: o.text })),
        correct_option: correct,
        max_marks: tags.marks == null ? 1 : tags.marks,
        _number: b.number,
        _line: b.line,
      });
      return;
    }

    // Essay.
    if (hasOptions) {
      at('An essay has no options. If it has a single right answer, it is '
         + 'a multiple-choice question.');
      return;
    }
    if (!scheme) {
      at('An essay needs a marking scheme. Add a "Scheme:" line and say '
         + 'what earns what. Without it two markers will award different '
         + 'marks for the same answer and neither will be wrong.');
      return;
    }
    if (tags.marks == null) {
      at('Say what this essay is worth, as [essay 10]. An essay carrying '
         + 'the same as a tick-box would make the paper almost all '
         + 'multiple choice however much is written.');
      return;
    }
    if (!(tags.marks > 0) || tags.marks > 100) {
      at(`${tags.marks} is not a sensible number of marks for one `
         + 'question.');
      return;
    }
    questions.push({
      kind: 'essay',
      prompt,
      competency: b.competency || undefined,
      marking_guide: scheme,
      model_answer: model || undefined,
      max_marks: tags.marks,
      _number: b.number,
      _line: b.line,
    });
  });

  const counts = questions.reduce((acc, q) => {
    acc[q.kind] = (acc[q.kind] || 0) + 1;
    return acc;
  }, {});
  const totalMarks = questions.reduce((n, q) => n + (q.max_marks || 0), 0);

  return { questions, errors, counts, totalMarks };
}

/** What goes to the server: our private bookkeeping fields stripped. */
export function forImport(questions) {
  return (questions || []).map((q) => {
    const out = {};
    Object.keys(q).forEach((k) => {
      if (k.charAt(0) !== '_' && q[k] !== undefined) out[k] = q[k];
    });
    return out;
  });
}

/** A worked example, shown in the editor rather than described. */
export const SAMPLE = `## Stock control

1. In stores, FIFO means:
   A) Fastest in, first out
  *B) First in, first out
   C) Full inventory, full order
   D) Fixed intake, fixed output

2. Which document must arrive with a delivery of raw material?
   A) A receipt
   B) A purchase order
   C) A waybill
   D) A certificate of incorporation
   Answer: C

## Judgement

3. [essay 10] A delivery arrives with the right quantity but one carton
   has a torn seal and no batch number. Describe what you do, and why.
   Scheme:
   0-3   accepts the carton, or rejects the whole delivery with no reason
   4-6   quarantines the carton and tells a supervisor
   7-8   quarantines, records it, and does not enter it into stock
   9-10  all of that, names the batch record as the reason, and says who
         signs the discrepancy
   Model answer:
   A strong answer separates the good cartons from the doubtful one rather
   than treating the delivery as one unit, and knows that stock without a
   batch number cannot be traced later.
`;
