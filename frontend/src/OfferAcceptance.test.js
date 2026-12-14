import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

/**
 * Accepting an offer of appointment -- the gates, not the decoration.
 *
 * The server refuses an acceptance with a policy unconfirmed, a name that
 * is not the candidate's, and a second answer to one offer. All three are
 * enforced again here, because a page that offers a button the server will
 * refuse teaches people the app is broken, and a page that lets somebody
 * accept employment without the policy on screen defeats the point of the
 * record.
 *
 * What these tests pin:
 *   1. Accept is unavailable while any policy is unconfirmed; Decline is
 *      not -- making somebody read eighteen policies in order to say no
 *      would be a way of not letting them say no.
 *   2. With no policy issued at all, the page says so in those words and
 *      lets them accept.
 *   3. Nothing is sent until a second, explicit confirmation.
 *   4. The typed name and the letter's time on screen reach the server.
 *   5. An offer already answered offers no way to answer it again.
 *
 * Only the network is faked.
 */

const mockGet = jest.fn();
const mockPost = jest.fn();
const mockUpload = jest.fn();

jest.mock('./ui/publicKit', () => {
  const real = jest.requireActual('./ui/publicKit');
  return {
    ...real,
    publicGet: (...args) => mockGet(...args),
    publicPost: (...args) => mockPost(...args),
    publicUpload: (...args) => mockUpload(...args),
  };
});

// eslint-disable-next-line import/first
import { OfferFlow } from './OfferAcceptance';
// eslint-disable-next-line import/first
import { formatSeconds } from './utils/duration';

const DECLARATION = 'I have read the letter of offer above and the company '
  + 'policy shown to me, and I accept the appointment on those terms.';

const POLICY = {
  id: 'p1', code: 'HB-05', title: 'Hours, attendance and punctuality',
  category: 'Employment', version: 2, summary: 'When to be here.',
  body: 'Lateness is recorded.',
  opens: 0, seconds_on_screen: 0, confirmed_at: null, confirmed: false,
};

function offer(extra = {}) {
  return {
    application_ref: 'BSM-APP-0003',
    full_name: 'Chinedu Okafor',
    position: 'Store Keeper',
    decision: 'offer',
    letter_ref: 'BSM-LTR-0004',
    letter_body: 'We are pleased to offer you the post of Store Keeper.',
    letter_digest: 'abc123',
    letter_first_opened_at: '2026-12-12T09:00:00Z',
    letter_opened_count: 1,
    resumption_date: '2027-01-05',
    respond_by: '2026-12-22',
    already_responded: null,
    responded_at: null,
    policies: [],
    policies_outstanding: [],
    can_sign: true,
    declaration: DECLARATION,
    decline_declaration: 'I have read the letter of offer above and I '
      + 'decline the appointment.',
    no_policy_issued: true,
    policy_note: 'No company policy has been issued yet, so there is none '
      + 'to read before you accept. You are accepting the offer alone, and '
      + 'that is recorded on your signature.',
    timing_note: 'Times recorded here come from this device and show how '
      + 'long something was on your screen. They are not a measure of '
      + 'reading.',
    acceptance: null,
    ...extra,
  };
}

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockUpload.mockReset();
});

test('with no policy issued the page says so and accepting is available',
  async () => {
    mockGet.mockResolvedValue(offer());
    render(<OfferFlow token="tok" onLeave={() => {}} />);

    await screen.findByText(/pleased to offer you the post/i);
    // The owner's decision, in the owner's terms: say plainly that nothing
    // was shown rather than implying a policy was read.
    expect(screen.getByText(/No company policy has been issued yet/i))
      .toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Accept this offer$/ }))
      .toBeDisabled();

    await userEvent.type(
      screen.getByPlaceholderText('Chinedu Okafor'), 'Chinedu Okafor');
    expect(screen.getByRole('button', { name: /^Accept this offer$/ }))
      .toBeEnabled();
  });

test('accepting is unavailable while a policy is unconfirmed, declining is not',
  async () => {
    mockGet.mockResolvedValue(offer({
      policies: [POLICY],
      policies_outstanding: ['HB-05'],
      can_sign: false,
      no_policy_issued: false,
      policy_note: 'Open each policy below and confirm you have read it.',
    }));
    render(<OfferFlow token="tok" onLeave={() => {}} />);

    await screen.findByText(/Hours, attendance and punctuality/);
    await userEvent.type(
      screen.getByPlaceholderText('Chinedu Okafor'), 'Chinedu Okafor');

    expect(screen.getByRole('button', { name: /^Accept this offer$/ }))
      .toBeDisabled();
    expect(screen.getByText(/not available until every policy/i))
      .toBeInTheDocument();
    // Declining needs no policy read at all.
    expect(screen.getByRole('button', { name: /^Decline$/ })).toBeEnabled();
  });

