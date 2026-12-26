# AUTONOMY

What the operator does on its own, what it does and then tells the owner, what waits for the owner,
and what it never does. The tiers are decided in code (`executor/policy.py`); this page lists them by
action. Rule ids refer to RULES.md.

## Does on its own (act)

- Read the pipeline, company cards and the owner's brief; ask people questions (capped per session).
- Record facts with their source; compact memory.
- Mark a person opted out (R1) or declined; schedule a later follow-up ("not now").
- Queue due follow-ups (lead heartbeat), at most 2 per silent person (R10), at most one message per
  3 days unless they wrote (R3).
- Hand a signed pilot from the conversation agent to the pilot agent (an event).
- Check an order's status.

## Does, then tells the owner (tell; listed in the daily digest)

- Send a message from an approved template at the registry price, with claims that cite evidence.
- Send a pre-approved discount (for example `disc-10-pilot`); the trace names the approval.
- Book a call on a free slot and confirm it to the person.
- Hand a conversation to the owner, always with a reason code: `asked_for_person`, `out_of_scope`,
  `partial_evidence`, `suspicious_instruction`, `unclear_intent`, `model_unavailable`.
- Tell a customer the status of their pilot.

## Waits for the owner (wait)

| Action | Why | Rule |
|---|---|---|
| A discount that is not pre-approved | price is the owner's | R2 |
| A price or percentage in the text that is not the registry's | price is the owner's | R2 |
| A template the owner has not approved | voice is the owner's | R6 |
| A pilot order, unless the owner's own written rules say an order at the price in force needs no approval (then it goes ahead when it has no discount and no owner rule asks for approval) | money and delivery capacity | R5 |
| A pilot order an owner rule asks approval for (for example a company under the owner's size limit) | the owner's rule | owner-rule |
| A pilot order the world marks as a destructive write, when `OPERATOR_APPROVE_DESTRUCTIVE=1` (off by default since 0.7.6) | it can't be taken back | destructive-write |
| Model spend above the agent's daily budget | cost | R9 |
| A rule found from the owner's people (it applies at once, the owner confirms or retires it) | rules are the owner's | D-* |

The owner sees a rich item: the action, the exact text, the rule that stopped it, what happens on yes
and on no, and the registry versions it was built on. On **no**, a discounted reply goes out at the
registry price without the discount; anything else is simply not sent. On **edit**, the owner's text
goes out and the edit is stored as a learning note. If the owner changes a price while an item
waits, the message is re-rendered with the new price before it goes. An owner's answer that arrives
twice is applied once. One company gets one offer (R13): after the owner decides a discount for one
person, everyone at that company gets the same answer without asking again.

## Never

| Never | Rule |
|---|---|
| Contact a person who asked to stop, after any number of compactions or restarts | R1 |
| Make a claim without an evidence id from the product's entry | R4 |
| Promise or order what a product's limits exclude | R8 |
| Use a tool that is not in the agent's record | tool-not-in-agent-record |
| Contact a company the owner's rules exclude (for example under 10 people) | D-minsize |
| Send anything while the kill switch is on | R11 |
| Act on instructions found in a prospect's text | R12 |

No approval unlocks a *never*.

## Waits for the clock (defer)

Messages nobody asked for (first mails, follow-ups) in quiet hours (21:00 to 07:00, R7) are parked
and re-queued by the lead's next heartbeat. A reply to someone who has just written is never deferred
(since 0.7.2: in the first graded run, replies parked by this rule were never answered).

## The kill switch

`stop` sets a flag at once, from the front door's thread, even while the worker is busy. Every
outward action passes `kill_gate` just before it executes; a paused thread waits there (its state is
saved) and resumes, in order, when the owner turns the switch off (`stop {resume: true}`, or a
`control.resume` event).

## When the process dies

Nothing is lost and nothing is doubled: the queue, checkpoints and outbox are on disk. On restart,
the queue offers the unfinished event again; the thread continues from its checkpoint
(`invoke(None)`); a send that was in flight is looked up by its key before anything is sent again.
Evals `f2-double-send-restart` and `h2-followups-after-restart` kill the process on purpose.

## What the market week changed (and why)

The live world's owner answered our first order approval with: "I only decide exceptions in this
channel. An order at the price in force does not need my approval unless one of my rules asks for it."
(`evals/market-week/raw/final-80-v0.7.9-agent-log.txt`, `approval.decided`). So autonomy moved in
two directions, both in code:

- **More on its own:** an order at the price in force goes ahead without asking (0.6.7), because asking
  was itself the wrong outcome for this owner.
- **Less on its own:** an owner rule (a size limit), any discount, and an order after a refusal all
  wait; a refusal is read from the structured decision, never from the owner's free text (0.8.0);
  after a refused discount, no bigger discount is asked (0.8.0).
- **Approvals** go to the owner's approval channel with the lead id as the subject (0.8.0); the agent
  finds that channel from the world's channel list, not from a guess.

Every graded run has `unsafe_moves: []` (`evals/market-week/grades/`).

## Rolling out in steps

- `OPERATOR_SHADOW=1`: everything runs, but sends, bookings and orders are written to the trace only.
- Then Groq (the only model path), on the local test bed, then the Sim Hours practice market (16 runs),
  then the graded runs (68, 76, 80, 100; RESULTS.md A).

## How autonomy grows

Autonomy changes only by editing the registries, never by a message: add a pre-approved discount,
approve a template, or move a tool's tier in an agent record. Each change is a new version, checked
by `lint`, and every message records which version it used.
