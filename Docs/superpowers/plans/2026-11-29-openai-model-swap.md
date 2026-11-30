# OpenAI Model Swap to gpt-6-luna Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move every Agentic FinSearch call site off `gpt-5-mini`, `gpt-4o-mini`, `gpt-5.4-nano` and the dead `o4-mini` defaults onto `gpt-6-luna`, merged and deployed before 2026-12-11.

**Architecture:** Model names live in `Main/backend/datascraper/models_config.py`; call sites read from it instead of naming a model. Real calls to luna run first and decide the request parameters, because several paths degrade without an error. Heartbeat and Concierge are separate deployables with their own defaults. Heartbeat sends luna-specific parameters only to `gpt-6*` models, so its prod env file can switch at any time after the merge.

**Tech Stack:** Python, Django backend run with `uv`; `openai` SDK held `<2.45`; `openai-agents`; Heartbeat is a stdlib-only script; Concierge is an aiohttp Discord bot.

**Spec:** `Docs/superpowers/specs/2026-11-29-openai-model-swap-design.md`

**Revision 2 (2026-11-29):** amended after `/code-review` of revision 1. Changes: probes use realistic sizes and the real streaming request shape; Heartbeat digest and signals are probed through the real code; compression treats an empty or cut-off reply as a failure; Heartbeat gates luna-only parameters by model name; Concierge deploys from CI, not rsync; the prod Heartbeat check runs in a throwaway dir; no user-facing doc edits.

## Global Constraints

- Target model for all three swaps: `gpt-6-luna`. Not `gpt-6.1-terra`.
- `research_model` stays `gpt-5.4-mini`. Do not touch it.
- No `openai` SDK bump; `pyproject.toml` keeps `openai>=2.20.0,<2.45`.
- No planner A/B comparison.
- No changes to existing function signatures; only default values and model names. New private helpers are allowed.
- FinGPT-Light keeps `"max_tokens": 128000`.
- Leave `gpt-4o-mini` where tests use it as an arbitrary unknown model id (`test_agent_budget_enforce.py`, `test_endpoint_protection.py`, `test_agent_tool_filtering.py`, `test_tool_policy.py`, `test_tool_output_envelope.py`, `test_thinking_mode_tools.py`, `test_signals_endpoint.py`, `Heartbeat/tests/fixtures/signals-fixture.json`). Those never reach OpenAI. Heartbeat tests also keep a `gpt-4o-mini` case on purpose, to pin the unchanged body (Task 3).
- Do not edit historic plans or specs under `Docs/`, or any user-facing docs (including `Main/README.md`). List stale user-facing mentions in the Task 6 report.
- Never print `OPENAI_API_KEY`. Never put a venv, probe dir or scratch tree on `/tmp`; use `$HOME/luna-probe` (ext4). If `uv` needs a new environment, set `UV_PROJECT_ENVIRONMENT` to a path under `$HOME`.
- Work on branch `fix/openai-luna-swap`, never on `main`. Merging to `main` deploys automatically: the backend (`backend-deploy.yml`), both Heartbeat scripts `news_heartbeat.py` and `news_signals.py` (`heartbeat-tests.yml`), and Concierge (`concierge-tests.yml`). The merge is Felix's call.
- Prod changes over `ssh` (Task 6) need Felix's go-ahead each time.

## Review Focus

1. **Luna rejects a parameter and compression turns itself off.** `_smart_compress` swallows the error and returns a 15,000-character cut. Pinned by probe P2 and the Task 5 live smoke, which fails on `[Compression failed`.
2. **Compression returns nothing and nobody notices.** If reasoning uses the whole 6000-token cap, the reply is `""` with `finish_reason` `length` and no exception. Pinned by the new empty/`length` guard in `_smart_compress` (Task 2, `tests/test_smart_compress.py`) and the smoke's `len(out) > 0` assert.
3. **Reasoning tokens use up the output cap and the answer comes back empty or cut off.** Luna reasons at `medium` by default; the caps are 6000, 1800 and 2000. Pinned by P2 at the 60,000-char compression limit and by P3/P6, which run the real Heartbeat digest (25 candidates) and the real signals prompt and print `finish_reason` and reasoning tokens.
4. **The real request shape fails where the probe passed.** Prod web search sends `stream=True`, `tool_choice="auto"`, `parallel_tool_calls=True`; the agent path streams. Pinned by P4/P5 sent with those parameters and by the smoke's streaming `create_responses_api_search_async` call.
5. **FinGPT-Light web search quietly runs on `gpt-5.4-mini`.** Pinned by `test_openai_models_are_responses_capable` (Task 2).
6. **A retired name survives in a rarely used path.** Pinned by `test_no_retired_model_names_in_source`, which scans the backend, `Heartbeat/*.py` and `Concierge/concierge/*.py` (Task 2), plus `test_signals_default_model` (Task 3).
7. **A Heartbeat body change reaches prod while prod still runs `gpt-4o-mini`.** Scripts auto-deploy on merge; the env file changes later by hand. Pinned by the `gpt-6*` gate in both scripts and the tests asserting the `gpt-4o-mini` body is unchanged (Task 3), plus a live re-run of the probe with both models.
8. **FinGPT-Light's system prompt moves.** Dropping `gpt-5.4-nano` from `USER_ONLY_MODELS` moves the agent instructions from a `[SYSTEM MESSAGE]:` prefix on the user turn (`datascraper.py:1504-1506`) to the agent's `instructions`. Answers can change shape without any error. Pinned by the before/after answer comparison (Task 5 Step 4, Task 6 Step 1).

