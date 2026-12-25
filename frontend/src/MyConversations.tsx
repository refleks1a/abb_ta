import { useEffect, useState } from 'react'
import {
  type ConversationItem,
  fetchConversation,
  fetchMyConversations,
  fetchPassage,
  type SavedPassage,
} from './api/client'
import { SourcePanel } from './SourcePanel'
import { storedTurn, type Turn } from './turns'
import { TurnView } from './TurnView'

export type Opened = { item: ConversationItem; turns: Turn[] }

const TIME = new Intl.DateTimeFormat(undefined, {
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

/**
 * The caller's own conversations, to read again. Asking more needs the same dataset in this
 * browser, as the chat only opens on an uploaded one.
 */
export function MyConversations({
  refresh,
  datasetId,
  signedIn,
  onContinue,
}: {
  refresh: number
  datasetId: string | null
  signedIn: boolean
  onContinue: (opened: Opened) => void
}) {
  const [items, setItems] = useState<ConversationItem[] | null>(null)
  const [opened, setOpened] = useState<Opened | null>(null)
  const [passage, setPassage] = useState<SavedPassage | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchMyConversations()
      .then((list) => {
        if (cancelled) return
        setItems(list.conversations)
        setError(null)
      })
      .catch((reason: unknown) => !cancelled && setError(String(reason)))
    return () => {
      cancelled = true
    }
  }, [refresh])

  const open = async (item: ConversationItem) => {
    if (opened?.item.conversation_id === item.conversation_id) return setOpened(null)
    setError(null)
    try {
      const { messages } = await fetchConversation(item.conversation_id)
      const ids = [...new Set(messages.flatMap((message) => message.cited_passage_ids))]
      // A passage that cannot be read again leaves its number without a link.
      const found = await Promise.allSettled(ids.map(fetchPassage))
      const passages = found.flatMap((one) => (one.status === 'fulfilled' ? [one.value] : []))
      const turns = messages.map((message, index) => storedTurn(-1 - index, message, passages))
      setOpened({ item, turns })
    } catch (reason) {
      setError(String(reason))
    }
  }

  if (!items && error) return <p className="error">{error}</p>
  if (!items) return <p className="muted">Loading your conversations…</p>
  if (items.length === 0) {
    return <p className="muted">Your conversations appear here once you ask something.</p>
  }
  return (
    <>
      {error && <p className="error">{error}</p>}
      {!signedIn && (
        <p className="muted small">
          Kept for this browser only. Sign in to read them on another device.
        </p>
      )}
      <ul className="conversations">
        {items.map((item) => {
          const isOpen = opened?.item.conversation_id === item.conversation_id
          return (
            <li key={item.conversation_id}>
              <button
                type="button"
                className="link"
                aria-expanded={isOpen}
                onClick={() => void open(item)}
              >
                {item.title || 'Conversation'}
              </button>
              <span className="muted small">
                {TIME.format(new Date(item.last_asked_at))} · {item.questions}{' '}
                {item.questions === 1 ? 'question' : 'questions'}
              </span>
              {isOpen && opened && (
                <div className="conversation">
                  {opened.turns.map((turn) => (
                    <TurnView key={turn.key} turn={turn} onOpen={setPassage} />
                  ))}
                  {item.dataset_id === datasetId ? (
                    <button
                      type="button"
                      onClick={() => {
                        setOpened(null) // it goes on in the chat; a copy here would fall behind
                        onContinue(opened)
                      }}
                    >
                      Continue this conversation
                    </button>
                  ) : (
                    <p className="note">
                      To ask more here, upload the dataset this conversation was based on.
                    </p>
                  )}
                </div>
              )}
            </li>
          )
        })}
      </ul>
      <SourcePanel passage={passage} onClose={() => setPassage(null)} />
    </>
  )
}
