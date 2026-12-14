import { parseQuestions, forImport, SAMPLE } from './questionMarkdown';

/**
 * The parser decides what a paste MEANS, and a wrong answer key is the
 * worst thing it can produce: it marks a correct candidate wrong and
 * nothing on any screen says so. So the tests here lean hardest on the
 * answer key -- found, found once, and never guessed.
 */

const one = (md) => {
  const out = parseQuestions(md);
  expect(out.errors).toEqual([]);
  expect(out.questions).toHaveLength(1);
  return out.questions[0];
};

const failure = (md) => {
  const out = parseQuestions(md);
  expect(out.questions).toEqual([]);
  expect(out.errors).toHaveLength(1);
  return out.errors[0];
};

describe('multiple choice', () => {
  test('a starred option is the answer key', () => {
    const q = one(`1. What does FIFO mean?
   A) Fastest in, first out
  *B) First in, first out
   C) Full inventory`);
    expect(q.kind).toBe('mcq');
    expect(q.prompt).toBe('What does FIFO mean?');
    expect(q.correct_option).toBe('B');
    expect(q.options).toEqual([
      { key: 'A', text: 'Fastest in, first out' },
      { key: 'B', text: 'First in, first out' },
      { key: 'C', text: 'Full inventory' },
    ]);
    expect(q.max_marks).toBe(1);
  });

  test('an Answer line is the answer key too', () => {
    const q = one(`1. Which document comes with a delivery?
   A) A receipt
   B) A waybill
   Answer: B`);
    expect(q.correct_option).toBe('B');
  });

  test('a star and an Answer line that agree are fine', () => {
    const q = one(`1. Pick one of these two.
   A) no
  *B) yes
   Answer: B`);
    expect(q.correct_option).toBe('B');
  });

  test('a star and an Answer line that disagree are refused, not guessed', () => {
    const bad = failure(`1. Pick one of these two.
  *A) no
   B) yes
   Answer: B`);
    expect(bad.error).toMatch(/star is on A but the Answer line says B/);
  });

  test('no answer key at all is refused', () => {
    const bad = failure(`1. Pick one of these two.
   A) no
   B) yes`);
    expect(bad.error).toMatch(/No correct answer is marked/);
  });

  test('two starred options are refused', () => {
    const bad = failure(`1. Pick one of these two.
  *A) no
  *B) yes`);
    expect(bad.error).toMatch(/2 options are starred/);
  });

  test('an answer key naming an option that is not there is refused', () => {
    const bad = failure(`1. Pick one of these two.
   A) no
   B) yes
   Answer: D`);
    expect(bad.error).toMatch(/no option D/);
  });

  test('one option is not a choice', () => {
    const bad = failure(`1. Is this a question?
  *A) yes`);
    expect(bad.error).toMatch(/at least two options/);
  });

  test('an empty option is refused and names its own line', () => {
    const bad = failure(`1. Pick one of these.
  *A) yes
   B)
   C) maybe`);
    expect(bad.error).toMatch(/Option B has no text/);
    expect(bad.line).toBe(3);
  });

  test('two options with the same letter are refused', () => {
    const bad = failure(`1. Pick one.
  *A) yes
   A) also yes
   B) no`);
    expect(bad.error).toMatch(/both lettered A/);
  });

  test('a marking scheme on a multiple-choice question is refused', () => {
    // It would never be read, so leaving it would be a lie on the screen.
    const bad = failure(`1. [mcq] Pick one.
  *A) yes
   B) no
   Scheme:
   give them the mark if they say yes`);
    expect(bad.error).toMatch(/would never be read/);
  });

  test('marks can be set on a multiple-choice question', () => {
    const q = one(`1. [2 marks] Pick one.
  *A) yes
   B) no`);
    expect(q.max_marks).toBe(2);
  });

  test('a prompt running onto a line that starts with a letter is not an option', () => {
    // "A delivery arrives..." used to become option A holding "delivery
    // arrives...", which puts a word of the question into the answer list
    // and leaves the question itself truncated. Nothing on screen said so.
    const q = one(`1. Pick the right action.
   A delivery arrives with a torn seal.
  *A) quarantine it
   B) accept it`);
    expect(q.prompt).toBe(
      'Pick the right action. A delivery arrives with a torn seal.');
    expect(q.options.map((o) => o.key)).toEqual(['A', 'B']);
    expect(q.options[0].text).toBe('quarantine it');
  });

  test('"e.g." in a prompt is not an option either', () => {
    const q = one(`1. Name the document that must arrive with a delivery.
   e.g. the one the driver hands over.
  *A) waybill
   B) receipt`);
    expect(q.options.map((o) => o.key)).toEqual(['A', 'B']);
    expect(q.prompt).toMatch(/e\.g\. the one the driver hands over\.$/);
  });

  test('an option written A: is accepted', () => {
    const q = one(`1. Pick one.
   A: no
  *B: yes`);
    expect(q.correct_option).toBe('B');
  });

  test('options may be written A. or (A) as well as A)', () => {
    const q = one(`1. Pick one.
   A. no
  *(B) yes`);
    expect(q.correct_option).toBe('B');
    expect(q.options.map((o) => o.key)).toEqual(['A', 'B']);
  });
});