---

### Task 1: Branch and live probe

**Files:** none in the repo. Probe files live in `$HOME/luna-probe/` and are deleted at the end of Task 3. Record results in the PR description (Task 5).

**Interfaces:**
- Produces: the **probe decisions** used by Tasks 2 and 3, per site (compression, digest, signals): (a) keep `max_tokens` or rename it to `max_completion_tokens`; (b) keep or drop `temperature`; (c) the `reasoning_effort` value to send, if any, and the output cap; (d) whether luna joins `USER_ONLY_MODELS`.

- [ ] **Step 1: Branch and probe dir**

```bash
git fetch origin main && git switch -c fix/openai-luna-swap origin/main
mkdir -p "$HOME/luna-probe"
```

- [ ] **Step 2: Send P1, P2, P4 and P5 with `curl`**

Read the key without echoing it:

```bash
KEY=$(grep -m1 '^OPENAI_API_KEY=' Main/backend/.env | cut -d= -f2- | tr -d '"\r'"'")
```

Send each body with `-H "Authorization: Bearer $KEY"`, save the response under `$HOME/luna-probe/`, and note the HTTP status and elapsed time. P4 and P5 stream: use `curl -sN` and save the SSE output.

Build P2's body with `jq`, padded to the 60,000-character input limit `_smart_compress` accepts (`text[:60000]`), using the system prompt copied verbatim from `url_tools._smart_compress`:

```bash
jq -n --rawfile t Main/README.md --arg sys "<system prompt from url_tools._smart_compress>" '{
  model: "gpt-6-luna", temperature: 0.3, max_tokens: 6000,
  messages: [{role: "system", content: $sys},
             {role: "user", content: ("URL: https://example.com\n\nRAW CONTENT:\n"
                                      + ([$t, $t, $t, $t] | add | .[0:60000]))}]}' \
  > "$HOME/luna-probe/p2.json"
```

| # | Endpoint | Body |
|---|---|---|
| P1 planner | `/v1/chat/completions` | `{"model":"gpt-6-luna","temperature":0.0,"response_format":{"type":"json_object"},"messages":[{"role":"system","content":"Respond ONLY with JSON: {\"needs_decomposition\": bool}"},{"role":"user","content":"What is AAPL price?"}]}` |
| P2 compression | `/v1/chat/completions` | `p2.json` above (60,000-char input) |
| P4 agent | `/v1/responses` | `{"model":"gpt-6-luna","stream":true,"parallel_tool_calls":true,"tool_choice":"auto","instructions":"You are a calculator agent. Always call the add tool.","input":"What is 2+3?","tools":[{"type":"function","name":"add","description":"Add two numbers","parameters":{"type":"object","properties":{"a":{"type":"number"},"b":{"type":"number"}},"required":["a","b"],"additionalProperties":false}}]}` |
| P5 web search | `/v1/responses` | `{"model":"gpt-6-luna","stream":true,"parallel_tool_calls":true,"tool_choice":"auto","input":"What did the S&P 500 close at on the last trading day?","tools":[{"type":"web_search"}]}` (same shape as `openai_search.py:514-520`) |

Expected: HTTP 200 on all four. P1 returns parseable JSON in `choices[0].message.content`. P2 returns non-empty content with `finish_reason` `stop`; record `usage.completion_tokens_details.reasoning_tokens`. P4's stream has a `response.completed` event, no `"type":"error"` event, and an output item of type `function_call`. P5's stream has `response.completed`, no error event, a `web_search_call` item and a `message` item.

