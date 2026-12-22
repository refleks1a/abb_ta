import { useState } from 'react'
import type { FirebaseConfig, Me } from './api/client'
import { signedInEmail } from './session'
import { SignIn } from './SignIn'

/** The header's account corner: sign in as a guest, or the account and its ID. */
export function Account({
  config,
  me,
  onSignedIn,
  onSignOut,
}: {
  config: FirebaseConfig
  me: Me
  onSignedIn: () => void
  onSignOut: () => void
}) {
  const [open, setOpen] = useState(false)
  const [copied, setCopied] = useState(false)
  if (!me.user_id) {
    return (
      <div className="account">
        <span className="muted small">Guest</span>
        <button type="button" onClick={() => setOpen(true)}>
          Sign in
        </button>
        {open && (
          <SignIn
            config={config}
            onClose={() => setOpen(false)}
            onSignedIn={() => {
              setOpen(false)
              onSignedIn()
            }}
          />
        )}
      </div>
    )
  }
  const id = me.user_id
  const copy = () =>
    navigator.clipboard.writeText(id).then(
      () => setCopied(true),
      () => setCopied(false),
    )
  return (
    <details className="account-menu">
      <summary>
        {signedInEmail() ?? 'Account'}
        {me.operator && <span className="badge">Operator</span>}
      </summary>
      <div className="menu">
        <p className="muted small">Account ID</p>
        <p>
          <code>{id}</code>
        </p>
        <div className="actions">
          <button type="button" onClick={() => void copy()}>
            {copied ? 'Copied' : 'Copy ID'}
          </button>
          <button type="button" onClick={onSignOut}>
            Sign out
          </button>
        </div>
      </div>
    </details>
  )
}
