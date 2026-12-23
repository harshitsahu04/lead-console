# Lead console

A working desk for outbound sales: it finds newly funded Series A to C software companies, scores them, finds the right person,
drafts the email, waits for your approval, then an agent answers replies and books the meeting.

- `backend/`: the FastAPI pipeline and agent, taken from [thatquietkid/sprinto-lead-desk](https://github.com/thatquietkid/sprinto-lead-desk)
  at commit `a32145c`. Added here: `demo.py`, and `POST /leads/{id}/contact`, which looks for a saved lead's contact again or takes one you type in. In `supabase/reply-check.sql`, put in your own backend's address.
- `dashboard/`: a new React dashboard, written for this repo. It uses nothing from the original dashboard.
- `docs/`: the original design notes for the agent.

## Try it without any keys

Needs Python 3.12+ and Node 22.12+. In one terminal:

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python demo.py
```

In another:

```bash
cd dashboard
npm install
npm run dev
```

Open http://localhost:5173. The companies are invented and nothing leaves your computer. Approve a draft and wait:
the pretend prospect answers after a few seconds, and the real agent code offers times and books the call.

## Use it for real

1. Copy `backend/.env.example` to `backend/.env` and fill in the keys. `backend/README.md` explains each one.
2. Start the backend with `uvicorn leaddesk.api:create_app --factory --port 8000` instead of `demo.py`.
3. If the backend is somewhere else, put its address in `dashboard/.env.local` as `VITE_LEADS_API`, and add the dashboard's
   address to `ALLOWED_ORIGINS` in the backend's settings.

Leave `OUTREACH_TEST_MODE` on until you mean to email real people. API keys belong in the backend only.

## Screens

| Screen | What it is for |
|---|---|
| Today | What needs you, how far leads got, next meetings, activity |
| Shortlisting | Every company the searches looked at, and why each was chosen, borderline or turned down. Pick one search to see only the companies it scraped; a running search lists them as it goes |
| Leads | Every company with its score, the quotes behind it, and the contact |
| Drafts | Edit, approve, reject or rewrite. Decided drafts show what changed |
| Conversations | Email threads, what the agent made of each reply, handovers, meetings |
| Performance | Results, email tracking, searches and their API cost, and what your edits taught the drafts |

The strip next to each score shows the six signals. Each block is as wide as its weight and filled as far as the evidence goes.

## Differences from the original dashboard

- After a search, the best drafts are sent only when you press the button. The original sent them by itself in test mode.
- The desk key is asked for only when the backend wants one.

## Licence

The MIT licence in this repo covers `dashboard/`, `backend/demo.py` and the additions listed above. The rest of `backend/`, and `docs/`, belong to the authors of
sprinto-lead-desk; ask them before reusing those.

## Checks

`cd backend && pip install -r requirements-dev.txt && python -m pytest -q`, and `cd dashboard && npm test && npm run build`.
GitHub Actions runs both on every push.
