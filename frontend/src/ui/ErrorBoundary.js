import React from 'react';
import { color, font, radius, space } from './theme';

/**
 * The screen that stands in for a module that threw.
 *
 * WHY THIS EXISTS
 * ---------------
 * React unmounts the whole root when a render throws. Without a boundary
 * anywhere above it, one bad field in one tab does not spoil that field --
 * it removes the entire ERP and leaves a white page, with nothing on the
 * screen and nothing in any server log to say what happened. That is exactly
 * how the Recruitment tab failed: a payload arrived as an object where a
 * list was expected, `.map` threw, and the whole application went blank.
 *
 * A boundary turns that into a panel. The header, the sidebar and every
 * other module keep working, so the person can go somewhere else and carry
 * on rather than guessing whether the system is down.
 *
 * WHAT IT DELIBERATELY DOES NOT DO
 * --------------------------------
 * It sends nothing anywhere. The detail is put on the screen for somebody to
 * read out or screenshot, and written to the browser console, and that is
 * all -- an error on this system can carry a staff name, a candidate's
 * details or a customer's order on it, and none of that should leave the
 * device because a component threw.
 *
 * It also does not retry by itself. A render that threw once usually throws
 * again on the same data, and a boundary that remounts in a loop burns the
 * battery and hides the fault. Trying again is the person's decision.
 */

// A deploy replaces the hashed chunk files. A tab that was open across one,
// or a service worker holding the old index, then asks for a chunk that is
// no longer on the server. It looks like a crash and is cured by reloading,
// so it is worth telling apart from a real fault in the code.
const STALE_BUILD = /loading chunk|loading css chunk|importing a module script failed|dynamically imported module|failed to fetch dynamically imported/i;

function isStaleBuild(error) {
  if (!error) return false;
  const name = error.name || '';
  const message = error.message || '';
  return name === 'ChunkLoadError' || STALE_BUILD.test(message);
}

const wrap = {
  margin: space(3),
  padding: space(3),
  background: color.card,
  border: `1px solid ${color.border}`,
  borderLeft: `4px solid ${color.danger}`,
  borderRadius: radius.lg,
  fontFamily: font.family,
  color: color.text,
  maxWidth: 760,
};

const button = (primary) => ({
  padding: '8px 14px',
  borderRadius: radius.sm,
  border: primary ? 'none' : `1px solid ${color.borderStrong}`,
  background: primary ? color.medical : color.card,
  color: primary ? '#FFFFFF' : color.text,
  fontFamily: font.family,
  fontSize: 13.5,
  fontWeight: 600,
  cursor: 'pointer',
});

export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null, info: null, resetKey: props.resetKey, open: false };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  static getDerivedStateFromProps(props, state) {
    if (props.resetKey === state.resetKey) return null;
    // The caller says the view changed -- the person navigated away from
    // whatever broke. Clear the panel, so leaving a broken screen and
    // coming back is a way out and a reload is not the only one.
    return { error: null, info: null, resetKey: props.resetKey, open: false };
  }

  componentDidCatch(error, info) {
    this.setState({ info });
    // Kept to the console on purpose: see the note above about not sending
    // anything off the device.
    // eslint-disable-next-line no-console
    console.error(`[${this.props.label || 'app'}] render failed`, error, info);
  }

  render() {
    const { error, info, open } = this.state;
    if (!error) return this.props.children;

    const stale = isStaleBuild(error);
    const where = this.props.label ? `"${this.props.label}"` : 'This screen';

    return (
      <div style={wrap} role="alert">
        <div style={{ fontSize: 16, fontWeight: 700, marginBottom: space(1) }}>
          {stale ? 'This page is out of date' : `${where} could not be displayed`}
        </div>

        <div style={{ fontSize: 13.5, lineHeight: 1.6, color: color.textSecondary }}>
          {stale ? (
            <>
              The application was updated while this tab was open, so part of
              it is no longer on the server. Reloading fetches the new
              version. Nothing you have saved is affected.
            </>
          ) : (
            <>
              Something in this screen failed while it was being drawn, so it
              has been replaced rather than left half-finished. The rest of
              the system is unaffected &mdash; the menu still works, and other
              modules can be opened normally.
              <br /><br />
              <strong>Nothing was saved or changed by this.</strong> If you
              were part-way through entering something, it has not been
              recorded and will need to be entered again.
            </>
          )}
        </div>

        <div style={{ display: 'flex', gap: 8, marginTop: space(2), flexWrap: 'wrap' }}>
          <button type="button" style={button(true)}
            onClick={() => window.location.reload()}>
            Reload the page
          </button>
          {!stale && (
            <button type="button" style={button(false)}
              onClick={() => this.setState({ error: null, info: null, open: false })}>
              Try this screen again
            </button>
          )}
          {!stale && (
            <button type="button" style={button(false)}
              onClick={() => this.setState((s) => ({ open: !s.open }))}>
              {open ? 'Hide the detail' : 'Show the detail'}
            </button>
          )}
        </div>

        {open && !stale && (
          <div style={{ marginTop: space(2) }}>
            <div style={{ fontSize: 12.5, color: color.textSecondary, marginBottom: 6 }}>
              Read this out, or send a screenshot of it, when reporting the
              fault. It names the code that failed, not your data.
            </div>
            <pre style={{
              margin: 0, padding: space(1.5), background: color.bg,
              border: `1px solid ${color.border}`, borderRadius: radius.sm,
              fontFamily: font.mono, fontSize: 11.5, lineHeight: 1.5,
              color: color.text, whiteSpace: 'pre-wrap', wordBreak: 'break-word',
              maxHeight: 260, overflow: 'auto',
            }}>
              {`${error.name || 'Error'}: ${error.message || String(error)}`}
              {info && info.componentStack ? info.componentStack : ''}
            </pre>
          </div>
        )}
      </div>
    );
  }
}
