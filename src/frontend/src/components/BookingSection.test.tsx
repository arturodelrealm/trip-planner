import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  BookingStatus,
  Currency,
  ErrorCode,
  PriceBasis,
  RejectionCode,
  ReviewField,
  SearchCategory,
  TripRole,
} from '../constants'
import { BOOKING_POLL_MS, hasBookingInFlight } from '../hooks/useItinerary'
import { canCheckAgain } from '../lib/bookings'
import { Paths } from '../routes'
import type { Booking, BookingReview } from '../services/bookings'
import type { ItineraryItem } from '../services/itinerary'
import type { Offer } from '../services/search'
import { itineraryFixture, membersFixture, tripFixture } from '../test/fixtures'
import { mockApi, renderApp, requestTo, signedIn } from '../test/render'

const trip = tripFixture()
const TRIP = `/api/trips/${trip.id}`
const ITEMS = `${TRIP}/items`
const BOOKINGS = `${TRIP}/bookings`

function offer(id: string, overrides: Partial<Offer> = {}): Offer {
  return {
    id,
    provider_id: 'altiplano-lodges',
    category: SearchCategory.Accommodation,
    title: `Option ${id}`,
    description: 'Room for three.',
    destination: 'Lisbon',
    origin: null,
    starts_at: '2030-06-10T15:00:00-03:00',
    ends_at: '2030-06-13T11:00:00-03:00',
    travelers: 3,
    price: '420.00',
    currency: Currency.Usd,
    revision: 'rev-1',
    available: true,
    valid_until: '2030-06-01T12:15:00Z',
    restrictions: [],
    ...overrides,
  }
}

function booking(id: string, status: BookingStatus, overrides: Partial<Booking> = {}): Booking {
  return {
    id,
    trip_id: trip.id,
    item_id: 'item-a',
    intent_id: `intent-${id}`,
    offer_id: 'a',
    status,
    accepted_price: '420.00',
    currency: Currency.Usd,
    accepted_revision: 'rev-1',
    offer: offer('a'),
    provider_booking_id: null,
    failure_code: null,
    failure_message: null,
    next_check_at: null,
    created_at: '2030-06-01T12:00:00Z',
    updated_at: '2030-06-01T12:00:00Z',
    ...overrides,
  }
}

function item(
  id: string,
  bookings: Booking[] = [],
  basis: PriceBasis = PriceBasis.Estimate,
): ItineraryItem {
  return {
    id: `item-${id}`,
    offer: offer(id),
    price_basis: basis,
    price: '420.00',
    quoted_at: '2030-06-01T12:00:00Z',
    bookings,
  }
}

function itinerary(...items: ItineraryItem[]) {
  return itineraryFixture({ trip_version: 3, items })
}

function review(overrides: Partial<BookingReview> = {}): BookingReview {
  return {
    item_id: 'item-a',
    offer: offer('a'),
    quoted: {
      price: '420.00',
      revision: 'rev-1',
      valid_until: '2030-06-01T12:15:00Z',
      available: true,
    },
    changes: [],
    requires_acceptance: false,
    can_book: true,
    reviewed_at: '2030-06-01T12:00:00Z',
    ...overrides,
  }
}

type Routes = Parameters<typeof mockApi>[0]

function renderTrip(role: TripRole, items: Routes[string], routes: Routes = {}) {
  signedIn()
  const fetchMock = mockApi({
    [`GET ${TRIP}`]: [{ status: 200, body: tripFixture({ role, version: 3 }) }],
    [`GET ${TRIP}/members`]: [{ status: 200, body: membersFixture() }],
    [`GET ${TRIP}/documents`]: [{ status: 200, body: [] }],
    [`GET ${ITEMS}`]: items,
    ...routes,
  })
  renderApp(Paths.trip(trip.id))
  return fetchMock
}

async function bookingOf(id: string) {
  return within(await screen.findByLabelText(`Booking of “Option ${id}”`))
}

function calls(fetchMock: ReturnType<typeof mockApi>, url: string, method = 'GET'): number {
  return fetchMock.mock.calls.filter(
    ([input, init]) => String(input) === url && (init?.method ?? 'GET') === method,
  ).length
}

const REVIEW = `${ITEMS}/item-a/booking-review`
const scheduled = { next_check_at: '2030-06-01T12:00:00Z' }
const submitting = booking('b1', BookingStatus.Submitting, scheduled)

