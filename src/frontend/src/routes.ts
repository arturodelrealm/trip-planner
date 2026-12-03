// Every route path the app navigates to, defined once.
export const Paths = {
  login: '/login',
  trips: '/trips',
  newTrip: '/trips/new',
  trip: (tripId: string) => `/trips/${tripId}`,
} as const
