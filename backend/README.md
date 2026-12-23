# Sprinto lead desk: backend

Finds newly funded Series A to C B2B software companies, reads their sites, scores them on the six
Session 2 signals, finds the right person to email and writes a first draft. After a person approves and
sends it, an agent reads the replies and books the meeting (Session 4).

```
news (Tavily, Google News RSS, TechCrunch, Inc42) → shortlist → website → 5 pages max (our own scraper)
          → six signals with quotes → band → contact (Apollo or Hunter) → draft email (Groq) → HubSpot → GET /leads

you approve → Resend → reply → agent: check calendar / offer times / book / close / ask you
```

## Run it

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then paste your keys into .env
uvicorn leaddesk.api:create_app --factory --port 8000
```

Then point the dashboard at it: in `dashboard/.env.local` put `VITE_LEADS_API=http://localhost:8000`,
run `npm run dev`, and press Find new leads. Ten companies take a few minutes.

No keys yet? `python demo.py` runs this same backend with made-up companies and a pretend mailbox.

Tests use recorded-style responses, so they need no keys or network: `python -m pytest -q`. Lint with `python -m ruff check .`
(both come with `pip install -r requirements-dev.txt`); GitHub runs both on every push.

## Where things are

| In `leaddesk/` | What it does |
|---|---|
| `api.py` | The HTTP API the dashboard reads |
| `pipeline/` | A run: the news (`feeds`), the contact (`contact`), research on them (`person`), and the Tavily, Apollo and Hunter clients (`clients`) |
| `scraper/` | Companies' own sites: finding the site (`website`), fetching pages (`scraper`), scoring what they say (`evidence`) |
| `drafts/` | Writing the first email (`draft`) and learning from what people change (`reviews`) |
| `agent/` | Conversations with prospects (`outreach`), the agent that answers them (`agent`), and meetings (`scheduling`, `calendar_`, `times`) |
| `mail/` | Sending and reading email: Resend (`mail`) and Gmail (`gmail`) |
| `storage/` | SQLite (`store`), Supabase (`supa`) and HubSpot (`hubspot`) |
| `config.py`, `llm.py`, `rubrics.py` | Settings, the language model and the scoring rules, used by all of them |

## What each stage does

| Stage | Source | Rule (Session 2) | Cost |
|---|---|---|---|
| 1. News | Tavily news search (6 searches), Google News RSS (4 searches), TechCrunch venture feed, Inc42 feed | Series A to C, B2B software, not consumer; companies already seen are skipped | 6 Tavily credits a run |
| 2. Website | Tavily search, first result that isn't a news or data site and carries the company's name; otherwise the obvious addresses (`name.com`, `.ai`, `.io` …) | A guessed address must name the company and share words with the news story. No match: skipped and logged | 1 Tavily credit, or free |
| 3. Pages | Homepage, then security or trust, careers, customers or pricing (links from the homepage first) | 4 fetches beyond the homepage; a named SOC 2 or ISO 27001 certification stops the reading | Free |
| 4. Score | Keyword rules per signal, each verdict quoting the sentence and its URL | 70+ qualify, 40–69 review, under 40 drop | — |
| 5. Contact | Apollo and Hunter in turn, on the company's domain with the ladder's titles; the other steps in when one fails, finds nobody or has no email | Highest rung; under 50 people go to CTO or founder; nobody: human triage. Only for qualify and review | Apollo: search free, email 1 credit (qualify only). Hunter: 1 credit a search, emails included |
| 6. Draft | gpt-oss-120b on Groq, from the evidence quotes and your past corrections; a template if there's no key or the call fails | Only when there's a contact with an email | Free, 100 requests a day |

No key is required to run it: without Tavily the RSS feeds supply the news, and without Apollo or Hunter there are no contacts or drafts.

## The scraper

`leaddesk/scraper/scraper.py` is our own: it fetches pages and turns the HTML into text and links, using only Python's standard HTML
parser. It names itself, obeys robots.txt and Crawl-delay, tries a slow or busy site once more, stops at 3 MB, and only talks
to public addresses. It doesn't run JavaScript, so a site that is blank without it is skipped, and so is one that refuses bots.