- [ ] **Step 3: Probe P3 (digest) and P6 (signals) through the real Heartbeat code**

The digest sends up to `CANDIDATE_CAP` (25) real stories, and signals sends per-ticker JSON with rationales. A hand-written one-liner cannot show whether reasoning eats those caps. This script runs both real scripts against live feeds, in a throwaway home dir. It intercepts only the `/chat/completions` calls: it prints `finish_reason`, output and reasoning tokens and content length for each, and optionally edits the body from `PROBE_PATCH` / `PROBE_DROP` so the decision rows below can be re-tested without touching the repo. Feed fetches pass through unchanged. Nothing posts to Discord: the heartbeat runs with `--dry-run`, and signals only posts in `--canary` mode.

Write `$HOME/luna-probe/probe_heartbeat.py`:

```python
"""Live probe of Heartbeat digest + signals LLM calls. Not part of the repo."""
import io, json, os, sys, urllib.error, urllib.request

sys.path.insert(0, sys.argv[1])  # path to the repo's Heartbeat/ dir
import news_heartbeat, news_signals

PATCH = json.loads(os.environ.get("PROBE_PATCH", "{}"))
DROP = [k for k in os.environ.get("PROBE_DROP", "").split(",") if k]
_real = urllib.request.urlopen


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _probe(req, *a, **kw):
    url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    if "/chat/completions" not in url:
        return _real(req, *a, **kw)
    body = json.loads(req.data)
    for k in DROP:
        body.pop(k, None)
    body.update(PATCH)
    sent = {k: v for k, v in body.items() if k != "messages"}
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers=dict(req.header_items()))
    try:
        raw = _real(req, *a, **kw).read()
    except urllib.error.HTTPError as e:
        print(f"PROBE {sent} -> HTTP {e.code}: {e.read()[:400]!r}", file=sys.stderr)
        raise
    d = json.loads(raw)
    c, u = d["choices"][0], d.get("usage", {})
    print(f"PROBE {sent} input_chars={len(json.dumps(body['messages']))} "
          f"finish={c.get('finish_reason')} out_tokens={u.get('completion_tokens')} "
          f"reasoning={(u.get('completion_tokens_details') or {}).get('reasoning_tokens')} "
          f"content_len={len(c['message'].get('content') or '')}", file=sys.stderr)
    return _Resp(raw)


urllib.request.urlopen = _probe
rc_digest = news_heartbeat.main(["--dry-run"])
rc_signals = news_signals.main([])
print(f"heartbeat rc={rc_digest} signals rc={rc_signals}")
```

Run it from the repo root (a fresh home each run, so the state is empty and the LLM is always called):

```bash
probe() {  # usage: probe <model>   (PROBE_PATCH / PROBE_DROP pass through)
  rm -rf "$HOME/luna-probe/home"
  OPENAI_API_KEY="$KEY" HEARTBEAT_HOME="$HOME/luna-probe/home" HEARTBEAT_MODEL="$1" \
    python3 "$HOME/luna-probe/probe_heartbeat.py" "$PWD/Heartbeat" 2>&1 \
    | grep -E 'PROBE|summarizing|falling back|wrote |LLM call failed|nothing new|rc='
}
probe gpt-6-luna
```

Expected: a `summarizing N candidates via gpt-6-luna` line with N close to 25, then two or more `PROBE` lines (the digest, then one per signals batch), each with `finish=stop` and `content_len` > 0. There are no `falling back` or `LLM call failed` lines. The signals run logs `wrote … signals=K`. If it logs `nothing new` (the feeds were empty), re-run later; the probe proves nothing without candidates.

- [ ] **Step 4: Turn the results into the probe decisions**

Re-test each row's remedy before adopting it: re-send P2 with the edited body, or re-run `PROBE_PATCH='{…}' PROBE_DROP=… probe gpt-6-luna` for P3/P6. Apply the rows in order, per site.

