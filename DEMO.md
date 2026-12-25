# Demo and code walkthrough

About 12 minutes of demo and 10 of code. Every question below was tried on the current data.

## Before the meeting

1. Start Docker, then `docker compose up -d --wait`, and open <http://127.0.0.1:8000>.
2. Under **Dataset** the index says "ready". If the browser holds no data, press **Use the
   current data**.
3. Sign in, so that the operator's sections (chart, all questions, refresh) show.
4. Ask three questions: a fee, a comparison, an ATM. After a start the database reads everything from
   disk, and the very first answer can take over ten seconds.
5. Keep the Mac awake and online: answers need OpenAI. After it slept, Docker's clock can be minutes
   behind, and a sign-in is then refused; restarting Docker Desktop corrects it.

## The demo

| | Do | Say |
|---|---|---|
| 1 | Show **Dataset**: file, checksum, characters used | The upload is kept in the browser's local storage, as the brief asks. A 19 MB export fits in 2.4 of Chrome's 5 million characters, compressed and packed. Chat opens only when the server has indexed it |
| 2 | Ask `TamKart Classic kredit kartında komissiya nə qədərdir?`, then open a citation | The answer comes only from the uploaded data. The citation opens the text as it was collected, with its date |
| 3 | Ask `Bəs illik faizi?` | A follow-up is understood from the conversation |
| 4 | Ask `Bankin VOEN-i nedir?` | Typed without Azerbaijani letters. Keyword search ignores them on both sides |
| 5 | Pick two cards under **Compare** | Every cell cites its own card's page. What the bank does not state is shown as not found, never guessed. The table is in the language of the chat |
| 6 | Ask `Xırdalanda cash-in bankomat haradadır?` | Code finds the branches and distances; the model only recognises the question. A shared position is used once and never stored |
| 7 | Ask `Who will win the football World Cup?` | No source, no answer |
| 8 | Show **Interactions** and **Recent questions** | Questions, answers and times are stored and charted by outcome |
| 9 | Point at **Refresh from ABB**, without pressing it | It collects the site again in the background, 25 to 60 minutes. New chats can use the new data, old ones keep theirs |

If OpenAI does not answer, the page says so and the question is recorded as failed. Show the
stored conversations and the Langfuse traces instead.

## The code

| Topic | Where |
|---|---|
| Two services that talk JSON, one set of contracts | `packages/contracts`, `services/api/src/abb_api/rag_client.py` |
| Scraper: reads the CMS data inside the pages, and the site's own runtime sources | `scraper/src/abb_scraper/` |
| Search: meaning and keywords per language, merged by rank | `services/rag/src/abb_rag/retrieval.py`, `lexical.py` |
| Answer: a bounded tool loop, then checks in code | `services/rag/src/abb_rag/answering.py`, `comparison.py` |
| Browser storage | `frontend/src/storage.ts` |
| Who may see what | `services/api/src/abb_api/identity.py` |
| How choices were measured | `scripts/compare.py`, `eval/`, [decision log](./DECISION_LOG.md) |

## Questions to expect

- **Why pgvector and not FAISS or Chroma?** One store holds text, vectors, keyword index and
  snapshots, so a citation and its vector cannot drift apart. At 20,000 passages an exact search
  takes a fraction of a second.
- **How do you know it does not make things up?** An answer without a valid citation is
  replaced. A table cell must cite its own card and be the right kind of value. That proves a source
  was cited, not that it supports every word: the 7% below are what remains.
- **How good is it?** On 60 questions that nothing was tuned on, 83% of answers had every
  expected fact and 7% were wrong. The first scores were near 100%, on questions the system had
  been tuned with; a separate set showed they were too good. Most mistakes come from pages of
  the bank that disagree, or from old news.
- **What would you do next?** Prefer a product page over an old news item when they disagree,
  and match English and Russian questions better to pages that exist only in Azerbaijani.