test('a confirmed policy unlocks accepting and is shown as read', async () => {
  mockGet.mockResolvedValue(offer({
    policies: [{
      ...POLICY, confirmed: true, confirmed_at: '2026-12-12T09:05:00Z',
      opens: 2, seconds_on_screen: 95,
    }],
    policies_outstanding: [],
    can_sign: true,
    no_policy_issued: false,
    policy_note: 'Open each policy below and confirm you have read it.',
  }));
  render(<OfferFlow token="tok" onLeave={() => {}} />);

  await screen.findByText(/Hours, attendance and punctuality/);
  expect(screen.getByText(/opened 2 times/)).toBeInTheDocument();
  expect(screen.getByText(/1m 35s on screen/)).toBeInTheDocument();

  await userEvent.type(
    screen.getByPlaceholderText('Chinedu Okafor'), 'Chinedu Okafor');
  expect(screen.getByRole('button', { name: /^Accept this offer$/ }))
    .toBeEnabled();
});

test('nothing is sent until a second, explicit confirmation', async () => {
  mockGet.mockResolvedValue(offer());
  mockPost.mockResolvedValue({
    ok: true, acceptance_id: 'acc-1', response: 'accepted',
    next: 'You may upload a photograph or scan of the letter signed by '
      + 'hand as well -- it is not required, and your typed signature '
      + 'above already stands.',
    note: 'No company policy had been issued at the time you signed.',
  });
  render(<OfferFlow token="tok" onLeave={() => {}} />);

  await screen.findByText(/pleased to offer you the post/i);
  await userEvent.type(
    screen.getByPlaceholderText('Chinedu Okafor'), 'Chinedu Okafor');
  await userEvent.click(
    screen.getByRole('button', { name: /^Accept this offer$/ }));

  // The first press only asks. An offer is answered once, so the last
  // step is deliberately not the one somebody reaches by mis-tapping.
  expect(mockPost).not.toHaveBeenCalled();
  expect(screen.getByText(/Accept this offer as Chinedu Okafor\?/))
    .toBeInTheDocument();
  expect(screen.getByText(/cannot be undone from this page/i))
    .toBeInTheDocument();

  await userEvent.click(
    screen.getByRole('button', { name: /Yes, record it/ }));
  await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));

  const [path, payload] = mockPost.mock.calls[0];
  expect(path).toBe('/candidate/tok/offer/sign');
  expect(payload.response).toBe('accepted');
  expect(payload.typed_name).toBe('Chinedu Okafor');
  expect(payload.drawn_signature).toBeNull();
  expect(typeof payload.letter_seconds).toBe('number');
  expect(payload.letter_seconds).toBeGreaterThanOrEqual(0);

  await screen.findByText(/your typed signature above already stands/i);
  expect(screen.getByText(/No company policy had been issued/)).toBeInTheDocument();
});

test('going back from the confirmation sends nothing', async () => {
  mockGet.mockResolvedValue(offer());
  render(<OfferFlow token="tok" onLeave={() => {}} />);

  await screen.findByText(/pleased to offer you the post/i);
  await userEvent.type(
    screen.getByPlaceholderText('Chinedu Okafor'), 'Chinedu Okafor');
  await userEvent.click(screen.getByRole('button', { name: /^Decline$/ }));
  expect(screen.getByText(/Decline this offer as Chinedu Okafor\?/))
    .toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: /Go back/ }));
  expect(mockPost).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: /^Accept this offer$/ }))
    .toBeInTheDocument();
});

test('an offer already answered offers no way to answer it again', async () => {
  mockGet.mockResolvedValue(offer({
    already_responded: 'accepted',
    responded_at: '2026-12-10T10:00:00Z',
    can_sign: false,
  }));
  render(<OfferFlow token="tok" onLeave={() => {}} />);

  await screen.findByText(/This offer was already accepted/i);
  expect(screen.queryByRole('button', { name: /^Accept this offer$/ }))
    .not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^Decline$/ }))
    .not.toBeInTheDocument();
  expect(screen.getByText(/speak to the office/i)).toBeInTheDocument();
});

test('a rejection letter offers nothing to sign', async () => {
  mockGet.mockResolvedValue(offer({
    decision: 'reject',
    letter_body: 'We regret that we are unable to offer you the post.',
    can_sign: false,
  }));
  render(<OfferFlow token="tok" onLeave={() => {}} />);

  await screen.findByText(/unable to offer you the post/);
  expect(screen.getByText(/not an offer of appointment/i)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^Accept this offer$/ }))
    .not.toBeInTheDocument();
});

