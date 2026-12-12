import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import ErrorBoundary from './ErrorBoundary';

/**
 * These tests exist because of a real failure, not a hypothetical one.
 *
 * The Recruitment tab received a payload shaped differently from what it
 * expected, called .map on an object, and the whole ERP went white: React
 * unmounts the root when a render throws, so the header, the sidebar and
 * every other module went with it. The person at the desk saw a blank page
 * and no message, and nothing reached any server log.
 *
 * What follows checks the three things that stop that happening again: the
 * panel appears instead of nothing, the rest of the page survives, and
 * there is a way out that is not "reload and hope".
 */

// A child that throws on demand.
function Boom({ explode, error }) {
  if (explode) throw (error || new Error('map is not a function'));
  return <div>the module rendered</div>;
}

// React prints the caught error to the console by design. Expected here, so
// it is silenced to keep the run readable -- and restored afterwards, since
// swallowing console.error for the whole suite would hide real warnings.
let consoleError;
beforeEach(() => {
  consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  consoleError.mockRestore();
});

test('a child that does not throw is left completely alone', () => {
  render(<ErrorBoundary label="Recruitment"><Boom explode={false} /></ErrorBoundary>);
  expect(screen.getByText('the module rendered')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('a module that throws becomes a panel, and its siblings survive', () => {
  render(
    <div>
      <nav>the menu</nav>
      <ErrorBoundary label="Recruitment"><Boom explode /></ErrorBoundary>
    </div>,
  );

  // The point of the whole exercise: the rest of the page is still there.
  expect(screen.getByText('the menu')).toBeInTheDocument();
  expect(screen.getByRole('alert')).toBeInTheDocument();
  expect(screen.getByText(/"Recruitment" could not be displayed/)).toBeInTheDocument();
});

test('it says plainly that nothing was saved', () => {
  render(<ErrorBoundary label="Recruitment"><Boom explode /></ErrorBoundary>);
  // Somebody half-way through a form needs to know whether to start again.
  expect(screen.getByText(/Nothing was saved or changed by this/)).toBeInTheDocument();
});

test('the technical detail is hidden until it is asked for', () => {
  render(<ErrorBoundary label="Recruitment"><Boom explode /></ErrorBoundary>);
  expect(screen.queryByText(/map is not a function/)).not.toBeInTheDocument();

  fireEvent.click(screen.getByText('Show the detail'));
  expect(screen.getByText(/map is not a function/)).toBeInTheDocument();

  fireEvent.click(screen.getByText('Hide the detail'));
  expect(screen.queryByText(/map is not a function/)).not.toBeInTheDocument();
});

test('trying again recovers when the cause was a one-off', () => {
  // The case the button is for: a response that arrived malformed once, or a
  // race on first paint. The second render has good data and goes through.
  let throwing = true;
  function Once() {
    if (throwing) throw new Error('map is not a function');
    return <div>the module rendered</div>;
  }

  render(<ErrorBoundary label="Recruitment"><Once /></ErrorBoundary>);
  expect(screen.getByRole('alert')).toBeInTheDocument();

  throwing = false;
  fireEvent.click(screen.getByText('Try this screen again'));

  expect(screen.getByText('the module rendered')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('trying again when the fault is still there shows the panel, not a blank page', () => {
  // The honest limitation, pinned down so nobody later "improves" the button
  // into an automatic retry. A render that threw on this data throws on it
  // again; what must not happen is the blank page coming back, or a remount
  // loop. The panel simply returns, and the person can navigate away.
  render(<ErrorBoundary label="Recruitment"><Boom explode /></ErrorBoundary>);
  expect(screen.getByRole('alert')).toBeInTheDocument();

  fireEvent.click(screen.getByText('Try this screen again'));

  expect(screen.getByRole('alert')).toBeInTheDocument();
  expect(screen.getByText(/"Recruitment" could not be displayed/)).toBeInTheDocument();
});

test('navigating to another module clears the panel', () => {
  // Without this, a module that broke once stays broken for the rest of the
  // session however far the person navigates away, and a reload is the only
  // way back. resetKey is the module name, so switching tabs is the cure.
  const { rerender } = render(
    <ErrorBoundary label="Recruitment" resetKey="recruitment">
      <Boom explode />
    </ErrorBoundary>,
  );
  expect(screen.getByRole('alert')).toBeInTheDocument();

  rerender(
    <ErrorBoundary label="Staff" resetKey="staff">
      <Boom explode={false} />
    </ErrorBoundary>,
  );
  expect(screen.getByText('the module rendered')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('a chunk left behind by a deploy is reported as a stale page, not a fault', () => {
  // A tab open across a deploy asks for a hashed chunk that is no longer on
  // the server. Telling somebody their screen is broken, when the cure is a
  // reload, sends them to look for a bug that is not there.
  const stale = new Error('Loading chunk 400 failed.');
  stale.name = 'ChunkLoadError';

  render(<ErrorBoundary label="Recruitment"><Boom explode error={stale} /></ErrorBoundary>);

  expect(screen.getByText('This page is out of date')).toBeInTheDocument();
  expect(screen.getByText('Reload the page')).toBeInTheDocument();
  // Retrying in place cannot fetch a file that is gone, so it is not offered.
  expect(screen.queryByText('Try this screen again')).not.toBeInTheDocument();
});

test('it sends nothing anywhere', () => {
  // An error on this system can carry a staff name, a candidate's details or
  // a customer's order in its message. The panel puts it on the screen for a
  // person to read; it must not post it off the device.
  const fetchSpy = jest.fn();
  const original = global.fetch;
  global.fetch = fetchSpy;
  try {
    render(<ErrorBoundary label="Recruitment"><Boom explode /></ErrorBoundary>);
    fireEvent.click(screen.getByText('Show the detail'));
    expect(fetchSpy).not.toHaveBeenCalled();
  } finally {
    global.fetch = original;
  }
});
