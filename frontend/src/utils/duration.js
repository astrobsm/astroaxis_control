/**
 * Seconds, as a person would say them.
 *
 * Shared by the candidate's offer page and the office's acceptance record,
 * because the two screens show the SAME figure and a reader compares them.
 * Two formatters that rounded differently would produce "1m 35s" on one
 * screen and "2m" on the other for one number, and somebody would
 * reasonably conclude the app was recording two different things.
 *
 * Never returns NaN. A missing figure is 0s, because "NaNs" on a screen is
 * read as a broken page and the real answer -- nothing was recorded -- is
 * a perfectly ordinary thing to say.
 */
export function formatSeconds(total) {
  const s = Math.max(0, Math.round(Number(total) || 0));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

export default formatSeconds;
