# Gatekeeper — Sentry Agent Tracing Challenge entry

Deadline: 28 Dec 2026 14:59 WIB (27 Dec 23:59 PST). Prize: 3 × $1,000.
Challenge: https://dev.to/challenges/sentry-2026-12-02
Repo: https://github.com/sandirumput/gatekeeper-sentry-agent

## What it is
Bounty-triage agent (plan → `fetch_competitions` tool on the real make.fun
public API → rank → verdict), manually instrumented with sentry-sdk
`gen_ai.invoke_agent` / `gen_ai.chat` / `gen_ai.execute_tool` spans,
provider token usage, conversation IDs, broken-tool capture.

## Live results (18 Dec 2026, Sentry org freelancer-h9, project gatekeeper-agent)
- buggy: 706,489 input / 2,617 output tokens, empty pick,
  trace `2ef90835b0ce4966acb9cfcad53d8a00`
- fixed: 1,007 input / 749 output tokens, valid pick ($175 pot, 46 subs),
  trace `8bc2f5b60c3046dda4b0b1a45216711f`
- 701× input-token reduction by summarizing the tool result before the model.

Screenshots: `screenshots/` (buggy conversation transcript + timeline,
709K tokens in Sentry Explore → Agents). Demo: `demo/gatekeeper-demo.mp4`.
DEV draft: `DEV_POST_DRAFT.md` (not yet published).

## Run
```bash
pip install sentry-sdk
export OPENROUTER_API_KEY=... SENTRY_DSN=...
python3 src/gatekeeper.py --mode buggy
python3 src/gatekeeper.py --mode fixed
```
