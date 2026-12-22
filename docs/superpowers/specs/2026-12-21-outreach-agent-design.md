# Outreach agent: design and build plan

Approved by Nitin on 21 Dec 2026. Source: Masters' Union AIAS Session 4, "The Agent That Reads Replies and Books the Meeting".

## What it's for

The lead desk stops at a drafted email. This adds what Session 4 calls "everything after send": a person approves and
sends the first email, then an agent reads each reply and books a 15-minute meeting, or hands over to a person.

- **Goals:** drafts written from evidence, one-click approve and send, replies handled without a person when the answer is clear.
- **Not included:** follow-up nudges, rescheduling a booked meeting (handed to a person), learning from past edits.
- **It has failed if** it emails a real prospect by accident, double-books, or says "confirmed" with no invite behind it.

## Approaches

| Way | Trade-off |
|---|---|
| **LangGraph (picked)** | Session 4's choice for Sequence 2: linked state values, loop-backs, retries with memory |
| Hand-written loop | Fewer parts, but we maintain the loop, the state discipline and the caps |
| Fixed pipeline | Can't handle a reply nobody predicted |

LangGraph runs the loop; the official Anthropic SDK makes the model calls. State is one row per lead in the desk's own
storage, not a LangGraph checkpointer, which would need a separate database connection string.

## Session 4's five decisions

**1. Tools** (`leaddesk/agent.py`; every description says what, when, when not, and what it returns)

| Tool | Does |
|---|---|
| `check_calendar(start or null)` | One time: free, busy, outside_hours, too_soon or too_far. Always returns open times to offer. |
| `propose_times(message, times)` | Emails up to three open times on the thread |
| `book_meeting(start)` | Rechecks the time, creates the invite with a Meet link, then sends a short confirmation |
| `update_crm(outcome, note)` | Records "not interested" and stops. After a booking, code does this itself. |
| `ask_human(reason)` | Hands over |
| `keep_waiting(reason)` | The message needs no answer |

**2. State:** `reply_status`, `calendar_checked`, `times_proposed`, `reply_round`, `meeting_status`, `crm_logged`.

**3. Edges:** `decide → act → decide …` until a tool ends the turn. A counter-proposal arrives as a new reply and goes
back through `check_calendar`. Caps: 8 model steps per reply, 2 proposals per lead.

**4. Retry table**

| Step | Passing fault (timeout, 429, 5xx) | Lasting fault |
|---|---|---|
| Check calendar | 3 tries, then hand over | Hand over |
| Send proposed times | 2 tries, then hand over (the conversation depends on it) | Hand over |
| Book meeting | 3 tries, then hand over | Stop, hand over |
| Send confirmation | 2 tries, then skip (the invite already told them) | Skip |
| Update CRM | 2 tries, then hand over | Hand over |

**5. Framework:** LangGraph.

## Rules held by code, not the prompt

- The recipient is fixed when the first email goes out. No tool takes an address.
- Test mode is on by default: every email and invite goes to `OUTREACH_TEST_INBOX`. With no inbox set, nothing sends.
- Times are written into emails by code, and only times the calendar just showed as open.
- Messages the model writes may not contain links and are length-capped.
- Book first, then confirm.
- Trying again never repeats an action: the calendar event ID is derived from the lead and time, and after a send
  times out the code looks for the email before resending.
- One worker per conversation at a time (a lock on the row).
- Bounces, replies from someone else, replies after booking, and you writing in the thread yourself all go to a person.
- Automatic replies (out of office) are ignored. After 14 days of silence the lead is closed as no reply, or goes
  to a person if we had already offered times.

## Build order

1. `clients.py`, `feeds.py`: Tavily replaces Google News; headline matching ignores capitals.
2. `llm.py`, `draft.py`: Claude writes the draft from the quotes; the template is the fallback.
3. `google.py`: Gmail and Calendar. `google_login.py`: one-time sign-in helper.
4. `store.py`, `supa.py`, `schema.sql`: `outreach` table with the lock.
5. `agent.py` (graph and tools), `outreach.py` (send, check replies, resolve).
6. `api.py`: `GET /outreach`, `POST /leads/{id}/send`, `POST /outreach/check`, `POST /outreach/{id}/resolve`.
7. Dashboard: Approve and send, Meetings tab.
8. Tests at every step with stand-ins for Google and Claude; READMEs.

## Added on 22 Dec 2026

New constraints from Nitin: HubSpot as the CRM, our own scraper, Google News RSS in the feed, all built test-first.

- **HubSpot** holds leads (companies), contacts and deals; `update_crm` writes there. Supabase keeps only run logs, seen
  companies and conversations, because HubSpot has no way to lock a record while the agent works on it.
- **Scraper** replaces the paid page readers. Tavily stays for news and for finding a company's site; without it, the
  obvious addresses are tried and checked against the news story.
- **Google News RSS** runs alongside Tavily, TechCrunch and Inc42.

## Changed on 22 Dec 2026: no Google, no Claude

- **Resend** sends the emails and receives the replies, each conversation on its own address. **The invite** is a calendar
  file in the confirmation email, so "book" and "confirm" are one step. Google sign-in is gone.
- **Groq** (gpt-oss-120b, free plan) replaces Claude. Its tool arguments aren't guaranteed to fit, so code checks them.
- **Reviews** are stored on the server. Learning and Rubrics show real counts, and past corrections go into the next draft.

## Changed on 22 Dec 2026: HubSpot books the meetings

- `scheduling.py` reads open times from a HubSpot scheduling page and books on it. Our own rules (hours, notice, 30 days,
  meetings booked earlier) still apply on top. The calendar file stays as the way without a page.
- HubSpot has no way to make a repeated booking safe. Retry table, `book_in_hubspot`: two tries, the second only after the
  slot is seen to be still open. Slot gone and no answer, or a crash halfway: a person checks the calendar.
- A booking that reached no calendar (`isOffline`) is never announced to the prospect.

## Added on 22 Dec 2026: research on the person, and labels on edits

- `person.py` is the diagram's "Research PoC": findings about the contact's work, each with a checked quote and its source.
  A failed search never stops a run or a rewrite, and is tried again at the next rewrite.
- `reviews.label` is "Capture": what a person changed (hook, angle, cta and so on), stored with the before-and-after pair and
  shown to the model before the next draft. Labelling happens after the email is sent, and can't make a send look failed.
