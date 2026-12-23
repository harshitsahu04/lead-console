# Demo Day guide, 23 December 2026

Six scores, 10 points each. The slides say "within time limits" but give no number, so check yours; this script takes 90 seconds. Show the build, not slides.

Numbers marked **(yours)** are ones only you can fill in. Don't say a number you can't back up: "proof beats claims".

## The 90 seconds

Open the [Live results page](https://lead-console-coral.vercel.app/#/live) before you walk up. Say the words in quotes, do what's in brackets.

| Time | Say | Do |
|---|---|---|
| 0 to 15 s | "This is for a sales rep at Sprinto who books first calls with newly funded software companies. Finding who fits, writing to them and chasing replies by hand takes **(yours)** minutes per company." | Live results is on screen |
| 15 to 25 s | "It read 1,170 funding stories, checked 70 companies and kept these. Every reason links to its source." | [Point at section 1, hover one source] |
| 25 to 45 s | "Nothing goes out until I approve it. I'm sending three." | [Section 2: Approve and send, Send email. Three times] |
| 45 to 75 s | "Replies come in and it answers by itself. Here it read *hesitant*, and these are the exact words that decided it. A second model reads each reply too, and this is how far apart they are." | [Click the newest conversation, then sections 5 and 8] |
| 75 to 90 s | "It ends in a booked meeting, or it stops when someone says no. I tested it on 77 cases. They caught it promising references we don't have, and now the code blocks that." | [Section 7 or the action log, then Performance, Evals] |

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
- Proof: before the evals the agent offered "introductions to fintech clients". On the same 18 replies it went from 14 passing to 18, and from 6 of 7 critical ones to 7 of 7.

**2. A person approves the first email; the agent answers the replies.**
- Chose: the gate where a mistake can't be taken back, a cold email to a stranger. Didn't choose: approving everything (too slow for a live conversation) or nothing.
- Why: a prospect who replied is waiting; one who didn't can't be un-emailed.
- Proof: the average reply time on the Live page (27 seconds over the first 2 answers, both from a rehearsal inbox). A legal demand, a stranger answering or a broken tool still goes to a person.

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
| What does a run cost? | Four searches took 256 seconds in all: 1,170 stories, 299 pages, 44 companies saved. Groq's free plan allows 100 requests a day per model, Hunter's 50 credits a month. **(yours: check which plan your Tavily account is on before saying "free")** |
| What isn't covered? | Coverage of a checklist can be 100%. Coverage of reality can't. The company size isn't always found, and then it says so instead of guessing. |
| The slide rejects certified companies. Why do you keep them? | A certificate has to be renewed, so the evidence work never stops. It's one switch (`ICP_ACCEPT_CERTIFIED`), and both sides are tested. I turned it on because nearly every funded company it found was certified already. |
| "Maybe next quarter" should go to a person, no? | The slide says so, and Demo Day asks for replies without a click. So it answers without pushing, books nothing, and shows the reply as hesitant. |
| What did you not build yourself? | The backend started from an open repository (named in the README). The dashboard, the evals, the two-model reading, the ICP rules and the promise guardrail are this project's. |

## This morning, in this order

1. **Upgrade Groq** to its developer plan: <https://console.groq.com/settings/billing>. See "The Groq limit".
2. Merge and deploy this branch, with `ICP_ACCEPT_CERTIFIED=true` set in Vercel. Without it the Live page shows no company with a draft.
3. **Rehearse once with the real inbox.** Send one draft and watch it be answered. The four earlier conversations went to another test inbox, so `info@dayoneconsulting.in` has never been tried.
4. Read the drafts you'll send:

| Draft | Use it for | Check |
|---|---|---|
| Runlayer | The stage | Already SOC 2 certified, and the draft says so |
| Enmacc | The stage | Already ISO 27001 certified, and the draft says so |
| Rox | The stage | SOC 2 Type II, and the draft says so |
| StepSecurity | The rehearsal, or a live edit | **Wrong as written:** it says SOC 2 couldn't be seen, but their site names SOC 2 Type II and ISO 27001. Fix that sentence first |

5. Don't start a new search on the free Groq plan: each new draft uses requests the conversations need.
6. Time yourself finding, checking and writing to one company by hand. That is your **(yours)** number.
7. Check 10 or 20 saved companies by hand: is the website right, do you agree with the score? "I agreed with N of 20" is evidence the rubric names. Start with these, which look doubtful: Crux, Northwood, We, Converge, and QIZ (saved twice).

**Turn the StepSecurity mistake into proof.** Open it on stage, say "it couldn't find their certificate; I know they have one", fix the sentence, send. That is the human gate catching an error, and it moves the "draft against your version" score live.

## One hour before

- [ ] `https://lead-console-api.vercel.app/health` says `testMode: true`, `sending: true`, `hunter: true`
- [ ] The Live page says "Live, updates without refresh"
- [ ] At least 3 drafts are waiting
- [ ] Don't run the live evals: they share the 100 requests a day with the demo
- [ ] Groq has requests left (see "The Groq limit" below)
- [ ] Laptop charging, notifications off, browser zoomed so section 1 and 2 fit
- [ ] A phone hotspot ready

## The Groq limit

The free plan allows 100 requests a day and 8,000 tokens a minute for each model, and one request comes back about every 14 minutes. The evals used up the first
model's. It had 17 left at 8:38 am IST on the 23rd, and about 10 went to the last live checks. Each reply on stage takes 2 to 4 requests. When the first model is
out, the second one answers instead.

For a safe margin, upgrade the Groq account to its paid developer plan before the demo, which costs about $0.33 per million tokens read. A whole conversation should cost under 2 rupees (an estimate, not measured). Three prospects replying in the same minute can also pass the 8,000 tokens a minute; the paid plan raises that too.

## If something breaks

| You see | Do |
|---|---|
| "Connecting" for over 10 s | Reload once. Replies are still picked up every 5 minutes |
| "Mailbox trouble" | Say it, and show an earlier conversation. The Gmail app password is the likely cause |
| A conversation "needs you" | Show it: "this is the guardrail, it asks a person instead of guessing" |
| A send fails | Send the next draft. One failure doesn't stop the others |