test('the refusal from the server is shown as it was written', async () => {
  mockGet.mockResolvedValue(offer());
  mockPost.mockRejectedValue(new Error(
    'That is not the name on your application. Type your full name as it '
    + 'appears there: Chinedu Okafor. Initials are not a signature.'));
  render(<OfferFlow token="tok" onLeave={() => {}} />);

  await screen.findByText(/pleased to offer you the post/i);
  await userEvent.type(screen.getByPlaceholderText('Chinedu Okafor'), 'C.O.');
  await userEvent.click(
    screen.getByRole('button', { name: /^Accept this offer$/ }));
  await userEvent.click(
    screen.getByRole('button', { name: /Yes, record it/ }));

  // Not "something went wrong": the server's sentence says what to type.
  await screen.findByText(/That is not the name on your application/);
  // And the form is still there to type it into.
  expect(screen.getByRole('button', { name: /^Accept this offer$/ }))
    .toBeInTheDocument();
});

test('reading a policy reports the time and the confirmation', async () => {
  mockGet.mockResolvedValue(offer({
    policies: [POLICY],
    policies_outstanding: ['HB-05'],
    can_sign: false,
    no_policy_issued: false,
    policy_note: 'Open each policy below and confirm you have read it.',
  }));
  mockPost.mockResolvedValue({ ok: true, policy_code: 'HB-05', opens: 1 });
  render(<OfferFlow token="tok" onLeave={() => {}} />);

  await screen.findByText(/Hours, attendance and punctuality/);
  await userEvent.click(
    screen.getByRole('button', { name: /Open and read/ }));

  await screen.findByText('Lateness is recorded.');
  // Confirming is gated on reaching the end of the text. A tick available
  // on a policy nobody scrolled is a tick that means nothing.
  const confirm = screen.getByRole('button',
    { name: /I have read this policy/ });
  expect(confirm).toBeDisabled();
  expect(screen.getByText(/Scroll to the end/i)).toBeInTheDocument();

  await userEvent.click(
    screen.getByRole('button', { name: /Close without confirming/ }));
  await waitFor(() => expect(mockPost).toHaveBeenCalled());
  const [path, payload] = mockPost.mock.calls[0];
  expect(path).toBe('/candidate/tok/offer/policy-read');
  expect(payload.policy_code).toBe('HB-05');
  expect(payload.confirm).toBe(false);
});

test('a signed copy can be uploaded only once the offer is accepted',
  async () => {
    mockGet.mockResolvedValue(offer({
      already_responded: 'accepted', can_sign: false,
    }));
    mockUpload.mockResolvedValue({
      ok: true, filename: 'letter.jpg', bytes: 204800,
      note: 'Received. Your typed signature was already what accepted the '
        + 'offer; this is kept alongside it.',
    });
    render(<OfferFlow token="tok" onLeave={() => {}} />);

    await screen.findByText(/Upload a signed copy/i);
    expect(screen.getByText(/not required/i)).toBeInTheDocument();

    const file = new File(['x'], 'letter.jpg', { type: 'image/jpeg' });
    await userEvent.upload(
      document.querySelector('input[type="file"]'), file);
    await userEvent.click(
      screen.getByRole('button', { name: /Upload the signed copy/ }));

    await waitFor(() => expect(mockUpload).toHaveBeenCalledTimes(1));
    expect(mockUpload.mock.calls[0][0])
      .toBe('/candidate/tok/offer/signed-copy');
    await screen.findByText(/letter.jpg/);
    // Said plainly, so nobody believes the scan is what bound them.
    expect(screen.getByText(/typed signature was already what accepted/i))
      .toBeInTheDocument();
  });

test('an unanswered offer shows no upload step at all', async () => {
  mockGet.mockResolvedValue(offer());
  render(<OfferFlow token="tok" onLeave={() => {}} />);

  await screen.findByText(/pleased to offer you the post/i);
  expect(screen.queryByText(/Upload a signed copy/i)).not.toBeInTheDocument();
});

describe('formatSeconds', () => {
  test('reads as a person would say it', () => {
    expect(formatSeconds(0)).toBe('0s');
    expect(formatSeconds(45)).toBe('45s');
    expect(formatSeconds(95)).toBe('1m 35s');
    expect(formatSeconds(3600)).toBe('1h 0m');
    expect(formatSeconds(5400)).toBe('1h 30m');
  });

  test('a missing or negative figure does not become NaN on screen', () => {
    expect(formatSeconds(undefined)).toBe('0s');
    expect(formatSeconds(null)).toBe('0s');
    expect(formatSeconds(-5)).toBe('0s');
  });
});
