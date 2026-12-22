import { type FormEvent, useEffect, useRef, useState } from 'react'
import type { FirebaseConfig } from './api/client'
import { handOver, loadFirebase } from './session'

type Mode = 'sign-in' | 'create'

/** Firebase's error codes in plain words. Unknown accounts and wrong passwords share one
 * message, so the form does not tell whether an address has an account. */
const REASONS: Record<string, string> = {
  'auth/invalid-credential': 'That email and password do not match.',
  'auth/invalid-email': 'That is not an email address.',
  'auth/email-already-in-use': 'This email already has an account. Sign in instead.',
  'auth/weak-password': 'Choose a longer password, at least 6 characters.',
  'auth/password-does-not-meet-requirements': 'Choose a stronger password.',
  'auth/too-many-requests': 'Too many attempts. Wait a little and try again.',
  'auth/popup-blocked': 'Your browser blocked the Google window. Allow pop-ups and try again.',
  'auth/network-request-failed': 'No connection to the sign-in service.',
  'auth/unauthorized-domain': 'Sign-in is not set up for this address.',
}
/** The user closed the Google window: nothing to report. */
const CANCELLED = new Set(['auth/popup-closed-by-user', 'auth/cancelled-popup-request'])

/** Sign in or create an account. Firebase is downloaded when this opens. */
export function SignIn({
  config,
  onClose,
  onSignedIn,
}: {
  config: FirebaseConfig
  onClose: () => void
  onSignedIn: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [mode, setMode] = useState<Mode>('sign-in')
  const [address, setAddress] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(true)
  const [problem, setProblem] = useState<string | null>(null)
  const [sent, setSent] = useState(false)

  useEffect(() => {
    dialog.current?.showModal()
    // Loaded now, not on the click: browsers block a pop-up that opens long after a click.
    loadFirebase(config)
      .catch(() => setProblem('Could not load the sign-in service.'))
      .finally(() => setBusy(false))
  }, [config])

  const run = async (action: () => Promise<unknown>, signsIn: boolean) => {
    setBusy(true)
    setProblem(null)
    setSent(false)
    try {
      await action()
      if (signsIn) {
        // Signed in either way: a handover that failed is tried again on the next visit.
        await handOver().catch(() => undefined)
        onSignedIn()
      } else setSent(true)
    } catch (error) {
      const code = (error as { code?: string }).code ?? ''
      if (!CANCELLED.has(code)) {
        setProblem(REASONS[code] ?? (code ? `Sign-in failed (${code}).` : String(error)))
      }
    } finally {
      setBusy(false)
    }
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    void run(async () => {
      const firebase = await loadFirebase(config)
      const enter = mode === 'create' ? firebase.createAccount : firebase.withEmail
      await enter(address.trim(), password)
    }, true)
  }

  return (
    <dialog ref={dialog} className="sign-in" onClose={onClose}>
      <h3>{mode === 'create' ? 'Create an account' : 'Sign in'}</h3>
      <p className="muted small">
        Your conversations from this browser move to your account, and you can read them on any
        device.
      </p>
      <button
        type="button"
        disabled={busy}
        onClick={() => void run(async () => (await loadFirebase(config)).withGoogle(), true)}
      >
        Continue with Google
      </button>
      <form onSubmit={submit}>
        <label>
          Email
          <input
            type="email"
            autoComplete="email"
            required
            value={address}
            onChange={(event) => setAddress(event.target.value)}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete={mode === 'create' ? 'new-password' : 'current-password'}
            required
            minLength={6}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        {problem && (
          <p className="error small" role="alert">
            {problem}
          </p>
        )}
        {sent && (
          <p className="ok small" role="status">
            If this address has an account, a link to reset its password is on its way.
          </p>
        )}
        <div className="actions">
          <button type="submit" disabled={busy}>
            {mode === 'create' ? 'Create account' : 'Sign in'}
          </button>
          <button type="button" className="quiet" onClick={() => dialog.current?.close()}>
            Stay a guest
          </button>
        </div>
      </form>
      <div className="actions small">
        <button
          type="button"
          className="link"
          onClick={() => {
            setMode(mode === 'create' ? 'sign-in' : 'create')
            setProblem(null)
          }}
        >
          {mode === 'create' ? 'I already have an account' : 'Create an account instead'}
        </button>
        {mode === 'sign-in' && (
          <button
            type="button"
            className="link"
            disabled={busy || !address.trim()}
            onClick={() =>
              void run(async () => (await loadFirebase(config)).resetPassword(address.trim()), false)
            }
          >
            Forgot the password?
          </button>
        )}
      </div>
    </dialog>
  )
}
