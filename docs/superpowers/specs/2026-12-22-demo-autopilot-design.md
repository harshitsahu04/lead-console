# Demo autopilot: design and plan

Approved in chat on 22 Dec 2026.

**Why.** A live demo in which the agent finds companies, emails them, answers the replies and books meetings on its own, while the
dashboard shows it happening. All mail goes to one inbox. Today that inbox stays as it is; for the demo, `OUTREACH_TEST_INBOX`
becomes `info@dayoneconsulting.in` on Vercel, followed by a redeploy. Nothing in the code names either address.

## What it does

1. **Company name.** Every draft, every automatic email and every agent reply names the company in its body. When the model leaves it out,
   the code adds "This is about Sprinto for <company>." after the greeting. An answer a person types still goes out as typed.
2. **Prospects.** A run wants `ICP_TARGET` (3) companies that score 70 or more and have a contact email. While it has fewer, it makes
   another pass over new companies, three passes at most, each reaching a month further back when the news it has runs out. The bar never
   moves, and a run that falls short says so. `TIME_BUDGET` covers all passes.
3. **Sending.** After a run the dashboard asks for `POST /runs/{id}/dispatch`. In test mode only, it sends the best `AUTO_SEND` (3) waiting
   drafts: this run's companies first, then by score. A draft that fails makes way for the next. Asking twice for one run never sends more.
   Automatic sends aren't recorded as reviews, because nobody reviewed them and Learning would count them as perfect drafts.
4. **Replies.** A new tool, `send_answer`, answers from `agent/facts.py`. The code refuses links, currency signs and any number that
   isn't in the facts or the prospect's own message. After 6 answers a person takes over. After a booking the agent can still answer, but not rebook.
   A person still gets: bounces, forged or unknown senders, changed or declined meetings, legal demands, technical failures.
   In test mode, a colleague at the test inbox's own company domain may reply too (never at a public mail provider).
5. **Live updates.** `GET /outreach/stream` holds one mailbox connection open, looks for new mail every 2 seconds, runs the agent on just
   that conversation, and streams `GET /outreach`'s answer whenever it changes. It lasts 200 seconds (Vercel stops at 300); the dashboard
   reconnects. Without a stream the dashboard polls as before.

## Approaches considered

- **Reading mail:** a held-open mailbox while the dashboard is open (chosen), a more frequent Supabase schedule (still up to a minute), or
  Resend webhooks (instant, but a new sending set-up the day before a demo).
- **Pushing to the page:** a stream from our API (chosen), or Supabase Realtime (would need read access to conversations in the browser).

## Plan

Each task is test-first and ends with its suite passing.

| Task | Files | Proven by |
|---|---|---|
| 1. Name the company | `drafts/draft.py` (`name_company(text, company)`), `agent/agent.py`, `agent/outreach.py` | `test_draft.py`, `test_autopilot.py` |
| 2. Passes | `pipeline/pipeline.py`, `config.py` (`icp_target`, `max_passes`) | `test_passes.py` |
| 3. Dispatch | `agent/outreach.py` (`Desk.dispatch(run_id)`), `api.py` | `test_autopilot.py` |
| 4. Answers | `agent/facts.py`, `agent/agent.py`, `agent/outreach.py` | `test_autopilot.py` |
| 5. Stream | `mail/gmail.py` (`listen()`), `live.py`, `api.py`, dashboard `lib/api.ts`, `App.tsx`, `MeetingsView.tsx` | `test_live.py`, `live.test.tsx` |

**Most likely to bite:** a reply arriving while its conversation is locked; the mailbox connection dropping; two tabs open at once;
the model quoting a price; a run that finds fewer than three. Each has a test.
