import { useEffect, useRef } from 'react'
import type { SavedPassage } from './api/client'

/** The saved text of one cited passage, in a modal dialog, with a link to the live page. */
export function SourcePanel({
  passage,
  onClose,
}: {
  passage: SavedPassage | null
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current
    if (!element) return
    if (passage && !element.open) element.showModal()
    if (!passage && element.open) element.close()
  }, [passage])
  return (
    <dialog ref={dialog} className="source" onClose={onClose}>
      {passage && (
        <>
          <h3>{passage.page_title}</h3>
          {passage.heading_path.length > 0 && (
            <p className="muted">{passage.heading_path.join(' › ')}</p>
          )}
          <blockquote>{passage.text}</blockquote>
          <p className="muted small">
            Saved text, collected {new Date(passage.collected_at).toLocaleDateString()} ·{' '}
            {passage.language}. The live page may have changed since.
          </p>
          <div className="actions">
            <a href={passage.page_url} target="_blank" rel="noreferrer">
              Open the live page
            </a>
            <button type="button" className="quiet" onClick={onClose}>
              Close
            </button>
          </div>
        </>
      )}
    </dialog>
  )
}
