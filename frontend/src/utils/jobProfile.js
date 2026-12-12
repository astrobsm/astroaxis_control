/**
 * Filling the "Advertise a position" form from a standard profile, without
 * throwing away what a person has written.
 *
 * THE PROBLEM THIS SOLVES
 * -----------------------
 * Choosing a staff category loads a draft advert. The obvious implementation
 * overwrites every field, which is fine the first time and destructive the
 * second: somebody picks "Marketing officer", spends ten minutes editing the
 * summary, notices they meant "Sales representative", changes the category —
 * and loses the ten minutes.
 *
 * The rule here is narrower. A field is replaced only if it is empty, or if
 * it still holds exactly what the PREVIOUS profile put there. Anything else
 * is treated as a person's own words and left alone. That makes changing the
 * category safe: untouched wording refreshes, edited wording survives.
 *
 * Kept in its own file, with no imports, because it is the part of the
 * feature most worth testing and least worth reaching through a component to
 * reach.
 */

// The text fields a profile fills.
export const PROFILE_FIELDS = ['title', 'department', 'reports_to',
  'employment_type', 'summary', 'responsibilities', 'requirements'];

// The screening thresholds a profile fills. `salary_ceiling` is deliberately
// absent: no profile carries a pay figure, so nothing should ever fill one.
export const PROFILE_CRITERIA = ['min_qualification', 'min_years',
  'licence_required', 'keywords'];

function isBlank(value) {
  if (value === undefined || value === null || value === '') return true;
  return Array.isArray(value) && value.length === 0;
}

function same(a, b) {
  if (a === b) return true;
  if (Array.isArray(a) || Array.isArray(b)) {
    return JSON.stringify(a) === JSON.stringify(b);
  }
  return false;
}

/**
 * @param form    the form as it stands
 * @param draft   the profile just fetched (null clears nothing)
 * @param applied the profile applied last time, or null on the first fill
 * @returns a new form object; `form` is not modified
 */
export function mergeProfile(form, draft, applied) {
  const current = form || {};
  if (!draft) return { ...current };

  const was = applied || {};
  const next = { ...current };

  PROFILE_FIELDS.forEach((field) => {
    const mine = current[field];
    if (isBlank(mine) || same(mine, was[field])) {
      next[field] = draft[field] === undefined ? '' : draft[field];
    }
  });

  const currentCriteria = current.screen_criteria || {};
  const wasCriteria = was.screen_criteria || {};
  const draftCriteria = draft.screen_criteria || {};
  const nextCriteria = { ...currentCriteria };

  PROFILE_CRITERIA.forEach((field) => {
    const mine = currentCriteria[field];
    // `false` is a real answer to "is a licence required", not a blank one,
    // so it only yields to the draft when it matches the previous profile.
    const blank = mine === undefined || mine === null || mine === ''
      || (Array.isArray(mine) && mine.length === 0);
    if (blank || same(mine, wasCriteria[field])) {
      const incoming = draftCriteria[field];
      nextCriteria[field] = Array.isArray(incoming) ? [...incoming] : incoming;
    }
  });

  next.screen_criteria = nextCriteria;
  return next;
}
