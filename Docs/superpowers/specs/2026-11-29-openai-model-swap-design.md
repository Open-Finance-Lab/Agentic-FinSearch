# OpenAI model swap: move three retiring models to gpt-6-luna

Date: 2026-11-29. Size: small change. Status: awaiting approval.

## Why

OpenAI is shutting down three models that Agentic FinSearch still calls. The
first date is 12 days out. After each date the calls fail.

| Model | Shutdown | Where AF uses it |
|---|---|---|
| `gpt-5-mini` | 2026-12-11 | Research planner (`models_config.py:132`) |
| `gpt-4o-mini` | 2027-01-14 | Page compression (`url_tools.py:114`), Heartbeat and signals, Concierge |
| `gpt-5.4-nano` | 2027-04-01 | FinGPT-Light (`models_config.py:9`) |

The `gpt-4o-mini` row on OpenAI's page lists only the dated snapshot. It is
the alias's only snapshot, so we treat the alias as going too.

## Goals

- All three move to `gpt-6-luna`, merged and deployed before 2026-12-11.
- No call site still names a retired model.

## Non-goals

- No planner A/B comparison (Felix, 2026-11-29: not worth the time).
- `research_model` (`gpt-5.4-mini`) is untouched. It has no shutdown row.
- No `openai` SDK bump. The `<2.45` hold stays.
- ATL is out of scope; its repo is not on this machine.

## Anti-goal: a swap that degrades without an error

Two paths fail quietly, so a green test suite does not prove this change.

- `is_responses_api_available` (`openai_search.py:889`) is a substring match
  with no `gpt-6` entry. FinGPT-Light on luna would run its web search on
  `gpt-5.4-mini` instead, at 7.5 times the input price, with only a log line.
- `_smart_compress` (`url_tools.py:137`) catches every exception and returns
  the page cut to 15,000 characters. If luna rejects `max_tokens` or
  `temperature`, compression is silently off.

## Approaches

| Option | Planner price per 1M (in / out) | Trade-off |
|---|---|---|
| `gpt-6.1-terra`, OpenAI's listed replacement | $1.00 / $5.00 | Costs more than the research model; the design doc of 2026-02-15 made the planner the cheap step |
| **`gpt-6-luna` (picked)** | $0.10 / $0.50 | A tier below `gpt-5-mini`; planner quality is not measured |
| `gpt-5.4-mini` | $0.75 / $4.50 | Already verified live, but its generation is being retired |

Felix picked luna for all three. One model means one set of quirks. The
strong-planner convention comes from systems whose planner orchestrates the
whole job; AF's planner makes two narrow JSON calls. If luna plans badly in
use, the fallback is `gpt-5.4-mini`, a one-line config change.

List prices all drop (today: `gpt-5-mini` $0.25 / $2.00, `gpt-4o-mini`
$0.15 / $0.60, `gpt-5.4-nano` $0.20 / $1.25). Luna is a reasoning model and
reasoning tokens bill as output, so the real cost at the `gpt-4o-mini` sites
is unmeasured. No new recurring cost.

## Changes

1. `models_config.py`: `planner_model` and FinGPT-Light `model_name` become
   `gpt-6-luna`. Add one constant for the compression model.
2. `url_tools.py`: read the compression model from that constant.
3. `openai_search.py`: add `gpt-6` to the Responses API list.
4. `mcp_client/agent.py`: drop the retired names from `USER_ONLY_MODELS`.
   Add luna only if the live check shows it rejects the system role.
5. Dead defaults: `o4-mini` (five in `datascraper.py`) and `gpt-4o-mini`
   (`openai_search.py:394,782`, `agent.py:87`) point at a config value
   instead. No signature changes.
6. Heartbeat: in-script defaults and `.env.heartbeat.example` become
   `gpt-6-luna`.
7. Concierge: `default_model` becomes `FinGPT-Light` (confirmed by Felix, 2026-11-29). Today it sends
   the raw name `gpt-4o-mini`, which the backend passes straight to OpenAI.
   A `MODELS_CONFIG` key keeps the Discord bot on the same small OpenAI
   model and means the next retirement needs no Concierge change.
8. Tests that pin the old names are updated to match.

## Live check, before the code change

The key in `Main/backend/.env` is used for a few real calls (cents). Each
answers one question the docs leave open:

- Planner shape: Chat Completions, `temperature=0.0`, JSON mode.
- Compression and Heartbeat shape: `max_tokens` plus a non-default
  `temperature`. Does it need `max_completion_tokens`? Does the answer come
  back non-empty inside the token cap at the default reasoning effort? If
  not, set reasoning effort to `none` at those sites.
- Agent shape: Responses API with a function tool, web search, and a system
  instruction.

## Rollout

1. PR, full backend suite, then a live run of research mode and FinGPT-Light
   with web search, reading the logs for which model actually ran.
2. Deploy to the droplet; repeat the two live runs and send one Discord
   message through Concierge.
3. With Felix's go-ahead: set `HEARTBEAT_MODEL=gpt-6-luna` in the prod
   `.env.heartbeat`, then check the next heartbeat run.

This is independent of the Fedora 45 droplet upgrade and should not wait
for it.

## Left to the builder

- The name and home of the compression-model constant.
- Whether any caller relies on the dead defaults in item 5.
- Parameter changes the live check turns up.

## Docs

`Main/README.md:380` shows `gpt-4o-mini` in an example request. User-facing
docs are not edited in this work; stale mentions get listed for Felix at the
end.