describe('BookingSection', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('books only after the user reviews the terms and clicks the book button', async () => {
    const fetchMock = renderTrip(TripRole.Editor, [{ status: 200, body: itinerary(item('a')) }], {
      [`POST ${REVIEW}`]: [{ status: 200, body: review() }],
      [`POST ${BOOKINGS}`]: [{ status: 202, body: submitting }],
    })
    const user = userEvent.setup()

    await user.click((await bookingOf('a')).getByRole('button', { name: 'Review & book' }))
    const panel = within(await screen.findByLabelText('Booking review'))
    expect(panel.getByText(/valid until 2030-06-01 12:15 UTC/)).toBeInTheDocument()
    expect(calls(fetchMock, BOOKINGS, 'POST')).toBe(0)

    await user.click(panel.getByRole('button', { name: 'Book at 420.00 USD' }))

    const sent = JSON.parse(String(requestTo(fetchMock, BOOKINGS).body)) as Record<string, string>
    expect(sent).toMatchObject({
      item_id: 'item-a',
      offer_id: 'a',
      revision: 'rev-1',
      price: '420.00',
    })
    expect(sent.intent_id).toMatch(/^[0-9a-f-]{36}$/)
  })

  it('asks for explicit acceptance of a changed price and books at the new terms', async () => {
    const changed = review({
      offer: offer('a', { price: '453.60', revision: 'rev-2' }),
      changes: [
        { field: ReviewField.Price, previous: '420.00', current: '453.60' },
        { field: ReviewField.Revision, previous: 'rev-1', current: 'rev-2' },
      ],
      requires_acceptance: true,
    })
    const fetchMock = renderTrip(TripRole.Editor, [{ status: 200, body: itinerary(item('a')) }], {
      [`POST ${REVIEW}`]: [{ status: 200, body: changed }],
      [`POST ${BOOKINGS}`]: [{ status: 202, body: submitting }],
    })
    const user = userEvent.setup()

    await user.click((await bookingOf('a')).getByRole('button', { name: 'Review & book' }))

    expect(
      await screen.findByText('Price changed from 420.00 USD to 453.60 USD.'),
    ).toBeInTheDocument()
    expect(calls(fetchMock, BOOKINGS, 'POST')).toBe(0)
    await user.click(screen.getByRole('button', { name: 'Book at 453.60 USD' }))
    const sent = JSON.parse(String(requestTo(fetchMock, BOOKINGS).body)) as Record<string, string>
    expect(sent).toMatchObject({ revision: 'rev-2', price: '453.60' })
  })

  it('cannot book an unavailable option', async () => {
    renderTrip(TripRole.Editor, [{ status: 200, body: itinerary(item('a')) }], {
      [`POST ${REVIEW}`]: [
        { status: 200, body: review({ offer: offer('a', { available: false }), can_book: false }) },
      ],
    })
    const user = userEvent.setup()

    await user.click((await bookingOf('a')).getByRole('button', { name: 'Review & book' }))

    expect(await screen.findByText('This option is unavailable.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Book at 420.00 USD' })).toBeDisabled()
  })

  it('shows the new terms again when they changed after the review', async () => {
    const newer = review({ offer: offer('a', { price: '460.00', revision: 'rev-3' }) })
    renderTrip(TripRole.Editor, [{ status: 200, body: itinerary(item('a')) }], {
      [`POST ${REVIEW}`]: [
        { status: 200, body: review() },
        { status: 200, body: newer },
      ],
      [`POST ${BOOKINGS}`]: [
        {
          status: 409,
          body: {
            code: ErrorCode.OfferChanged,
            message: 'The terms changed since you reviewed them.',
          },
        },
      ],
    })
    const user = userEvent.setup()

    await user.click((await bookingOf('a')).getByRole('button', { name: 'Review & book' }))
    await user.click(await screen.findByRole('button', { name: 'Book at 420.00 USD' }))

    expect(await screen.findByRole('button', { name: 'Book at 460.00 USD' })).toBeInTheDocument()
    expect((await bookingOf('a')).getByRole('status')).toHaveTextContent(
      'The terms changed since you reviewed them.',
    )
  })

  it.each([
    [BookingStatus.Submitting, scheduled, 'Sending to provider…'],
    [BookingStatus.Pending, { next_check_at: '2030-06-01T12:05:00Z' }, 'Pending at provider'],
    [BookingStatus.Unknown, { next_check_at: '2030-06-01T12:05:00Z' }, 'Unresolved: checking'],
    [BookingStatus.Confirmed, {}, 'Booked.'],
    [
      BookingStatus.Failed,
      { failure_message: 'The supplier declined.' },
      'Booking failed: The supplier declined.',
    ],
    [
      BookingStatus.Rejected,
      { failure_code: RejectionCode.OfferChanged },
      'Not booked: the terms changed',
    ],
  ] as const)('tells %s apart from every other status', async (status, overrides, text) => {
    renderTrip(TripRole.Viewer, [
      { status: 200, body: itinerary(item('a', [booking('b1', status, overrides)])) },
    ])

    const section = await bookingOf('a')

    expect(section.getByText(new RegExp(text.replace(/[.…]/g, '\\$&')))).toBeInTheDocument()
    if (status !== BookingStatus.Confirmed) {
      expect(section.queryByText('Booked')).not.toBeInTheDocument()
      expect(section.queryByText(/Booked\./)).not.toBeInTheDocument()
    }
    // A viewer sees statuses but no booking controls.
    expect(section.queryByRole('button')).not.toBeInTheDocument()
  })

  it('offers "Check again" only for an unresolved booking with no check scheduled', async () => {
    const exhausted = booking('b1', BookingStatus.Unknown)
    const fetchMock = renderTrip(
      TripRole.Editor,
      [{ status: 200, body: itinerary(item('a', [exhausted])) }],
      {
        [`POST ${BOOKINGS}/b1/check`]: [
          { status: 202, body: { ...exhausted, next_check_at: '2030-06-01T12:00:00Z' } },
        ],
      },
    )
    const user = userEvent.setup()
    const section = await bookingOf('a')

    expect(section.getByText(/could not confirm the outcome/)).toBeInTheDocument()
    expect(section.queryByRole('button', { name: 'Review & book' })).not.toBeInTheDocument()
    await user.click(section.getByRole('button', { name: 'Check again' }))

    expect(calls(fetchMock, `${BOOKINGS}/b1/check`, 'POST')).toBe(1)
  })

  it('shows each item’s own outcome, its next step, and earlier attempts', async () => {
    const confirmed = booking('b1', BookingStatus.Confirmed)
    const failed = booking('b2', BookingStatus.Failed, {
      item_id: 'item-b',
      failure_message: 'The supplier declined.',
    })
    const rejectedEarlier = booking('b0', BookingStatus.Rejected, {
      item_id: 'item-b',
      failure_code: RejectionCode.OfferUnavailable,
    })
    renderTrip(TripRole.Editor, [
      {
        status: 200,
        body: itinerary(
          item('a', [confirmed], PriceBasis.Confirmed),
          item('b', [failed, rejectedEarlier]),
        ),
      },
    ])

    const first = await bookingOf('a')
    const second = await bookingOf('b')

    expect(first.getByText(/Booked\./)).toBeInTheDocument()
    expect(first.queryByRole('button', { name: 'Review & book' })).not.toBeInTheDocument()
    expect(
      second.getByText(/Booking failed: The supplier declined\. Review and book again\./),
    ).toBeInTheDocument()
    expect(second.getByRole('button', { name: 'Review & book' })).toBeInTheDocument()
    expect(second.getByText('Earlier attempts (1)')).toBeInTheDocument()
    expect(
      within(second.getByRole('list', { name: 'Earlier attempts' })).getByText(/Not booked/),
    ).toBeInTheDocument()
    // The removal of a booked item is not offered; the server would refuse it.
    expect(screen.queryByRole('button', { name: 'Remove “Option a”' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove “Option b”' })).toBeInTheDocument()
  })

  it('polls the itinerary while a booking is being sent and stops once it settles', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const fetchMock = renderTrip(TripRole.Editor, [
      { status: 200, body: itinerary(item('a', [submitting])) },
      { status: 200, body: itinerary(item('a', [booking('b1', BookingStatus.Confirmed)])) },
    ])
    await bookingOf('a')
    expect(calls(fetchMock, ITEMS)).toBe(1)

    await act(() => vi.advanceTimersByTimeAsync(BOOKING_POLL_MS))
    expect(await screen.findByText(/Booked\./)).toBeInTheDocument()
    expect(calls(fetchMock, ITEMS)).toBe(2)

    await act(() => vi.advanceTimersByTimeAsync(BOOKING_POLL_MS * 3))
    expect(calls(fetchMock, ITEMS)).toBe(2)
  })
})