## HubSpot

| In the desk | In HubSpot |
|---|---|
| A scored company | Company, with score, band, funding round and outcome |
| The decision-maker, once their email is known | Contact, linked to the company |
| Email sent, or not interested | The contact's lead status: Attempted to contact, or Unqualified |
| Meeting booked | Deal in "Appointment scheduled", linked to both; lead status Open deal |

Leads live in HubSpot. Run logs, companies already looked at and the agent's conversations stay in Supabase (or SQLite),
because the agent needs a lock HubSpot doesn't have. In test mode deals are named "[Test] …" and the contact's status
isn't touched, since that person was never emailed.

**Set it up**

1. In HubSpot, open Development > Keys > Service keys, and create a key with these scopes: `crm.objects.companies`,
   `crm.objects.contacts` and `crm.objects.deals` (read and write for each), `crm.schemas.companies.write` and
   `crm.schemas.deals.write`. (Private apps can't be created any more since 26 Oct 2026.)
2. Put it in `.env` as `HUBSPOT_SERVICE_KEY`.
   On first use the backend adds the lead desk's fields to HubSpot and copies over the leads it already had.

## API

- `GET /health`: which keys are set, and whether a run is going
- `GET /leads`: every lead so far, newest first, in the dashboard's `Lead` shape
- `POST /runs`: start a run in the background (409 if one is going)
- `GET /runs/latest`, `GET /runs/{id}`: status, counts and the log
- `GET /outreach`: every conversation, and which settings are still missing for sending
- `POST /leads/{id}/send` `{subject, body}`: sends an email a person approved
- `POST /leads/{id}/email` with `{name}`: that person's address at the company, from Hunter's Email Finder (1 credit when it finds one). Saves nothing
- `POST /leads/{id}/contact`, empty or `{name, title, email}`: finds a saved lead's contact again, or takes yours, then writes the draft
- `POST /outreach/check`: reads new replies and lets the agent act
- `POST /outreach/{id}/reply` `{text}`: you answer, and the agent takes the next reply
- `POST /inbound/{token}`: Resend calls this when a reply arrives
- `GET /reviews`, `POST /leads/{id}/reject` `{why}`, `DELETE /leads/{id}/review`: what people did with the drafts
- `GET /runs`: recent runs, when they finished, why they failed and their numbers. Besides totals, the numbers say what each step cost and brought, such as `pages/careers/notFound`, `contact/Hunter/emails`, `news/Inc42/shortlisted`, and `ms/draft` (time in all) with `times/draft` (how often)
- `POST /outreach/{id}/resolve` `{action: "resume" | "close"}`: after a person dealt with a handed-over conversation

## Sending and booking

The agent (`leaddesk/agent/agent.py`, on LangGraph) runs once per reply. The model picks one of seven tools, the code runs it,
and Session 4's six state fields are saved after every reply. The design and the retry table are in
`docs/superpowers/specs/2026-12-21-outreach-agent-design.md`.

| Reply | What happens |
|---|---|
| Interested, no time | Offers up to three open times |
| Names or picks a time | Checks the calendar, then emails an invite for 15 minutes with a video link, or offers other times |
| Not interested | Recorded and closed, no email |
| A question, a colleague, a later month, or something unclear | Answered from `leaddesk/agent/facts.py`; for prices and anything not in there it offers a call |
| Moving or cancelling a meeting, a legal demand, a complaint, two rounds without a time, or six answers | Handed to you in the Meetings tab |
| Out of office | Ignored |
| Bounce, someone else, or a declined invite | Handed to you |
| Nothing for 14 days | Closed as no reply, or handed to you if we had offered them times |

**What the agent may say.** Check `leaddesk/agent/facts.py`: it's all the agent knows about Sprinto. The code refuses links, amounts of
money, and numbers that aren't in the facts or the prospect's own message. Every draft and agent email names the company.

**Within seconds.** While a dashboard is open it reads `GET /outreach/stream`. The backend then keeps the Gmail mailbox open, looks for
new mail every 2 seconds and streams each change. With no dashboard open, `reply-check.sql` still looks every 5 minutes. A tab
you haven't looked at for 15 minutes stops listening until you come back.

**After a run, in test mode,** the dashboard offers a button that has the backend send the best 3 drafts (`AUTO_SEND`; 0 hides it): that run's companies
first, then by score. The others wait in Review. With `OUTREACH_TEST_MODE=false`, a person sends every first email.

**How it fits together.** Every conversation gets its own reply address, so an answer always finds its way back. Resend calls
the backend when one arrives. The invite is a standard calendar file, so no calendar account is needed. The agent avoids the
meetings it has booked, and your own too if you set `CALENDAR_ICS_URL`. Every send carries a key Resend remembers for 24 hours,
so trying again never emails anyone twice.

**Booking through HubSpot.** With `HUBSPOT_SERVICE_KEY` set and a scheduling page in HubSpot, the agent reads your open times
from that page and books on it: the meeting lands on your connected calendar and on the contact in HubSpot, with a video link,
and your calendar sends the invite. To set it up:

1. HubSpot > Meetings: connect your calendar, and give your scheduling page a 15-minute option, a video app, your hours and
   time zone, and at least 5 weeks of booking ahead.
2. Add `scheduler.meetings.meeting-link.read` to the service key.

Your default page is used; name another in `HUBSPOT_MEETING_PAGE` (the end of its link), or set it to `off`. Without a page or
the permission, the calendar-file invite above is used. If your calendar gets disconnected, or HubSpot doesn't say whether a
booking worked, the conversation comes to you instead of risking a double booking.

**Set it up with your own Gmail** (simplest: no domain needed, and it can email anyone)

1. Turn on 2-Step Verification, then create an app password at
   [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords).
2. Set `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD`, plus `GROQ_LLM_KEY`, and redeploy.

Replies come back to a plus address of yours (`you+payrail-1a2b@gmail.com`). A reply that went to your plain address is found too, if it
answers an email the app sent, and so is one that landed in Spam. No other mail is opened (for mail from the same sender only a few header lines are read), and nothing
is marked as read, but the app password itself could open the whole mailbox, so treat it like your real one. Gmail allows
about 500 emails a day and dislikes bulk mail.

**Or with Resend**, used when Gmail isn't set: `RESEND_API_KEY` (sends) and `RESEND_FULL_ACCESS_API` (a Full access key, reads
replies), and `REPLY_DOMAIN`, the `<id>.resend.app` address under Emails > Receiving. To email anyone but yourself, verify a
domain at [resend.com/domains](https://resend.com/domains) and set `EMAIL_FROM` to an address on it.

**Who gets the emails.** While `OUTREACH_TEST_MODE` isn't `false`, everything goes to `OUTREACH_TEST_INBOX`. Change that setting
and redeploy to use another address; conversations that have started keep the old one. In test mode, anyone at the test inbox's own company domain
may answer, but not strangers who share a public mail provider such as Gmail.

**About the person.** For each lead that qualifies, two Tavily searches (news from the last year, and the web) look for the contact's
name with the company's. The model picks up to three work-related findings, and each is kept only if its quote is really in the
source. Social networks aren't read. Apollo's answer adds their headline, time in the role and last job at no extra cost.
Leads found before this get it when you press "Rewrite with AI".

**Learning.** Approvals, edits and rejections are kept with the reason given. Each edit or rejection is labelled with what changed:
hook, angle, cta, proof, tone, length or accuracy. If the model can't answer, plain rules label an edit's hook, ask and length. The five corrections most like a new lead (same
role first, then same stage) go to the model before it writes the draft.

**Reading the replies.** Once the agent has dealt with a reply, two models label it on their own (`agent/reading.py`): interested, needs
more info, hesitant or not interested, with a reason and the words that decided it, kept only if they are really in the reply. `GROQ_SECOND_MODEL`
is the second one. The disagreement score is how far apart the two labels are in that order, from 0 to 1. It is only shown; the agent doesn't use it.
It takes one request to each model per reply, and replies from before this are labelled at the next checks.

**Who fits.** On top of the score, Session 5's ICP rules (`rubrics.icp`): Series A to C, B2B software, not certified yet, and 50 to 200 people, with 40 to
250 still close enough. The size comes from a search result about the company and is said to be unknown when none has it. The rules are applied
each time leads are read, so saved ones follow a change. `ICP_ACCEPT_CERTIFIED=true` lets certified companies in again. A company that told us no is
never written to again, under any name.

**When Groq is busy.** The free plan counts 100 requests a day and 8,000 tokens a minute for each model. When the first model is at its limit the second one
answers instead of keeping a prospect waiting. What the agent may do is checked in code either way.

**Evals.** `python -m evals.run` runs 59 cases that need no model, and `--live` 18 replies through the real models, with the second one as a judge.
Results by severity are in `evals/REPORT.md` and on the dashboard under Performance, Evals. A failed critical case makes it exit with 1.

**Test mode** is on unless `OUTREACH_TEST_MODE=false`. A conversation keeps the address it started with, so turning test
mode off never moves a test conversation to the real person.

## Limits to know

- For meetings booked through HubSpot, a declined invite shows on your calendar, not in the Meetings tab.
- The agent doesn't reschedule booked meetings or send follow-up nudges.
- Scoring is keyword rules, not an AI model, so it can miss things a reader would catch; every verdict
  carries its quote so you can check it in the dashboard.
- Apollo's search hides last names until an email is revealed; leads in the review band show the
  shortened name.
- Hunter doesn't give the company's size, so the "under 50 people" rule and the headcount only apply when Apollo found the contact.
  It returns at most 10 people a search, so a larger company's best contact can be missed.
- Session 2's ladder says "public sources only, no LinkedIn". Apollo is a contact database built partly
  from professional profiles, so mention that choice if you present the project.
- The feeds' addresses and the Tavily, HubSpot, Apollo and Hunter calls follow their docs as of Dec 2026.

## On Vercel

`app.py` is the entrypoint and `vercel.json` sets the region (Mumbai) and the 5-minute limit. Set these in the
Vercel project's environment variables:

- `TAVILY_API_KEY`, `HUBSPOT_SERVICE_KEY`, `APOLLO_API_KEY`, `GROQ_LLM_KEY`
- For sending: `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD` (or the Resend settings),
  `OUTREACH_TEST_INBOX`, and `OUTREACH_TEST_MODE=false` only when you're ready to email real people
- `SUPABASE_URL` and `SUPABASE_SECRET_KEY` (Supabase project settings, API keys): run logs and conversations are
  stored in Supabase because a Vercel function keeps no files between requests
- `DESK_KEY`: a passphrase you choose; every route but `/health` needs it, because leads hold real people's
  names and emails and a run spends your credits
- `PUBLIC_ACCESS=true` (optional): turns that check off, so anyone with the address can read the leads, spend
  credits and send email from your account
- `ALLOWED_ORIGINS`: the dashboard's URL

A run wants 3 companies that qualify and have an email (`ICP_TARGET`). With fewer, it makes another pass over new companies, up to 3 passes
(`MAX_PASSES`), looking a month further back each time the news runs out. More passes use more Tavily, Apollo and Hunter credits.

On Vercel, `POST /runs` waits for the run to finish instead of working in the background, and a run stops
starting new companies after about 230 seconds (`TIME_BUDGET`); the rest wait for the next run. Three companies are
handled at the same time (`COMPANIES_AT_ONCE`); with more, Groq's free limit of 10 requests a minute slows the drafts down.

The Supabase tables (`runs`, `leads`, `seen`, `outreach`, `reviews`) are in `supabase/schema.sql`. If the first three already exist,
run only the parts for the others. With HubSpot connected, `leads` is no longer written to. `supabase/reply-check.sql` looks for
replies, bounces and silence every 5 minutes.