| Result | Decision |
|---|---|
| 400 naming `max_tokens` on P2, P3 or P6 | Send `max_completion_tokens` with the same value (`PROBE_DROP=max_tokens PROBE_PATCH='{"max_completion_tokens":1800}'`); re-run |
| 400 naming `temperature` on P2, P3 or P6 | Drop `temperature` at that site; re-run |
| 400 naming `temperature` on P1 | No change; `research_engine.py:49` already retries without it |
| Empty content, or `finish_reason` `length`, on P2, P3 or P6 | Add `"reasoning_effort": "none"`; re-run |
| 400 saying `reasoning_effort` `none` is unsupported | Try `"minimal"`, then `"low"`. With `"low"`, also double that site's cap (6000→12000, 1800→3600, 2000→4000); re-run |
| 400 saying `temperature` cannot be combined with `reasoning_effort` | Drop `temperature` at that site and keep the effort; re-run |
| Still empty or `length` at `"low"` with the doubled cap | Stop and tell Felix with the PROBE lines |
| P1 rejects the `system` role, or P4 rejects `instructions` | Add `"gpt-6-luna"` to `USER_ONLY_MODELS` |
| P4 or P5 400s on `parallel_tool_calls` or `tool_choice` | Stop and tell Felix. Prod sends both on every web search (`openai_search.py:519`), so this needs a code change outside this plan |
| P4 or P5 400s saying the organization must be verified to stream | Stop and tell Felix. Verification is a manual step at platform.openai.com; FinGPT-Light streaming fails until it is done |
| 404 or `model_not_found` on any | Stop and tell Felix. Fallback for the Dec 11 date: `planner_model` becomes `gpt-5.4-mini` |

Write the four decisions down for each site before starting Task 2. Keep `$HOME/luna-probe` for the Task 3 re-run.

---

### Task 2: Backend swap

**Files:**
- Modify: `Main/backend/datascraper/models_config.py:9,111,132`
- Modify: `Main/backend/datascraper/url_tools.py:3,105-139`
- Modify: `Main/backend/datascraper/openai_search.py:394,782,889-898`
- Modify: `Main/backend/mcp_client/agent.py:57,87,100`
- Modify: `Main/backend/datascraper/datascraper.py:630,801,995,1134,1394`
- Modify: `Main/backend/datascraper/research_engine.py:49` (comment only)
- Modify: `Main/backend/tests/test_research_config.py:18`, `Main/backend/tests/test_models_config.py:35`
- Create: `Main/backend/tests/test_model_retirement.py`, `Main/backend/tests/test_smart_compress.py`

**Interfaces:**
- Consumes: the probe decisions from Task 1 (compression site, and (d)).
- Produces: `datascraper.models_config.UTILITY_MODEL: str` (value `"gpt-6-luna"`), used by `url_tools` and `openai_search`.

- [ ] **Step 1: Write the failing tests**

Change the two pins:

```python
# tests/test_research_config.py:18
assert RESEARCH_CONFIG["planner_model"] == "gpt-6-luna"
# tests/test_models_config.py:35
assert validate_model_support("gpt-6-luna", "mcp") is True
```

Create `tests/test_model_retirement.py`. The scan covers the other deployables too, so a fallback default left in `Heartbeat/news_heartbeat.py:808` or `news_signals.py:151` fails here. Test dirs and fixtures are not scanned, because they keep `gpt-4o-mini` on purpose.

```python
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent.parent
RETIRED = ("gpt-5-mini", "gpt-4o-mini", "gpt-5.4-nano", "o4-mini")


def _sources():
    for d in ("datascraper", "mcp_client", "api"):
        yield from (BACKEND / d).rglob("*.py")
    # sibling deployables, top-level source only (their tests pin old names on purpose)
    for d in (REPO / "Heartbeat", REPO / "Concierge" / "concierge"):
        if d.is_dir():
            yield from d.glob("*.py")


def test_no_retired_model_names_in_source():
    hits = [f"{p.relative_to(REPO)}: {name}"
            for p in _sources()
            for name in RETIRED
            if name in p.read_text(encoding="utf-8")]
    assert hits == []


def test_openai_models_are_responses_capable(monkeypatch):
    from datascraper import openai_search
    from datascraper.models_config import MODELS_CONFIG, UTILITY_MODEL
    monkeypatch.setattr(openai_search, "USE_RESPONSES_API", True)
    names = [c["model_name"] for c in MODELS_CONFIG.values()
             if c["provider"] == "openai"]
    for name in names + [UTILITY_MODEL]:
        assert openai_search.is_responses_api_available(name), name
```

Create `tests/test_smart_compress.py` with a fake client: replace `url_tools.client` with an object whose `chat.completions.create(**kw)` records `kw` and returns `SimpleNamespace(choices=[SimpleNamespace(finish_reason=<f>, message=SimpleNamespace(content=<c>))])`. Four tests, each calling `url_tools._smart_compress("x" * 100, "https://example.com")`:

- `test_compression_uses_utility_model`: `("ok", "stop")` → `kw["model"] == UTILITY_MODEL` and the result is `"ok"`.
- `test_empty_reply_falls_back_to_truncation`: `("", "length")` → the result starts with `"x" * 100` and contains `[Compression failed`.
- `test_none_reply_falls_back_to_truncation`: `(None, "stop")` → the same as above.
- `test_cut_off_reply_is_kept_and_marked`: `("partial summary", "length")` → the result starts with `"partial summary"` and contains `[Compression cut at token cap]`.

- [ ] **Step 2: Run them and see them fail**

Run from `Main/backend`: `uv run pytest tests/test_model_retirement.py tests/test_smart_compress.py tests/test_research_config.py tests/test_models_config.py -q`
Expected: FAIL (`UTILITY_MODEL` cannot be imported; pins mismatch; retired names found in Heartbeat and Concierge; empty replies returned as-is).

The Heartbeat and Concierge hits stay red until Tasks 3 and 4. Step 6 runs the suite with those two expected failures; Task 4 Step 4 is the first fully green run.

- [ ] **Step 3: `models_config.py`**

- FinGPT-Light `model_name` and `RESEARCH_CONFIG["planner_model"]` become `"gpt-6-luna"`.
- Add module constant `UTILITY_MODEL = "gpt-6-luna"` with a comment: small OpenAI model for internal utility calls (page compression) and the default for search helpers whose callers always pass a model.
- Line 111 docstring example: `gpt-5.4-nano` becomes `gpt-6-luna`.

- [ ] **Step 4: `url_tools.py` and `openai_search.py`**

- `_smart_compress` sends `model=UTILITY_MODEL`. Apply the compression site's probe decisions (a), (b), (c) to its `max_tokens` / `temperature` arguments, adding `reasoning_effort` if decided. Fix the two docstrings that name `gpt-4o-mini`.
- In `_smart_compress`, after the call, read `choice = response.choices[0]`, `finish = getattr(choice, "finish_reason", None)` and `compressed_text = choice.message.content or ""`:
  - Empty after `.strip()`: `logger.warning(...)` with `finish`, and return `text[:15000] + f"\n[Compression failed: empty reply (finish_reason={finish})]"`. The existing marker is kept, so the smoke and log searches catch it.
  - `finish == "length"` with content: `logger.warning(...)`, and return `compressed_text + "\n[Compression cut at token cap]"`. A cut-off summary still holds more facts per character than a raw 15,000-char cut, so it is kept, but it is marked.
  - Otherwise: the existing success log and return.
- Add `"gpt-6"` to `supported_patterns` in `is_responses_api_available`.
- The `model` defaults at `openai_search.py:394` and `:782` become `UTILITY_MODEL`.

- [ ] **Step 5: `agent.py`, `datascraper.py`, `research_engine.py`**

- `USER_ONLY_MODELS = {"o3-mini", "o1-mini", "o1-preview"}`, plus `"gpt-6-luna"` only if probe decision (d) says so. Without it, FinGPT-Light's instructions move from the user turn to the agent's `instructions` (Review Focus 8). Note that in the PR body.
- First confirm no caller relies on a default: every non-test call to `create_fin_agent`, `create_response`, `create_advanced_response`, `create_advanced_response_streaming`, `create_agent_response` and `create_agent_response_stream` passes `model`. If one does not, stop and report it.
- Then the `model` defaults at `agent.py:87` and the five in `datascraper.py` become `DEFAULT_MODEL` from `models_config` (these functions take an AF model id, not an OpenAI name).
- Reword the `agent.py:100` docstring and the `research_engine.py:49` comment so they name no retired model.

- [ ] **Step 6: Run the full backend suite**

Run from `Main/backend`: `uv run pytest tests -q`
Expected: all pass, except `test_no_retired_model_names_in_source`, which still lists only `Heartbeat/` and `Concierge/` files.

- [ ] **Step 7: Commit**

```bash
git add Main/backend
git commit -m "fix: move retiring OpenAI models to gpt-6-luna (backend)"
```

---

### Task 3: Heartbeat

**Files:**
- Modify: `Heartbeat/news_heartbeat.py:663-690,808`
- Modify: `Heartbeat/news_signals.py:151,412-425`
- Modify: `Heartbeat/.env.heartbeat.example:11,31`
- Modify: `Heartbeat/tests/test_news_heartbeat.py:~515-560`, `Heartbeat/tests/test_news_signals.py:~173,~530-555`