describe('essays', () => {
  test('a scheme and a mark make an essay', () => {
    const q = one(`1. [essay 10] Describe how you receive a delivery.
   Scheme:
   0-3 nothing checked
   4-7 waybill and count
   8-10 waybill, count, batch, expiry`);
    expect(q.kind).toBe('essay');
    expect(q.max_marks).toBe(10);
    expect(q.marking_guide).toBe(
      '0-3 nothing checked\n4-7 waybill and count\n8-10 waybill, count, batch, expiry');
    expect(q.options).toBeUndefined();
    expect(q.correct_option).toBeUndefined();
  });

  test('a scheme line beginning with digits is scheme text, not a new question', () => {
    // "8-10 waybill..." looks exactly like question 8. Getting this wrong
    // would silently split one essay into several broken questions.
    const out = parseQuestions(`1. [essay 10] Describe it.
   Scheme:
   0-3 no
   4-7 some
   8-10 all of it`);
    expect(out.errors).toEqual([]);
    expect(out.questions).toHaveLength(1);
    expect(out.questions[0].marking_guide).toContain('8-10 all of it');
  });

  test('a model answer is kept separately from the scheme', () => {
    const q = one(`1. [essay 5] Why does batch tracing matter?
   Scheme:
   up to 5 for naming recall
   Model answer:
   A strong answer mentions a recall by batch rather than by product.`);
    expect(q.marking_guide).toBe('up to 5 for naming recall');
    expect(q.model_answer).toBe(
      'A strong answer mentions a recall by batch rather than by product.');
  });

  test('an essay with no scheme is refused', () => {
    const bad = failure('1. [essay 10] Describe how you receive a delivery.');
    expect(bad.error).toMatch(/needs a marking scheme/);
  });

  test('an essay with no marks is refused', () => {
    const bad = failure(`1. [essay] Describe it.
   Scheme:
   up to 10 for a full answer`);
    expect(bad.error).toMatch(/what this essay is worth/);
  });

  test('an essay with options is refused', () => {
    const bad = failure(`1. [essay 10] Describe it.
   A) one way
   B) another
   Scheme:
   marks for either`);
    expect(bad.error).toMatch(/An essay has no options/);
  });

  test('a scheme with no tag is still an essay, but needs its marks', () => {
    const bad = failure(`1. Describe how you receive a delivery.
   Scheme:
   0-3 nothing checked`);
    expect(bad.error).toMatch(/what this essay is worth/);
  });

  test('Marking scheme: and Guide: are accepted spellings', () => {
    const q = one(`1. [essay 4] Explain it.
   Marking scheme:
   four marks for a full answer`);
    expect(q.marking_guide).toBe('four marks for a full answer');
  });
});

describe('what is neither', () => {
  test('a bare prompt with nothing under it is refused', () => {
    const bad = failure('1. What is your greatest weakness?');
    expect(bad.error).toMatch(/This is neither/);
  });

  test('options plus a scheme with no tag is refused rather than guessed', () => {
    const bad = failure(`1. Pick one, and explain.
  *A) yes
   B) no
   Scheme:
   a mark for the explanation`);
    expect(bad.error).toMatch(/could be either/);
  });

  test('a prompt too short to be a question is refused', () => {
    const bad = failure(`1. Why?
  *A) yes
   B) no`);
    expect(bad.error).toMatch(/too short/);
  });
});

