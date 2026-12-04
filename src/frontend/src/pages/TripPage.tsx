import { useRef, type KeyboardEvent, type ReactNode } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'

import { AssistantPanel } from '../components/AssistantPanel'
import { DocumentsPanel } from '../components/DocumentsPanel'
import { ItineraryPanel } from '../components/ItineraryPanel'
import { MembersSection } from '../components/MembersSection'
import { SearchPanel } from '../components/SearchPanel'
import { TripDetailsEditor } from '../components/TripDetailsEditor'
import { TripRole } from '../constants'
import { useTrip } from '../hooks/useTrips'
import { formatMoney } from '../lib/money'
import { Paths } from '../routes'
import { ApiError } from '../services/api'
import type { Trip } from '../services/trips'

const TripTab = {
  Itinerary: 'itinerary',
  Search: 'search',
  Members: 'members',
  Documents: 'documents',
  Details: 'details',
} as const
type TripTab = (typeof TripTab)[keyof typeof TripTab]

const TAB_PARAM = 'tab'

interface TabDefinition {
  id: TripTab
  label: string
  panel: ReactNode
}

function tripTabs(trip: Trip): TabDefinition[] {
  const tabs: TabDefinition[] = [
    {
      id: TripTab.Itinerary,
      label: 'Itinerary & budget',
      panel: <ItineraryPanel tripId={trip.id} role={trip.role} />,
    },
    { id: TripTab.Search, label: 'Search options', panel: <SearchPanel trip={trip} /> },
    {
      id: TripTab.Members,
      label: 'Members',
      panel: <MembersSection tripId={trip.id} role={trip.role} />,
    },
    {
      id: TripTab.Documents,
      label: 'Documents',
      panel: <DocumentsPanel tripId={trip.id} role={trip.role} />,
    },
  ]
  if (trip.role === TripRole.Organizer) {
    tabs.push({
      id: TripTab.Details,
      label: 'Edit details',
      panel: <TripDetailsEditor trip={trip} />,
    })
  }
  return tabs
}

export function TripPage() {
  const { tripId = '' } = useParams()
  const trip = useTrip(tripId)

  if (trip.isPending) return <p className="muted">Loading trip…</p>
  if (trip.isError) {
    const notFound = trip.error instanceof ApiError && trip.error.status === 404
    return (
      <>
        <p role="alert" className="error">
          {notFound ? 'Trip not found.' : `Could not load the trip: ${trip.error.message}`}
        </p>
        <Link to={Paths.trips}>Back to your trips</Link>
      </>
    )
  }

  const { data } = trip
  return (
    <>
      <p>
        <Link to={Paths.trips}>← Your trips</Link>
      </p>
      <header className="card trip-summary">
        <div className="row">
          <h1>{data.name}</h1>
          <span className="badge" data-status={data.role}>
            {data.role}
          </span>
        </div>
        <dl className="trip-facts">
          <div>
            <dt>Destinations</dt>
            <dd>
              <ol aria-label="Destinations">
                {data.destinations.map((destination, index) => (
                  <li key={index}>{destination}</li>
                ))}
              </ol>
            </dd>
          </div>
          <div>
            <dt>Dates</dt>
            <dd>
              {data.starts_on} → {data.ends_on}
            </dd>
          </div>
          <div>
            <dt>Travelers</dt>
            <dd>{data.travelers}</dd>
          </div>
          <div>
            <dt>Budget</dt>
            <dd>{formatMoney(data.budget_amount, data.currency)}</dd>
          </div>
          <div>
            <dt>Saved version</dt>
            <dd>{data.version}</dd>
          </div>
        </dl>
      </header>
      <div className="trip-layout">
        <TripTabs tabs={tripTabs(data)} />
        <aside>
          <AssistantPanel trip={data} />
        </aside>
      </div>
    </>
  )
}

/** Every panel stays mounted so switching tabs keeps search results and half-filled forms.
 * The selected tab lives in the URL, so a reload or a shared link opens the same tab. */
function TripTabs({ tabs }: { tabs: TabDefinition[] }) {
  const [params, setParams] = useSearchParams()
  const tabRefs = useRef<Record<string, HTMLButtonElement | null>>({})
  const requested = params.get(TAB_PARAM)
  const selected = tabs.find((tab) => tab.id === requested)?.id ?? tabs[0].id

  function select(id: TripTab) {
    setParams(
      (current) => {
        current.set(TAB_PARAM, id)
        return current
      },
      { replace: true },
    )
  }

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const offsets: Record<string, number> = { ArrowRight: 1, ArrowLeft: -1 }
    const offset = offsets[event.key]
    if (offset === undefined) return
    event.preventDefault()
    const index = tabs.findIndex((tab) => tab.id === selected)
    const next = tabs[(index + offset + tabs.length) % tabs.length]
    select(next.id)
    tabRefs.current[next.id]?.focus()
  }

  return (
    <div>
      <div role="tablist" aria-label="Trip sections" onKeyDown={handleKeyDown}>
        {tabs.map((tab) => (
          <button
            key={tab.id}
            ref={(element) => {
              tabRefs.current[tab.id] = element
            }}
            type="button"
            role="tab"
            id={`tab-${tab.id}`}
            aria-controls={`panel-${tab.id}`}
            aria-selected={tab.id === selected}
            tabIndex={tab.id === selected ? 0 : -1}
            onClick={() => select(tab.id)}
          >
            {tab.label}
          </button>
        ))}
      </div>
      {tabs.map((tab) => (
        <div
          key={tab.id}
          role="tabpanel"
          id={`panel-${tab.id}`}
          aria-labelledby={`tab-${tab.id}`}
          hidden={tab.id !== selected}
        >
          {tab.panel}
        </div>
      ))}
    </div>
  )
}
