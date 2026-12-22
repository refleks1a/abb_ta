import { useState } from 'react'
import type { Location } from './api/client'

/**
 * Asks the browser for the user's position, only when clicked. It is sent with one question,
 * rounded to about ten metres, and kept nowhere.
 */
export function ShareLocation({
  disabled,
  onLocation,
}: {
  disabled: boolean
  onLocation: (location: Location) => void
}) {
  const [state, setState] = useState<'idle' | 'asking' | 'refused'>('idle')
  const share = () => {
    if (!('geolocation' in navigator)) return setState('refused')
    setState('asking')
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        setState('idle')
        onLocation({ latitude: round(coords.latitude), longitude: round(coords.longitude) })
      },
      () => setState('refused'),
      { timeout: 10_000, maximumAge: 60_000 },
    )
  }
  return (
    <div className="options">
      <button type="button" disabled={disabled || state === 'asking'} onClick={share}>
        {state === 'asking' ? 'Waiting for your browser…' : 'Share my location'}
      </button>
      {state === 'refused' && (
        <span className="note" role="status">
          Your browser gave no location. Name a district or a metro station instead.
        </span>
      )}
    </div>
  )
}

const round = (degrees: number) => Math.round(degrees * 1e4) / 1e4
