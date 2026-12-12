import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

/**
 * The public application form -- the one property that must not slip.
 *
 * An advert may now cover several positions, and positions can be added to
 * one whose link has already gone out. The position the applicant picks
 * decides which thresholds they are screened against and which written
 * paper they sit, so this page must never choose on their behalf.
 *
 * These tests therefore pin three things:
 *   1. a one-position advert asks nothing new, so every link already in
 *      circulation behaves exactly as it did;
 *   2. a several-position advert will not submit until a position is
 *      chosen, and says which ones there are;
 *   3. the choice reaches the server.
 *
 * Only the network is faked. The form, the validation and the button state
 * are the real ones.
 */

const mockGet = jest.fn();
const mockPost = jest.fn();

jest.mock('./ui/publicKit', () => {
  const real = jest.requireActual('./ui/publicKit');
  return {
    ...real,
    publicGet: (...args) => mockGet(...args),
    publicPost: (...args) => mockPost(...args),
  };
});

// eslint-disable-next-line import/first
import ApplyPage from './ApplyPage';

const ADVERT = {
  id: 'abc', ref: 'BSM-JOB-0007', title: 'Sales Representative',
  category_label: 'Sales representative', location: 'Enugu', positions: 2,
  employment_type: 'full_time', summary: 'Sell wound-care products.',
};

const ONE_POSITION = {
  ...ADVERT,
  positions_offered: [
    { staff_category: 'sales_representative', label: 'Sales representative',
      title: 'Sales Representative', positions: 2 },
  ],
};

const TWO_POSITIONS = {
  ...ADVERT,
  positions_offered: [
    { staff_category: 'sales_representative', label: 'Sales representative',
      title: 'Sales Representative', positions: 2 },
    { staff_category: 'logistics_driver', label: 'Logistics driver',
      title: 'Delivery Driver (Enugu)', positions: 1 },
  ],
};

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockPost.mockResolvedValue({
    ok: true, ref: 'BSM-APP-0001', link: 'https://example.test/c/xyz',
  });
});

async function open(advert) {
  mockGet.mockResolvedValue(advert);
  render(<ApplyPage token="tok" />);
  await waitFor(() => expect(
    screen.getByRole('button', { name: /submit my application/i })
  ).toBeInTheDocument());
}

async function fillTheRequiredBits(user) {
  await user.type(screen.getByLabelText(/full name/i), 'Adaeze Okonkwo');
  await user.type(screen.getByLabelText(/phone number/i), '08031234567');
}

test('a one-position advert does not ask which position', async () => {
  await open(ONE_POSITION);
  expect(screen.queryByLabelText(/which position/i)).not.toBeInTheDocument();
});

test('a one-position advert submits without naming a position', async () => {
  const user = userEvent.setup();
  await open(ONE_POSITION);
  await fillTheRequiredBits(user);

  const button = screen.getByRole('button', { name: /submit my application/i });
  expect(button).toBeEnabled();
  await user.click(button);

  await waitFor(() => expect(mockPost).toHaveBeenCalled());
  const [, payload] = mockPost.mock.calls[0];
  expect(payload.full_name).toBe('Adaeze Okonkwo');
  // Nothing invented. The server uses the advert's one position.
  expect(payload.staff_category).toBeUndefined();
});

test('an advert with no positions_offered at all still works', async () => {
  // An older server, or an advert whose rows predate the categories table.
  const user = userEvent.setup();
  await open(ADVERT);
  await fillTheRequiredBits(user);
  expect(screen.queryByLabelText(/which position/i)).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /submit my application/i }));
  await waitFor(() => expect(mockPost).toHaveBeenCalled());
});

test('a several-position advert lists the positions it covers', async () => {
  await open(TWO_POSITIONS);
  expect(screen.getByText(/positions open under this advert/i)).toBeInTheDocument();
  // Twice: once in the list of what the advert covers, once as an option
  // in the picker. Both are deliberate -- somebody reading the advert needs
  // to see the job before the form asks them to choose it.
  const named = screen.getAllByText(/Delivery Driver \(Enugu\)/);
  expect(named).toHaveLength(2);
  expect(screen.getByRole('option', { name: /Delivery Driver \(Enugu\)/ }))
    .toBeInTheDocument();
});

test('a several-position advert will not submit until a position is chosen', async () => {
  const user = userEvent.setup();
  await open(TWO_POSITIONS);
  await fillTheRequiredBits(user);

  const button = screen.getByRole('button', { name: /submit my application/i });
  expect(button).toBeDisabled();
  // And it says what is missing, rather than leaving a dead button.
  expect(screen.getByText(/the position you are applying for/i))
    .toBeInTheDocument();

  await user.selectOptions(
    screen.getByLabelText(/which position/i), 'logistics_driver');
  expect(button).toBeEnabled();
});

test('the chosen position is what reaches the server', async () => {
  const user = userEvent.setup();
  await open(TWO_POSITIONS);
  await fillTheRequiredBits(user);
  await user.selectOptions(
    screen.getByLabelText(/which position/i), 'logistics_driver');
  await user.click(screen.getByRole('button', { name: /submit my application/i }));

  await waitFor(() => expect(mockPost).toHaveBeenCalled());
  const [, payload] = mockPost.mock.calls[0];
  expect(payload.staff_category).toBe('logistics_driver');
});

test('no position is pre-selected', async () => {
  // A default would quietly assess somebody against a job they never
  // applied for, and the mark would look perfectly valid.
  await open(TWO_POSITIONS);
  expect(screen.getByLabelText(/which position/i)).toHaveValue('');
});

test('the thresholds behind each position are never on this page', async () => {
  await open({
    ...TWO_POSITIONS,
    // Even if a server were to send them, nothing here renders them.
    positions_offered: TWO_POSITIONS.positions_offered.map((p) => ({
      ...p, screen_criteria: { min_years: 3, keywords: 'tanker' },
    })),
  });
  expect(screen.queryByText(/tanker/i)).not.toBeInTheDocument();
});
