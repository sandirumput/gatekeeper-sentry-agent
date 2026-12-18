---
title: "My bounty agent burned 706,489 input tokens on one run. Sentry Agent Tracing showed me the tool was the leak."
published: false
tags: sentrychallenge, ai, agents, observability
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I built

**Gatekeeper** is the triage agent I actually use to decide which free coding
bounties are worth entering. Its one rule, learned the expensive way: judge a
bounty against its field — submissions per paid place — before spending a
single build credit. A $250 bounty with 5,000 submissions and 50 paid places
is a lottery ticket; the same pot with 45 submissions is a job.

The agent runs a small loop: plan (model) → `fetch_competitions` (tool, real
make.fun public API) → rank (model) → verdict. Model:
`nvidia/nemotron-3-ultra-550b-a55b:free` via OpenRouter, so a run costs $0 —
which is exactly why I never noticed what it was doing.

## How I traced my agent with Sentry

No framework, so manual instrumentation with `sentry-sdk` 3.1.0:

- Root span `invoke_agent Gatekeeper` (`gen_ai.invoke_agent`), tagged
  `gatekeeper.mode=buggy|fixed`, conversation id per run for **Conversations**.
- One `chat {model}` span (`gen_ai.chat`) per model call, with
  `gen_ai.usage.input_tokens / output_tokens / total_tokens` taken from the
  provider's `usage` field — never estimated.
- One `execute_tool {name}` span (`gen_ai.execute_tool`) per tool call, with
  `gen_ai.tool.call.arguments` and `gen_ai.tool.call.result`; failures set
  span status `internal_error`, `error.type`, and `capture_exception`.

Live traces in Sentry org `freelancer-h9`, project `gatekeeper-agent`
(Explore → Agents), sent 18 Dec 2026 (ingest HTTP 200):

- buggy trace `2ef90835b0ce4966acb9cfcad53d8a00`, conversation `gatekeeper-buggy-1797569542`
- fixed trace `8bc2f5b60c3046dda4b0b1a45216711f`, conversation `gatekeeper-fixed-1797569614`

![Sentry Explore → Agents: buggy conversation, 709K tokens, tools fetch_competitions + fetch_detail](https://raw.githubusercontent.com/sandirumput/gatekeeper-sentry-agent/main/screenshots/sentry-trace-buggy-transcript.png)

*Buggy run in Sentry (Explore → Agents → Conversations): 2 LLM calls, 709K
total tokens. The transcript shows the raw 100-competition tool result being
fed straight into the ranking prompt.*

![Sentry timeline: Gatekeeper → chat → fetch_competitions (buggy) → fetch_detail → chat](https://raw.githubusercontent.com/sandirumput/gatekeeper-sentry-agent/main/screenshots/sentry-trace-buggy-timeline.png)

*The same trace as a timeline: plan (chat) → `fetch_competitions` →
`fetch_detail` → rank (chat). The second chat span is where the 706k input
tokens land.*

![Sentry timeline: fixed run, 1.7K tokens, Gatekeeper → chat → fetch_competitions (fixed) → fetch_detail → chat](https://raw.githubusercontent.com/sandirumput/gatekeeper-sentry-agent/main/screenshots/sentry-trace-fixed-timeline.png)

*The fixed run, same timeline shape: 2 LLM calls, **1.7K total tokens**
(1,007 input). `fetch_competitions` now returns the compact top-10 summary
instead of the raw dump — same agent, same tools, 701× less input.*

## What the traces showed

Same agent, same model, same day (18 Dec 2026), two modes. The only
difference: what the `fetch_competitions` tool returns to the model.

| | buggy | fixed |
|---|---|---|
| Tool returns | full raw list, 100 competitions, every field | compact top-10 summary (slug, pot, subs, paid places) |
| Input tokens (2 model calls) | **706,489** | **1,007** |
| Output tokens | 2,617 | 749 |
| Pick produced | *(empty — model drowned)* | `bounty-contributed-daily-20261215-0800`, $175, 46 subs |

**701× the input tokens, and the buggy run didn't even produce an answer.**
The trace made the cause unambiguous: the `gen_ai.chat` span after
`execute_tool fetch_competitions` carried ~706k input tokens, while the
planning call before it was tiny. The model wasn't the leak — my tool's
return value was. Every field of every competition (descriptions, prize
bands, sponsor objects, media) was being re-sent as context.

On a paid model that one run would have cost real money; on a free model it
cost latency and, worse, correctness — the ranking call returned empty.

## How I fixed it

The tool now summarizes before the model ever sees the data: filter to free
entries, sort by pot, keep the top 10, keep five fields. The model ranks a
1,007-token brief instead of a 706k-token dump, and the pick it produced
($175 pot, 46 submissions) is exactly the kind of realistic paid band
Gatekeeper exists to find.

## Bonus: broken tool calls and wasted tokens

- **Wasted tokens:** the 706k-token call above — found via the
  `gen_ai.usage.input_tokens` attribute on the chat span, not by guessing.
- **Broken tool call:** Gatekeeper also probes a competition detail endpoint;
  a stale slug (`desk-spec-rego-99999999`) returns
  `{"success": false, "error": [{"message": "no competition ..."}]}`. In the
  trace this shows as an `execute_tool fetch_detail` span with the error in
  `gen_ai.tool.call.result`, and the agent continues instead of crashing —
  the failure is visible, typed, and non-fatal.
- **Conversations:** each run sets a conversation id
  (`gatekeeper-{mode}-{timestamp}`), so buggy vs fixed runs sit side by side
  in Explore → Agents → Conversations.

## Demo

Demo video (24s, buggy vs fixed + trace IDs): [https://github.com/sandirumput/gatekeeper-sentry-agent/blob/main/demo/gatekeeper-demo.mp4](https://github.com/sandirumput/gatekeeper-sentry-agent/blob/main/demo/gatekeeper-demo.mp4)

Code + screenshots + run evidence: [https://github.com/sandirumput/gatekeeper-sentry-agent](https://github.com/sandirumput/gatekeeper-sentry-agent)

Code: `src/gatekeeper.py` — run it yourself:

```bash
pip install sentry-sdk
export SENTRY_DSN=... OPENROUTER_API_KEY=...
python3 src/gatekeeper.py --mode buggy
python3 src/gatekeeper.py --mode fixed
```
