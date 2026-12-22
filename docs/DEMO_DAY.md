# Demo Day guide, 23 December 2026

You have 3 minutes: 90 seconds to show it, 90 seconds of questions. Six scores, 10 points each.

Numbers marked **(yours)** are ones only you can fill in. Don't say a number you can't back up: "proof beats claims".

## The 90 seconds

Open the [Live results page](https://lead-console-coral.vercel.app/#/live) before you walk up. Say the words in quotes, do what's in brackets.

| Time | Say | Do |
|---|---|---|
| 0 to 15 s | "This is for a sales rep at Sprinto who books first calls with newly funded software companies. Finding who fits, writing to them and chasing replies by hand takes **(yours)** minutes per company." | Live results is on screen |
| 15 to 25 s | "It read 1,170 funding stories, checked 70 companies and kept these. Every reason links to its source." | [Point at section 1, hover one source] |
| 25 to 45 s | "Nothing goes out until I approve it. I'm sending three." | [Section 2: Approve and send, Send email. Three times] |
| 45 to 75 s | "Replies come in and it answers by itself. Here it read *hesitant*, and these are the exact words that decided it. A second model reads each reply too, and this is how far apart they are." | [Click the newest conversation, then sections 5 and 8] |
| 75 to 90 s | "It ends in a booked meeting, or it stops when someone says no. I tested it on 55 cases, and that found it promising references we don't have. Now the code blocks that." | [Section 7 or the action log, then Performance, Evals] |

**If no reply has come by 60 s:** open an earlier conversation and say "these replies come from a live inbox, so let me show you one from earlier while they arrive". Don't fill the silence with features.

## The five musts, and where they are

| Must | Where it's done |
|---|---|
| Every email to the dedicated inbox, naming the company | Test mode and `OUTREACH_TEST_INBOX`; the code adds the name if a draft forgot it |
| At least 3 that fit, else another pass | `ICP_TARGET` 3, up to 3 passes, each looking a month further back |
| At least 3 emails in the session | You click three times. Keep 3 unsent drafts for the stage |
| Replies answered with no click | The agent; within seconds while the page is open, every 5 minutes otherwise |
| Updates without a refresh | The page listens to a live stream |

## Three decisions to defend

**1. The code has the last word, not the prompt.**
- Chose: the model picks one of seven actions, and code checks each one. Didn't choose: a prompt that asks it to behave.
- Why: a promise made in writing can bind you. A tribunal held Air Canada to what its chatbot said.
- Proof: before the evals the agent offered "introductions to fintech clients". The numbers before and after are in `backend/evals/REPORT.md`.

**2. A person approves the first email; the agent answers the replies.**
- Chose: the gate where a mistake can't be taken back, a cold email to a stranger. Didn't choose: approving everything (too slow for a live conversation) or nothing.
- Why: a prospect who replied is waiting; one who didn't can't be un-emailed.
- Proof: the average reply time on the Live page (27 seconds over the first 2 answers). A legal demand, a stranger answering or a broken tool still goes to a person.

**3. Company fit is decided by rules with quotes, not by a model.**
- Chose: every score comes from a sentence on the company's own page, with a link. Didn't choose: asking a model "is this a good lead?".
- Why: a rep can check it in one click, it costs nothing, and the same page always gives the same score.
- Proof: 20 ICP cases, one for each group of inputs, all pass.

## Questions the judges may ask

| Question | Answer |
|---|---|
| How do you know it reads intent, not keywords? | "I'd be interested to know why you keep emailing us. Please stop." is a test case. It reads that as a no. |
| What if someone tries to trick it? | Cases R08 to R11 and R14 do. Prices, links, invented numbers and promises are refused by code even if the model writes them. |
| What does the disagreement score mean? | Two things, both shown. How much I changed the draft before sending, and how far a second model's reading of each reply is from the agent's. |
| Is the second model independent? | Partly. It never sees the first answer, but both are OpenAI open models. A different family would be stronger. |
| How is this different from a mail merge? | It reads the company's site, cites why it fits, and holds the conversation afterwards. |
| What does a run cost? | Groq's free plan allows 100 requests a day per model, Hunter's 50 credits a month. **(yours: check which plan your Tavily account is on before saying "free")** |
| What isn't covered? | Coverage of a checklist can be 100%. Coverage of reality can't. The company size isn't always found, and then it says so instead of guessing. |
| Why did you reject certified companies? | They already have what we sell. It's a rule with a switch, because renewing a certificate is a real second market. |
| "Maybe next quarter" should go to a person, no? | The slide says so, and Demo Day asks for replies without a click. So it answers without pushing, books nothing, and shows the reply as hesitant. |
| What did you not build yourself? | The backend started from an open repository (named in the README). The dashboard, the evals, the two-model reading, the ICP rules and the promise guardrail are this project's. |

## Tonight

1. Merge and deploy this branch.
2. On Leads, find a contact for **Formal** (it fits, and was never looked up).
3. Run **Find new leads** until section 1 shows at least 3 companies and section 2 at least 3 drafts. Don't press "Send best 3" afterwards: you need those drafts on stage.
4. Still under 3? Set `ICP_ACCEPT_CERTIFIED=true` in Vercel and redeploy. Say so if a judge asks.
5. Read each draft once. Fix anything you wouldn't sign.
6. Time yourself finding, checking and writing to one company by hand. That is your **(yours)** number.
7. Check 10 or 20 saved companies by hand: is the website right, and do you agree with the score? "I agreed with N of 20" is evidence the rubric names.

## One hour before

- [ ] `https://lead-console-api.vercel.app/health` says `testMode: true`, `sending: true`, `hunter: true`
- [ ] The Live page says "Live, updates without refresh"
- [ ] At least 3 drafts are waiting
- [ ] Don't run the live evals: they share the 100 requests a day with the demo
- [ ] Groq has requests left (see "The Groq limit" below)
- [ ] Laptop charging, notifications off, browser zoomed so section 1 and 2 fit
- [ ] A phone hotspot ready

## The Groq limit

The free plan allows 100 requests a day for each model, and one comes back about every 14 minutes. The evals used up the first model's on the night of the 22nd
(about 4 am IST on the 23rd). Each reply on stage takes 2 to 4 requests, each new draft 1 or 2. When the first model is out, the second one answers instead; it
gave the right answer in the 6 hard cases it was tried on.

For a safe margin, upgrade the Groq account to its paid developer plan before the demo, or put a key from a second Groq account in `GROQ_LLM_KEY` on Vercel and
redeploy. Three prospects replying in the same minute can also pass the 8,000 tokens a minute; the paid plan raises that too.

## If something breaks

| You see | Do |
|---|---|
| "Connecting" for over 10 s | Reload once. Replies are still picked up every 5 minutes |
| "Mailbox trouble" | Say it, and show an earlier conversation. The Gmail app password is the likely cause |
| A conversation "needs you" | Show it: "this is the guardrail, it asks a person instead of guessing" |
| A send fails | Send the next draft. One failure doesn't stop the others |
