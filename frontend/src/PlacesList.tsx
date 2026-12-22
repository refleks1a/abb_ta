import type { Place, PlacesEvent, SavedPassage } from './api/client'

/** Branches, ATMs or terminals by distance, each with its saved entry and a map link. */
export function PlacesList({
  found,
  passages,
  onOpen,
}: {
  found: PlacesEvent
  passages: SavedPassage[]
  onOpen: (passage: SavedPassage) => void
}) {
  return (
    <div className="places">
      <p className="answer-text">{found.title}</p>
      {found.note && <p className="note">{found.note}</p>}
      <ol>
        {found.places.map((place) => {
          const passage = passages.find((item) => item.passage_id === place.passage_id)
          return (
            <li key={place.passage_id}>
              <div className="place-head">
                <strong>{place.address ?? place.name}</strong>
                <span className="distance">{distance(place.distance_m)}</span>
              </div>
              <div className="muted small">
                {[place.address && place.name, place.count > 1 && `${place.count} here`, ...place.features]
                  .filter(Boolean)
                  .join(' · ')}
              </div>
              {place.opening_hours.length > 0 && (
                <div className="small">{place.opening_hours.join(' · ')}</div>
              )}
              {place.hours_note && <div className="note">{place.hours_note}</div>}
              {place.phones.length > 0 && <div className="small">{place.phones.join(', ')}</div>}
              <div className="actions small">
                {passage && (
                  <button type="button" className="link" onClick={() => onOpen(passage)}>
                    Saved entry
                  </button>
                )}
                <a href={mapUrl(place)} target="_blank" rel="noreferrer">
                  Map
                </a>
              </div>
            </li>
          )
        })}
      </ol>
      <p className="note">
        {found.near_user
          ? 'Straight-line distances from you. Your location and this list are not saved.'
          : 'Straight-line distances from the middle of the area.'}
      </p>
    </div>
  )
}

function distance(metres: number): string {
  return metres < 1000 ? `${Math.round(metres / 10) * 10} m` : `${(metres / 1000).toFixed(1)} km`
}

/** Opens the place itself on a map; the user's position is not part of the link. */
function mapUrl(place: Place): string {
  const query = new URLSearchParams({ api: '1', query: `${place.latitude},${place.longitude}` })
  return `https://www.google.com/maps/search/?${query}`
}