**Interfaces:**
- Consumes: probe decisions (a), (b), (c) for the digest site (P3) and the signals site (P6) from Task 1.
- Produces: in each script, a private helper `_model_params(model: str) -> dict`. It returns today's `max_tokens` / `temperature` pair for any model, and the probe-decided params for models whose name starts with `"gpt-6"`. The two scripts deploy separately and do not import each other, so the helper is duplicated, as `load_env_file` already is.

**Why the gate:** the scripts auto-deploy on merge, but the prod env file (`HEARTBEAT_MODEL`) changes later, after an ssh go-ahead. During that gap the new code must still send prod's `gpt-4o-mini` a body it accepts. After the switch, luna must get the body the probe chose. Gating by model name lets both env values work, so the order of the merge and the env change no longer matters. If the probe changed nothing for a site, its helper returns the same dict for both families. Keep it anyway: it is one obvious place to change later.

- [ ] **Step 1: Write the failing tests**

`test_news_heartbeat.py`: give the `_call` helper a `model="gpt-4o-mini"` keyword and pass it to `llm_digest`. Keep `test_request_shape_and_fenced_json_accepted` on `gpt-4o-mini` and add `assertEqual(body["max_tokens"], 1800)`, `assertEqual(body["temperature"], 0.3)` and `assertNotIn("reasoning_effort", body)`; this pins the unchanged old body. Add `test_request_shape_for_gpt6`: `_call(content, model="gpt-6-luna")`, and assert `body["model"] == "gpt-6-luna"` plus the digest probe decisions (for example `assertNotIn("max_tokens", body)`, `assertEqual(body["max_completion_tokens"], 1800)`, `assertEqual(body["reasoning_effort"], "none")`). The digest is still parsed.

`test_news_signals.py`: add `test_signals_default_model`, which uses `patch.dict(os.environ, {}, clear=True)` and asserts `ns.load_config()["model"] == "gpt-6-luna"`. Next to the existing `call_llm` tests (~line 530), add the same pair: capture the request with a fake `urlopen`, set `cfg = self._cfg(); cfg["model"] = <model>` explicitly (`_cfg()` at ~line 525 clears the env, so after Step 3 it defaults to luna), and assert that `gpt-4o-mini` gets `max_tokens` 2000, `temperature` 0.2 and no `reasoning_effort`, while `gpt-6-luna` gets the signals probe decisions.

- [ ] **Step 2: Run them and see them fail**

Run from `Heartbeat`: `python3 -m unittest discover -s tests -v`
Expected: FAIL on `test_signals_default_model` and on both `gpt-6` shape tests. They pass already only for a site where the probe changed nothing.

- [ ] **Step 3: Change the defaults and bodies**

- The in-script fallbacks (`news_heartbeat.py:808`, `news_signals.py:151`) and both lines of `.env.heartbeat.example` become `gpt-6-luna`.
- Add `_model_params(model)` to each script, with a comment giving the reason for the gate (one line, pointing at this plan). In `llm_digest` and `call_llm`, replace the literal `temperature` / `max_tokens` keys with `**_model_params(model)`.

- [ ] **Step 4: Run the suites**

Run from `Heartbeat`: `python3 -m unittest discover -s tests -v` (this includes `test_port_parity.py`, which must stay green; the request body is not part of the ported validation gate).
Run from `Main/backend`: `uv run pytest tests/test_model_retirement.py -q`. Expected: only `Concierge/` hits remain.

- [ ] **Step 5: Live re-run with both models**

