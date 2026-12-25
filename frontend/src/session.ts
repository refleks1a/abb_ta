/**
 * Who this browser is to the server: a signed-in account, or a guest. A guest is a random ID
 * kept here, which works like a password for the guest's conversations.
 */
import type { FirebaseConfig } from './api/client'

const GUEST = 'abb.guest'
/** Set while signed in, so the next visit knows to load Firebase before asking anything. */
export const SIGNED_IN = 'abb.signedIn'
/** Set until the guest's conversations have moved, so a failed handover is tried again. */
const HANDOVER = 'abb.handover'

type Firebase = typeof import('./firebase')
let firebase: Firebase | null = null

function guestId(): string {
  let id = localStorage.getItem(GUEST)
  if (!id) {
    id = crypto.randomUUID()
    localStorage.setItem(GUEST, id)
  }
  return id
}

/** Headers that say who is asking, for every request to the API. */
export async function identityHeaders(): Promise<Record<string, string>> {
  const token = await firebase?.idToken()
  return token ? { Authorization: `Bearer ${token}` } : { 'X-Guest-Id': guestId() }
}

export async function loadFirebase(config: FirebaseConfig): Promise<Firebase> {
  const module = await import('./firebase')
  await module.start(config)
  firebase = module
  return module
}

/** Restore an earlier sign-in; without one, Firebase is not even downloaded. */
export async function restore(config: FirebaseConfig): Promise<void> {
  if (!localStorage.getItem(SIGNED_IN)) return
  const module = await loadFirebase(config)
  if (!module.isSignedIn()) localStorage.removeItem(SIGNED_IN)
  // The flag stays when it fails, so the next visit tries again; this one goes on without it.
  else if (localStorage.getItem(HANDOVER)) await handOver().catch(() => undefined)
}

/** After signing in: move the guest's conversations to the account, then retire the ID. */
export async function handOver(): Promise<void> {
  localStorage.setItem(SIGNED_IN, '1')
  localStorage.setItem(HANDOVER, '1')
  const response = await fetch('/api/me/claim', {
    method: 'POST',
    headers: { ...(await identityHeaders()), 'X-Guest-Id': guestId() },
  })
  if (!response.ok) throw new Error('Signed in, but your guest conversations have not moved yet.')
  localStorage.removeItem(GUEST)
  localStorage.removeItem(HANDOVER)
}

export async function signOut(): Promise<void> {
  await firebase?.leave()
  localStorage.removeItem(SIGNED_IN)
}

export const signedInEmail = (): string | null => firebase?.email() ?? null