describe('hasBookingInFlight', () => {
  const now = Date.parse('2030-06-01T12:06:00Z')
  const overdue = { next_check_at: '2030-06-01T11:50:00Z' }

  it.each([
    [booking('b', BookingStatus.Submitting, scheduled), true],
    [booking('b', BookingStatus.Submitting, overdue), false],
    [booking('b', BookingStatus.Unknown, overdue), false],
    [booking('b', BookingStatus.Pending, scheduled), true],
    [booking('b', BookingStatus.Unknown, scheduled), true],
    [booking('b', BookingStatus.Unknown), false],
    [booking('b', BookingStatus.Pending), false],
    [booking('b', BookingStatus.Confirmed), false],
    [booking('b', BookingStatus.Failed), false],
    [booking('b', BookingStatus.Rejected), false],
  ])('%#: polls only while the current booking may change on its own', (current, expected) => {
    expect(hasBookingInFlight(itinerary(item('a', [current])), now)).toBe(expected)
  })

  it('looks only at the current booking of each item', () => {
    const settled = item('a', [booking('b2', BookingStatus.Confirmed), submitting])
    expect(hasBookingInFlight(itinerary(settled, item('c')), now)).toBe(false)
  })
})

describe('canCheckAgain', () => {
  const now = Date.parse('2030-06-01T12:30:00Z')

  it('offers a check for an unresolved booking whose scheduled step is long overdue', () => {
    // The queue gave up on its job: the server accepts "check again" since no job is live.
    const stuck = booking('b', BookingStatus.Submitting, { next_check_at: '2030-06-01T12:00:00Z' })
    expect(canCheckAgain(stuck, now)).toBe(true)
  })

  it('does not offer it while the next step is due soon, or once settled', () => {
    const due = booking('b', BookingStatus.Unknown, { next_check_at: '2030-06-01T12:29:00Z' })
    expect(canCheckAgain(due, now)).toBe(false)
    expect(canCheckAgain(booking('b', BookingStatus.Confirmed), now)).toBe(false)
  })
})