From the repo root, with the branch code: `probe gpt-6-luna`, then `probe gpt-4o-mini` (no `PROBE_PATCH`/`PROBE_DROP`).
Expected for both: the `summarizing … via <model>` line, every `PROBE` line with `finish=stop` and `content_len` > 0, the `PROBE` dict shows the gated params (luna's decisions for `gpt-6-luna`, `max_tokens`/`temperature` for `gpt-4o-mini`), no `falling back`, and `rc=0` for both scripts. This proves the order of merge and env change cannot matter.

- [ ] **Step 6: Commit and clean up**

```bash
git add Heartbeat
git commit -m "fix: default Heartbeat and signals to gpt-6-luna"
rm -rf "$HOME/luna-probe"
```

---

### Task 4: Concierge

**Files:**
- Modify: `Concierge/concierge/config.py:11`
- Modify: `Concierge/tests/test_config.py:12`, `Concierge/tests/test_finsearch_client.py:61`
- Modify: `Main/backend/tests/test_model_retirement.py`

- [ ] **Step 1: Write the failing tests**

`test_config.py:12` asserts `cfg.default_model == "FinGPT-Light"`; `test_finsearch_client.py:61` passes `"FinGPT-Light"`.

Add to `Main/backend/tests/test_model_retirement.py`:

```python
def test_concierge_default_is_a_configured_model():
    import re
    import pytest
    from datascraper.models_config import MODELS_CONFIG
    cfg = REPO / "Concierge" / "concierge" / "config.py"
    if not cfg.exists():
        pytest.skip("Concierge is not in this checkout")
    m = re.search(r'default_model:\s*str\s*=\s*"([^"]+)"', cfg.read_text())
    assert m and m.group(1) in MODELS_CONFIG
```

- [ ] **Step 2: Run and see them fail**

Run from `Concierge`: `uv run --with-requirements requirements.txt python -m pytest -q`
Run from `Main/backend`: `uv run pytest tests/test_model_retirement.py -q`
Expected: FAIL on the default-model assertions and on the remaining `Concierge/` retired-name hit.

- [ ] **Step 3: Change the default**

`default_model: str = "FinGPT-Light"`, with a comment that this is a `MODELS_CONFIG` key in the backend, not an OpenAI model name.

- [ ] **Step 4: Run both suites, then commit**

Run from `Main/backend`: `uv run pytest tests -q` (the first fully green run). Run the Concierge suite again.
Expected: PASS.

```bash
git add Concierge Main/backend/tests/test_model_retirement.py
git commit -m "fix: point Concierge at the FinGPT-Light model id"
```

Note for the smoke test: the Discord bot moves from an unknown raw model id to a configured one, so it now gets whatever `FinGPT-Light` is configured for (`supports_mcp`, `supports_advanced`). Its answers may use tools they did not use before.

---

### Task 5: Developer docs, live smoke, PR

**Files:**
- Modify: `InternalDocs/context_engineering/UNIFIED_CONTEXT_DOCUMENTATION.md:110,218`
- Modify: `InternalDocs/deep_research/STREAMING_RESEARCH_ENGINE.md:52,97`

`Main/README.md:380` (an example request with `"models": "gpt-4o-mini"`) is user-facing. It is not edited here; Task 6 Step 5 reports it.

- [ ] **Step 1: Update the developer docs**

In the two `InternalDocs` files, replace the retired names with the current ones (`gpt-6-luna`). Keep the history in `STREAMING_RESEARCH_ENGINE.md` accurate: the temperature retry was added for `gpt-5-mini`, which is now retired.

- [ ] **Step 2: Live smoke through the real code**

Run from `Main/backend`:

```bash
uv run python - <<'EOF'
import asyncio
from dotenv import load_dotenv; load_dotenv()
from datascraper.research_engine import _call_planner
from datascraper.url_tools import _smart_compress
from datascraper.datascraper import _prepare_advanced_search_inputs
from datascraper.openai_search import create_responses_api_search_async

r = asyncio.run(_call_planner([
    {"role": "system", "content": 'Respond ONLY with JSON: {"ok": bool}'},
    {"role": "user", "content": "Say ok."}]))
print("planner:", r.model, r.choices[0].message.content)

out = _smart_compress("Apple reported revenue of $94.9 billion for Q4 FY2024. " * 1100,
                      "https://example.com")   # ~60K chars, the input limit
print("compress:", len(out), out[-80:])
assert len(out) > 0
assert "[Compression failed" not in out and "[Compression cut" not in out and "[Truncated" not in out

print("light search model:", _prepare_advanced_search_inputs("FinGPT-Light", None)[0])

async def search():
    # same request shape as prod: stream=True, tool_choice="auto", parallel_tool_calls=True
    gen = await create_responses_api_search_async(
        "What did the S&P 500 close at on the last trading day?", [],
        model="gpt-6-luna", stream=True)
    text, sources = "", []
    async for chunk, src in gen:
        text += chunk
        sources = src or sources
    return text, sources

text, sources = asyncio.run(search())
print("stream search:", len(text), "chars,", len(sources), "sources")
assert text and sources
EOF
```

Expected: `planner:` shows a `gpt-6-luna…` model and valid JSON; `compress:` length > 0 and no assert fails; `light search model: gpt-6-luna`; `stream search:` non-zero chars and at least one source. Together with probe P4 (a streaming agent call) and the planner call, this is the spec's pre-merge live check of research mode and FinGPT-Light with web search.

- [ ] **Step 3: Run all three suites once more**

`uv run pytest tests -q` in `Main/backend`; `python3 -m unittest discover -s tests -v` in `Heartbeat`; `uv run --with-requirements requirements.txt python -m pytest -q` in `Concierge`.
Expected: all pass.

- [ ] **Step 4: Record a "before" FinGPT-Light answer**

In the deployed app (still on the old models), ask FinGPT-Light one fixed question that needs web search and tools, for example "What did NVDA close at yesterday and what drove the move?". Save the full answer and the `[AGENT STREAM]` tool-call lines from the backend logs. Task 6 Step 1 compares against it (Review Focus 8). This compares answer shape, not quality, so it is not the excluded planner A/B.

- [ ] **Step 5: Commit, push, open the PR**

```bash
git add InternalDocs Docs/superpowers/specs/2026-11-29-openai-model-swap-design.md Docs/superpowers/plans/2026-11-29-openai-model-swap.md
git commit -m "docs: record the gpt-6-luna swap"
git push -u origin fix/openai-luna-swap
```

PR title: `fix: move retiring OpenAI models to gpt-6-luna`. Body, short:
- the three shutdown dates;
- the probe decisions per site, with the P2/P3/P6 `finish_reason` and reasoning-token lines;
- the live smoke output;
- that merging deploys the backend, both Heartbeat scripts and Concierge automatically. Heartbeat gates luna params by model name, so the prod `HEARTBEAT_MODEL` change can follow the merge at any time;
- that FinGPT-Light's agent instructions move from the user turn to `instructions` (unless decision (d) kept luna in `USER_ONLY_MODELS`), with the "before" answer for comparison.

Do not merge.

---

### Task 6: Rollout (after Felix merges)

Each `ssh` step needs Felix's go-ahead.

- [ ] **Step 1: Backend.** Wait for `backend-deploy.yml` to finish on `main`. In the deployed app, ask one research-mode question, and ask FinGPT-Light the same question as in Task 5 Step 4. In the backend logs, confirm `Model 'gpt-6-luna' … supports Responses API` and at least one `[SMART COMPRESSION] Success`, with no `FALLBACK: Using` line for FinGPT-Light and no `[Compression failed` or `[Compression cut`. Compare the FinGPT-Light answer with the "before" one: it still cites sources, still calls tools (per the `[AGENT STREAM]` lines), and keeps the format the agent instructions ask for. Report any change in shape to Felix rather than fixing it here.
- [ ] **Step 2: Heartbeat deploy.** Wait for the `heartbeat-tests.yml` deploy job on `main`. Confirm both scripts auto-deployed: `ssh finsearch-deploy 'sha256sum ~/fingpt/heartbeat/news_heartbeat.py ~/fingpt/heartbeat/news_signals.py'` matches the repo files. The timers keep working on the current `HEARTBEAT_MODEL` because of the gate.
- [ ] **Step 3: Heartbeat env switch and check.** Set `HEARTBEAT_MODEL=gpt-6-luna` in `/home/deploy/fingpt/envs/.env.heartbeat` (and `SIGNALS_MODEL` if it is set there). Then run both scripts against a throwaway home, so the run has empty state (the LLM is always called) and writes nothing into the prod `digests/`, which the backend serves and signals reads. Process env wins over the env file, and `SIGNALS_HOME` is set too, in case the env file sets it:

```bash
ssh finsearch-deploy 'D=$HOME/luna-check; rm -rf "$D"; mkdir -p "$D" && cd ~/fingpt/heartbeat \
  && HEARTBEAT_HOME="$D" SIGNALS_HOME="$D" python3 news_heartbeat.py --dry-run --env-file /home/deploy/fingpt/envs/.env.heartbeat \
  && HEARTBEAT_HOME="$D" SIGNALS_HOME="$D" python3 news_signals.py --env-file /home/deploy/fingpt/envs/.env.heartbeat; \
  rc=$?; rm -rf "$D"; exit $rc'
```

Required in the output: `summarizing N candidates via gpt-6-luna` with N > 0, no `falling back`, a signals `wrote … signals=K` line, and no `LLM call failed`. `nothing new` means the feeds were empty and nothing was verified: re-run later. Do not count it as a pass.
- [ ] **Step 4: Concierge.** Concierge deploys from CI on merge (`concierge-tests.yml`, deploy job), so there is no manual copy. Run `gh run list --workflow concierge-tests.yml --branch main -L 1` and wait for success. Its log must show `Deployed Concierge @ <merge sha> — active and connected to the Gateway.` Then send one message to the Discord bot and confirm it answers.
- [ ] **Step 5: Report.** Tell Felix which user-facing docs still mention the old models: at least `Main/README.md:380` (`"models": "gpt-4o-mini"` example). None were found in the hosted docs sources during planning; re-check before closing.