describe('the paper as a whole', () => {
  test('a competency heading applies until the next one', () => {
    const out = parseQuestions(`## Stock control

1. Pick one.
  *A) yes
   B) no

2. Pick another.
  *A) yes
   B) no

## Judgement

3. Pick a third.
  *A) yes
   B) no`);
    expect(out.errors).toEqual([]);
    expect(out.questions.map((q) => q.competency)).toEqual([
      'Stock control', 'Stock control', 'Judgement']);
  });

  test('prose before the first question is not an error', () => {
    const out = parseQuestions(`Store keeper written test
Draft, December.

1. Pick one.
  *A) yes
   B) no`);
    expect(out.errors).toEqual([]);
    expect(out.questions).toHaveLength(1);
  });

  test('a prompt running over several lines is joined', () => {
    const q = one(`1. A delivery arrives with the right quantity but one
   carton has a torn seal. What do you do?
  *A) quarantine it
   B) accept it`);
    expect(q.prompt).toBe(
      'A delivery arrives with the right quantity but one carton has a '
      + 'torn seal. What do you do?');
  });

  test('a repeated question number is refused', () => {
    const out = parseQuestions(`1. Pick one.
  *A) yes
   B) no

1. Pick another.
  *A) yes
   B) no`);
    expect(out.questions).toHaveLength(1);
    expect(out.errors[0].error).toMatch(/used twice/);
  });

  test('good questions survive a bad one, and both are reported', () => {
    // The author is mid-paste. Showing nothing until it is perfect is
    // useless; the import is what refuses a paper with any error in it.
    const out = parseQuestions(`1. Pick one.
  *A) yes
   B) no

2. Pick with no key.
   A) yes
   B) no

3. [essay 5] Explain.
   Scheme:
   five for a full answer`);
    expect(out.questions.map((q) => q._number)).toEqual([1, 3]);
    expect(out.errors).toHaveLength(1);
    expect(out.errors[0].number).toBe(2);
    expect(out.errors[0].line).toBe(5);
  });

  test('counts and total marks are reported', () => {
    const out = parseQuestions(`1. [2 marks] Pick one.
  *A) yes
   B) no

2. [essay 10] Explain.
   Scheme:
   ten for a full answer`);
    expect(out.counts).toEqual({ mcq: 1, essay: 1 });
    expect(out.totalMarks).toBe(12);
  });

  test('empty input gives nothing and complains about nothing', () => {
    expect(parseQuestions('')).toEqual(
      { questions: [], errors: [], counts: {}, totalMarks: 0 });
    expect(parseQuestions(null).questions).toEqual([]);
    expect(parseQuestions(undefined).questions).toEqual([]);
  });

  test('Q1. and 1) open a question as well as 1.', () => {
    const out = parseQuestions(`Q1. Pick one.
  *A) yes
   B) no

2) Pick another.
  *A) yes
   B) no`);
    expect(out.errors).toEqual([]);
    expect(out.questions).toHaveLength(2);
  });

  test('windows line endings parse the same as unix ones', () => {
    const unix = '1. Pick one.\n  *A) yes\n   B) no';
    const windows = unix.replace(/\n/g, '\r\n');
    expect(parseQuestions(windows).questions)
      .toEqual(parseQuestions(unix).questions);
  });
});

describe('what goes to the server', () => {
  test('bookkeeping fields are stripped', () => {
    const { questions } = parseQuestions(`1. Pick one.
  *A) yes
   B) no`);
    const payload = forImport(questions);
    expect(Object.keys(payload[0]).sort()).toEqual(
      ['correct_option', 'kind', 'max_marks', 'options', 'prompt']);
    expect(payload[0]._number).toBeUndefined();
  });

  test('undefined fields are dropped rather than sent as null', () => {
    const { questions } = parseQuestions(`1. [essay 5] Explain.
   Scheme:
   five marks`);
    const payload = forImport(questions);
    expect('model_answer' in payload[0]).toBe(false);
    expect('competency' in payload[0]).toBe(false);
  });

  test('forImport copes with nothing', () => {
    expect(forImport()).toEqual([]);
    expect(forImport([])).toEqual([]);
  });
});

describe('the worked example shown in the editor', () => {
  test('it parses with no errors', () => {
    const out = parseQuestions(SAMPLE);
    expect(out.errors).toEqual([]);
    expect(out.counts).toEqual({ mcq: 2, essay: 1 });
    expect(out.totalMarks).toBe(12);
  });

  test('it demonstrates both answer-key styles and both competencies', () => {
    const out = parseQuestions(SAMPLE);
    expect(out.questions[0].correct_option).toBe('B');
    expect(out.questions[1].correct_option).toBe('C');
    expect(out.questions[2].kind).toBe('essay');
    expect(out.questions.map((q) => q.competency)).toEqual([
      'Stock control', 'Stock control', 'Judgement']);
  });

  test('the sample essay keeps its multi-line scheme and model answer', () => {
    const essay = parseQuestions(SAMPLE).questions[2];
    expect(essay.marking_guide).toMatch(/^0-3/);
    expect(essay.marking_guide).toMatch(/signs the discrepancy$/);
    expect(essay.model_answer).toMatch(/cannot be traced later\.$/);
  });
});
