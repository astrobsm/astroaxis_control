import { mergeProfile } from './jobProfile';

/**
 * The behaviour under test is "fill the form, but never overwrite what a
 * person wrote". It is easy to get right once and lose on the next change,
 * because the destructive version looks identical on a first use.
 */

const MARKETING = {
  title: 'Marketing Officer',
  department: 'Sales & Marketing',
  reports_to: 'Sales Manager',
  employment_type: 'full_time',
  summary: 'The marketing officer builds demand.',
  responsibilities: 'Plan and run marketing activity.',
  requirements: 'HND or B.Sc in Marketing.',
  screen_criteria: {
    min_qualification: 'hnd',
    min_years: 2,
    licence_required: false,
    keywords: ['marketing', 'brand'],
  },
};

const DRIVER = {
  title: 'Driver / Logistics Assistant',
  department: 'Stores & Logistics',
  reports_to: 'Logistics Manager',
  employment_type: 'full_time',
  summary: 'The driver moves company goods.',
  responsibilities: 'Load, secure and deliver goods.',
  requirements: "A valid Nigerian driver's licence.",
  screen_criteria: {
    min_qualification: 'ssce',
    min_years: 3,
    licence_required: true,
    keywords: ['driver', 'logistics'],
  },
};

const EMPTY = { staff_category: '', positions: 1, location: 'Enugu' };

test('the first choice fills an empty form', () => {
  const out = mergeProfile(EMPTY, MARKETING, null);
  expect(out.title).toBe('Marketing Officer');
  expect(out.department).toBe('Sales & Marketing');
  expect(out.summary).toBe('The marketing officer builds demand.');
  expect(out.screen_criteria.min_qualification).toBe('hnd');
  expect(out.screen_criteria.keywords).toEqual(['marketing', 'brand']);
});

test('fields the person has not touched refresh when the category changes', () => {
  const first = mergeProfile(EMPTY, MARKETING, null);
  const second = mergeProfile(first, DRIVER, MARKETING);

  expect(second.title).toBe('Driver / Logistics Assistant');
  expect(second.department).toBe('Stores & Logistics');
  expect(second.requirements).toBe("A valid Nigerian driver's licence.");
  expect(second.screen_criteria.min_years).toBe(3);
  expect(second.screen_criteria.licence_required).toBe(true);
});

test('what the person wrote survives a change of category', () => {
  // The whole reason this function exists: ten minutes of editing must not
  // be lost to correcting the category afterwards.
  const first = mergeProfile(EMPTY, MARKETING, null);
  const edited = {
    ...first,
    title: 'Senior Marketing Officer, South-East',
    summary: 'Our own wording, written by hand.',
  };

  const second = mergeProfile(edited, DRIVER, MARKETING);

  expect(second.title).toBe('Senior Marketing Officer, South-East');
  expect(second.summary).toBe('Our own wording, written by hand.');
  // Everything untouched still moved to the new category.
  expect(second.department).toBe('Stores & Logistics');
  expect(second.reports_to).toBe('Logistics Manager');
});

test('an edited threshold is kept, including one edited to false', () => {
  const first = mergeProfile(EMPTY, MARKETING, null);
  const edited = {
    ...first,
    screen_criteria: { ...first.screen_criteria, min_years: 7 },
  };

  const second = mergeProfile(edited, DRIVER, MARKETING);
  expect(second.screen_criteria.min_years).toBe(7);

  // Going the other way: the driver profile asks for a licence; somebody
  // who deliberately turns that off must not have it turned back on by a
  // later category change.
  const onDriver = mergeProfile(EMPTY, DRIVER, null);
  expect(onDriver.screen_criteria.licence_required).toBe(true);
  const turnedOff = {
    ...onDriver,
    screen_criteria: { ...onDriver.screen_criteria, licence_required: false },
  };
  const back = mergeProfile(turnedOff, DRIVER, DRIVER);
  expect(back.screen_criteria.licence_required).toBe(false);
});

test('a field the person cleared is refilled, because empty is not an edit', () => {
  const first = mergeProfile(EMPTY, MARKETING, null);
  const cleared = { ...first, department: '' };
  const second = mergeProfile(cleared, DRIVER, MARKETING);
  expect(second.department).toBe('Stores & Logistics');
});

test('it never mutates the form or the profile it was given', () => {
  const form = mergeProfile(EMPTY, MARKETING, null);
  const formBefore = JSON.stringify(form);
  const profileBefore = JSON.stringify(DRIVER);

  const out = mergeProfile(form, DRIVER, MARKETING);
  out.title = 'changed';
  out.screen_criteria.keywords.push('tampered');

  expect(JSON.stringify(form)).toBe(formBefore);
  expect(JSON.stringify(DRIVER)).toBe(profileBefore);
});

test('no profile is allowed to put a pay figure on the form', () => {
  // Pay is management's decision. If a salary_ceiling ever appeared in a
  // profile it would be loaded as a screening threshold and would score
  // down every applicant asking for more than a number nobody approved.
  const sneaky = {
    ...MARKETING,
    screen_criteria: { ...MARKETING.screen_criteria, salary_ceiling: 150000 },
  };
  const out = mergeProfile(EMPTY, sneaky, null);
  expect(out.screen_criteria.salary_ceiling).toBeUndefined();
});

test('a category with no profile leaves the form exactly as it was', () => {
  const form = mergeProfile(EMPTY, MARKETING, null);
  const out = mergeProfile(form, null, MARKETING);
  expect(out).toEqual(form);
});
