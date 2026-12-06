# Model-call layer and `eval trigger`: design

Status: design only. Nothing in this document is implemented. Every external page quoted here
was fetched on 2026-12-06. Quotes are verbatim, except for cuts marked `...` and link markup
that was dropped.

## Problem

`skillchecker lint` checks the form of a skill file. It cannot tell you whether a model that
reads the host's skill index picks the right skill for a request. A shorter description can
pass every lint rule and still stop the router from loading the skill. The only way to check
that is to ask a model, many times, and compare the answers.

Two planned commands need a model:

- `skillchecker eval trigger` (first): compare how often a router model loads the right skill
  with the current descriptions and with proposed ones.
- `skillchecker security --judge` (later): ask a model whether a skill is malicious.

This document designs the shared call layer and the first command. The judge gets its own
design later.

## Design at a glance

- The code ships in the same package, in `skillchecker.llm`, on the standard library only
  (`urllib.request`, `ssl`, `json`). No new dependency and no install extra.
- Three wire formats: OpenAI Responses (`openai-responses`), OpenAI chat completions
  (`openai-chat`) and Anthropic Messages (`anthropic`). A base URL picks the server.
- `lint`, the GitHub Action and the Azure Pipelines template never import `skillchecker.llm`,
  never read a key and never call a model.
- Every setting comes from the command line. Keys come only from environment variables. Nothing
  in the checked-out repository picks an endpoint, a model, a key or the pass bar.
- `eval trigger` renders the Hermes Agent skill index byte for byte from the pinned Hermes
  source, asks each router model which skills it would load, and compares a baseline arm with a
  candidate arm. The gate is a paired sign test that fails on evidence of a regression, and the
  report says when the run had too few differing requests to show anything. Exit codes: `0`
  pass, `1` gate failed, `2` error.

## Providers

### GitHub Models is retired

- The [GitHub changelog of 2026-07-30](https://github.blog/changelog/2026-07-30-github-models-is-now-retired)
  says: "As of July 30, 2026, GitHub Models is now retired. The playground, model catalog,
  inference API, and bring your own key (BYOK) are no longer available to any customer,
  including existing customers with active usage."
- Live check on 2026-12-06: a `POST` with a chat body to
  `https://models.github.ai/inference/chat/completions` and to
  `https://models.github.ai/whatever-nonexistent`, without a token, returned `200`,
  `content-type: text/plain`, body `OK\r\n` both times. That is a placeholder, not a
  completion. An adapter must treat such a reply as a protocol error, not as an answer.

### GitHub Copilot from Actions: agent only

- [Using Copilot CLI in GitHub Actions](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli-in-actions):
  "The `copilot-requests: write` permission is required for the workflow to make Copilot
  requests." and "The `GITHUB_TOKEN` provided by GitHub Actions handles authentication
  automatically. No additional secrets are needed."
- [Copilot CLI in GitHub Actions](https://docs.github.com/en/copilot/concepts/agent-capabilities/agent-powered-workflows-and-operations/copilot-cli-in-github-actions)
  lists two billing cases: "In a **personally-owned repository**, usage is billed to the
  repository owner's Copilot seat." and "In an **organization-owned repository**, usage is
  metered directly to the organization." The second case also needs an organization policy.
  The page warns: "Workflows that run on pull request events from forks are at higher risk of
  prompt injection."
- The [Copilot SDK features page](https://docs.github.com/en/copilot/how-tos/copilot-sdk/features)
  links "The agent loop" as one of its features. We found no GitHub doc for a raw inference
  endpoint that the Actions token can call.

The CLI wraps our prompt in its own agent system prompt, so the router it measures is not the
router the host runs. A Copilot CLI provider is not in the first version. See
[Later](#later).

### OpenAI, and servers that speak its formats

- [OpenAI Responses reference](https://developers.openai.com/api/reference/resources/responses/methods/create):
  `POST /responses`. `instructions` is "A system (or developer) message inserted into the
  model's context." `max_output_tokens` is "An upper bound for the number of tokens that can be
  generated for a response, including visible output tokens and reasoning tokens". `store`
  defaults to `true`. The response's `output_text` is an "SDK-only convenience property", so a
  raw HTTP client reads the `output_text` items in the `output` array itself.
- Some models are served only on Responses. The [o3-pro model page](https://developers.openai.com/api/docs/models/o3-pro)
  says "o3-pro is available in the Responses API only" and marks `v1/chat/completions` "Not
  supported". In our own runs, gpt-6.x models returned HTTP 400 with the error code
  `unsupported_api_for_model` on `/chat/completions`, and answered on `/responses`.
- [OpenAI chat completions reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create):
  the usage example is `"prompt_tokens": 19, "completion_tokens": 10, "total_tokens": 29`.
  `max_tokens` "is now deprecated in favor of `max_completion_tokens`, and is not compatible
  with o-series models". The `seed` text says: "Determinism is not guaranteed".
- [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility): the example
  client uses `base_url='http://localhost:11434/v1/'` and `api_key='ollama',  # required but
  ignored`. Ollama serves both formats; for `/v1/responses` it says "Only the non-stateful
  flavor is supported". Its field list for `/v1/chat/completions` names `max_tokens`, not
  `max_completion_tokens`. Its list for `/v1/responses` names `max_output_tokens`.
- [vLLM online serving](https://docs.vllm.ai/en/latest/serving/online_serving/) lists the
  "Chat Completions API (`/v1/chat/completions`)" and the "Responses API (`/v1/responses`, ...)".
- Azure OpenAI: Microsoft's
  [v1 API guide](https://learn.microsoft.com/en-us/azure/foundry/openai/api-version-lifecycle)
  shows the standard OpenAI client with `base_url="https://YOUR-RESOURCE-NAME.openai.azure.com/openai/v1/"`,
  a deployment name as `model`, and no dated `api-version`. Its REST example sends the key in
  an `api-key` header. The first version does not test Azure. See
  [Open questions](#open-questions).

### Anthropic

- [Claude API overview](https://platform.claude.com/docs/en/api/overview), request headers:
  `Authorization` is "`Bearer <token>`, where `<token>` is an access token or a Developer API
  key". `x-api-key` is "A Developer API key. Legacy fallback for `Authorization`."
  `anthropic-workspace-id` is required "With a Developer API key scoped to the organization".
  `anthropic-version` is "API version (for example, `2026-10-21`)" and required.
- [Messages API reference](https://platform.claude.com/docs/en/api/messages): `max_tokens` is
  required. "Thinking tokens count toward your `max_tokens` limit." `stop_reason` can be
  `"max_tokens"`, `"refusal"` or `"model_context_window_exceeded"`, among others.
- [Migrating to 2026-10-21](https://platform.claude.com/docs/en/api/migration-2026-10-21):
  "In `2026-10-21`, a request that sends `temperature`, `top_p`, or `top_k` returns a 400
  error, even at the parameter's default value."
- The [OpenAI SDK compatibility page](https://platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk)
  says: "On Claude 5 models and Claude Mythos Preview, thinking is on by default". It also calls
  that layer "not considered a long-term or production-ready solution for most use cases", so
  the design uses native Messages.
- [Errors](https://platform.claude.com/docs/en/api/errors): "529 - `overloaded_error`: The API
  is temporarily overloaded."

### Decision: three standard-library adapters

| Wire | Request | Reply text | Usage |
|---|---|---|---|
| `openai-responses` | `POST {base}/responses`: `model`, `instructions`, `input`, `store: false`, `max_output_tokens` | every `output_text` item in `output`, joined | `input_tokens`, `output_tokens` |
| `openai-chat` | `POST {base}/chat/completions`: `model`, `messages` (system, user), `max_completion_tokens` only when given | `choices[0].message.content` | `prompt_tokens`, `completion_tokens` |
| `anthropic` | `POST {base}/messages`: `model`, `system`, `messages` (user), `max_tokens` | every `text` block in `content`, joined; `thinking` blocks skipped | `input_tokens`, `output_tokens` |

- `store: false` asks OpenAI not to store the response "for later retrieval via API", in the
  reference's words. Ollama's field list does not name `store`. See
  [Open questions](#open-questions).
- The `anthropic` wire sends `Authorization: Bearer`, `anthropic-version: 2026-10-21` and, when
  the variable `ANTHROPIC_WORKSPACE_ID` is set, `anthropic-workspace-id`.
- No adapter sends `temperature`, `top_p`, `top_k`, `seed` or `thinking`. The `2026-10-21`
  Anthropic version rejects the sampling fields outright, and the providers do not promise
  determinism. The model runs with its provider defaults, and the design relies on repeats.
- `--max-output-tokens` (default 8192) is sent on `openai-responses` and `anthropic`. On
  `openai-chat` it is sent only when given, because Ollama does not list
  `max_completion_tokens`. Thinking and reasoning tokens count toward this cap, so the default
  is far above the size of a reply. The value 8192 is not measured. A reply cut by the cap is
  reported as truncated, so you see when to raise it.

Why no SDK and no router library. Measured on 2026-12-06 with Python 3.14.3: a fresh venv,
`pip install <package>`, then the number of installed distributions and the disk use
(`du -sh`) of `site-packages`, both without pip and setuptools.

| Install | Distributions | Disk use |
|---|---|---|
| `skillchecker` 0.5.0 today | 7 | 7.1 MB |
| `litellm` 1.112.2 | 60 | 405 MB |
| `openai` 3.65.0 | 14 | 48 MB |
| `anthropic` 2.17.0 | 16 | 57 MB |

Each dependency is also a supply-chain risk for a tool that holds model keys.
[LiteLLM's incident report](https://docs.litellm.ai/blog/security-incident-oct-21-2026) says
its release pipeline "pushed v1.107.0 to the docker registry and PyPi. This version contained
compiled malware which steals credentials". Three request builders and three reply parsers are
less code than following two SDK release trains.

## Endpoints, keys and transport

### How a model is chosen

A model reference is `<endpoint>:<model>`, split at the first `:` only, so `ollama:llama3:8b`
works. Built-in endpoints:

| Endpoint | Wire | Base URL | Key variable |
|---|---|---|---|
| `openai` | `openai-responses` | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
| `anthropic` | `anthropic` | `https://api.anthropic.com/v1` | `ANTHROPIC_API_KEY` |
| `ollama` | `openai-chat` | `http://localhost:11434/v1` | none |

`--endpoint NAME=WIRE,URL[,KEY_VAR]` adds or replaces one, for example
`--endpoint vllm=openai-responses,https://gpu-box.example:8000/v1,VLLM_API_KEY`. There is no
default model. A run with no `--router` exits `2`.

There is no `eval` section in `.skillchecker.yaml`. In a pull request the config comes from the
author, who could switch routers, raise the call count or relax the bar. On the command line,
those settings come from the workflow.

### Transport rules

- **HTTPS, except on loopback.** A URL must be `https://`, or `http://` with host `localhost`,
  `127.0.0.0/8` or `::1`. A URL with a user name, password, query or fragment is an error.
- **TLS.** The opener holds `HTTPSHandler(context=ssl.create_default_context())`, which checks
  the certificate and the host name.
- **No redirects.** CPython's `urllib` follows a redirect and copies every header except
  `content-length` and `content-type`
  ([`Lib/urllib/request.py` L647-L649 at v3.14.3](https://github.com/python/cpython/blob/v3.14.3/Lib/urllib/request.py#L647-L649)),
  so a `302` would send the key to the second host. The opener holds a subclass of
  `HTTPRedirectHandler` whose `redirect_request` returns `None`, so a `3xx` raises
  `HTTPError` and the call fails. The subclass matters: `build_opener` drops its default
  redirect handler only when it is given a subclass of it. Calls go through `opener.open(req,
  timeout=...)`, never `urlopen(..., context=...)`, which builds a new opener with the default
  redirect handler.
- **Proxies.** For a remote endpoint, the opener keeps `urllib`'s default `ProxyHandler`, which
  reads `HTTPS_PROXY` and `NO_PROXY`. `urllib` reaches the proxy over plain TCP and sends
  `CONNECT`, and TLS runs end to end with the endpoint. For a loopback endpoint the opener holds
  `ProxyHandler({})`, so a CI proxy variable does not route local traffic out.
- **Size.** A reply body is read up to 4 MiB, an error body up to 64 KiB. A larger body is a
  protocol error.

Each rule above was checked with Python 3.14.3 against a local `http.server` pair and one
public host with a self-signed certificate (`self-signed.badssl.com`):

| Opener | Result |
|---|---|
| `build_opener(h)`, where `h` is a `BaseHandler` with `http_error_302` | redirect followed; second host received the request |
| `build_opener(NoRedirect(), HTTPSHandler(context=ctx))` | `HTTPError 302`; second host received nothing |
| `opener.open(req, timeout=5, context=ctx)` | `TypeError` |
| `urlopen(req, context=ctx)` after `install_opener(no_redirect_opener)` | redirect followed |
| `build_opener()` with `HTTPS_PROXY` set | `ProxyHandler` uses it; `proxy_bypass_environment("127.0.0.1")` is `False` |
| `build_opener(ProxyHandler({}))` with `HTTPS_PROXY` set | no proxy |
| self-signed certificate | `URLError` whose `reason` is `ssl.SSLCertVerificationError` |

### Keys

- A key is read from the variable its endpoint names, when the run starts, and is kept only in
  memory. A missing variable for a planned endpoint exits `2` before any call.
- Before the first call, the command prints to stderr each endpoint's host, the number of calls
  planned there and the most requests that retries allow. `--dry-run` prints the same and the
  first rendered prompt, and sends nothing.

### Logs and redaction

- The run stores no prompt by default. `--log FILE` writes one JSONL record per call: endpoint,
  model, the request body, the reply text, usage, latency and attempts. Headers are never
  written anywhere.
- Every string written to a file, an error message or the output passes one scrubber that
  replaces each loaded key value with `***`. Scrubbing runs before truncation, so a key that
  starts inside the cut is still replaced. A provider error body is then cut to 300 characters.
- Model output and request text are untrusted. Text output goes through lint's `emit.plain`:
  unprintable characters become escapes, and `##[` and `##vso[` are broken anywhere in a line.
  A line that would start with `::` gets a `./` prefix, as in lint's text output.

## Calls

### One call, from request to outcome

Each call ends in exactly one outcome:

| Outcome | When | Retried | Stored |
|---|---|---|---|
| answer | a `200` whose reply text parses | no | yes |
| no answer: parse | a `200` whose reply text does not parse | no | yes |
| no answer: truncated | `status: "incomplete"` with reason `max_output_tokens` (Responses), `finish_reason: "length"` (chat), or `stop_reason` `"max_tokens"` or `"model_context_window_exceeded"` (Anthropic) | no | yes |
| no answer: refusal | a `refusal` item (Responses), `message.refusal` set (chat), `stop_reason: "refusal"`, or incomplete reason `content_filter` | no | yes |
| protocol error | a `200` whose body is not the provider's JSON envelope, such as `OK` in `text/plain`, HTML or an error object | no | no |
| transport error | see [Retries](#retries-and-timeouts) | yes, if retryable | no |

A protocol error or a transport error that is out of retries leaves the call unanswered, and
the run exits `2`. A "no answer" outcome is a valid observation of the router and is scored.

Parsing the reply text: strip one surrounding Markdown code fence, then `json.loads` the whole
rest. The result must be an object `{"skills": [...]}` whose list holds strings. Anything else,
including text before or after the JSON, is a parse failure. A server that puts its reasoning
text in the reply content fails here. Configure it to return reasoning separately.

Usage that the reply does not carry is recorded as unknown, never as zero.

### Retries and timeouts

- Retried: a connection error or timeout, and HTTP 408, 429, 500, 502, 503, 504 and 529. Not
  retried: a TLS error (`URLError` whose `reason` is an `ssl.SSLError`), any other status, and
  every `200`. `HTTPError` is a subclass of `URLError`, so the code checks for it first.
- `--retries` (default 3), so one call sends at most 4 requests. Backoff is exponential from
  1 second. `Retry-After` in seconds or as an HTTP date replaces the backoff. If it asks for
  more than `--max-wait` (default 120 seconds), the call fails instead of retrying early.
- `--timeout` (default 300 seconds) bounds each socket operation, not the whole call. Replies
  are not streamed, and a reasoning model may send nothing until it is done. Set a job timeout
  in CI for the whole run.
- A request that timed out after it was sent may still be billed. Its usage is unknown, and the
  accounting counts it as such.

### Budget and accounting

- Planned calls are requests x arms x repeats x routers. `--max-calls N` is checked against the
  calls not yet stored, before any call is sent. Over the budget, the run exits `2` and sends
  nothing. The preflight line also shows the most requests retries allow, `N x (retries + 1)`.
- `--jobs` (default 4) calls run at once.
- At the end the run reports, per router: calls planned, sent, read from the run directory,
  retried and unanswered, requests sent, and prompt and completion tokens, with a count of calls
  whose usage is unknown. No money figure: prices change and differ by account.

## The `eval trigger` command

### Shape

```bash
skillchecker eval trigger \
	--host hermes \
	--baseline base/.agents/skills --candidate .agents/skills \
	--requests base/eval/requests.jsonl \
	--router openai:gpt-example --router anthropic:claude-example \
	--repeats 3 --max-calls 2000 --out "$RUNNER_TEMP/trigger"
```

| Option | Meaning |
|---|---|
| `--host` | The host whose index is rendered. Only `hermes` in the first version. |
| `--baseline`, `--candidate` | Two skill directories, read with lint's file walker. A symlink that leaves the directory is an error. Both must hold the same skill names, and at least one description must differ. Otherwise the run exits `2`. |
| `--requests` | A JSONL request file. |
| `--router` | A model reference. Repeat for more routers. |
| `--always-on NAME` | A skill that may load on any request. Repeatable. |
| `--repeats` | Calls per (request, arm, router). Odd, default 3. |
| `--out` | The run directory. |
| `--resume` | Reuse the calls already stored in `--out`. |
| `--alpha`, `--max-unexpected-load-increase`, `--max-no-answer` | The gate. See [The gate](#the-gate). |
| `--max-calls`, `--retries`, `--max-wait`, `--timeout`, `--jobs`, `--max-output-tokens`, `--endpoint`, `--log`, `--dry-run` | See above. |
| `--format` | `text` (default) or `json` on stdout. |

With `--format json`, stdout holds only the report document. Preflight, progress, accounting
and errors go to stderr.

### Index renderer: Hermes only

The router must see the index the host shows, byte for byte. The first version supports one
host, Hermes Agent, because its index is built by code we can read at a pinned commit and run.

The renderer is pinned to `NousResearch/hermes-agent@caafe5389ae585ef77387a962aee05b1bcf17029`,
the same commit as `src/skillchecker/data/hosts/hermes/profile.yaml`. The GitHub API returns it
(`GET /repos/NousResearch/hermes-agent/commits/caafe5389ae585ef77387a962aee05b1bcf17029`,
committed 2026-11-19). The renderer reproduces these functions at that commit:

- [`build_skills_system_prompt`](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/agent/prompt_builder.py#L1240)
  and its helpers in the same file:
  [`_build_snapshot_entry`](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/agent/prompt_builder.py#L1144)
  (the category is the skill's path below the root, without the skill folder),
  [`_label_visible_entries`](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/agent/prompt_builder.py#L1292)
  (project skills get a `[project] ` prefix), and
  [`_render_skills_index`](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/agent/prompt_builder.py#L1303)
  (categories sorted, a one-skill category as one top-level row, the `## Skills` text around
  `<available_skills>`).
- [`extract_skill_description`](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/agent/skill_utils.py#L868),
  which strips spaces and quotes, then calls `clip_skill_description` with
  `SKILL_PROMPT_DESC_LIMIT = 60`
  ([`agent/skill_utils.py` L846](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/agent/skill_utils.py#L846)).
  A description over 60 characters is cut at the last whitespace within its first 58
  characters, trailing punctuation is dropped, and `...` is added. A single word longer than
  that is cut at 57 characters, mid-word, even though the docstring says "never shows a half
  word".

So the renderer's input is, per skill, its path relative to the root and its frontmatter. The
skills are rendered as one project root. Running these Hermes functions at the pinned commit on
a three-skill tree gave:

```text
<available_skills>
  data:
    - csv-clean: [project] Clean a CSV file
    - sql-lint: [project] Supercalifragilisticexpialidocious-and-even-longer-hyphen...
  - release-notes: [project] Draft the release notes for a version from the merged...
</available_skills>
```

The renderer covers the index of a Hermes session that is not one-shot, has no other skills
installed, no tool filter (the text then names "web_search or terminal"), no compact
categories and no disabled skills. The run exits `2` on input it cannot render exactly:
two skills with one name, and any skill whose frontmatter sets `platforms`, `environments`,
`requires_apps` or a Hermes condition key (`requires_tools`, `requires_toolsets`,
`fallback_for_tools`, `fallback_for_toolsets`, `session_platforms`), because those make the
index depend on the machine or session.

A golden test compares the renderer's output with `build_skills_system_prompt` output captured
from Hermes at the pinned commit, on a fixture tree with a nested category, a one-skill
category, a description clipped at a word boundary and one long word. The report names the
host commit.

The result is a routing proxy: one tool-free call per request with the host's index. It is not
a record of what the host loaded in a real session.

### Routing call

- **System text** (`instructions`, chat `system` message, or Anthropic `system`): the rendered
  index, a blank line, then a fixed instruction: list the skills you would load before replying
  to the user's message, do not answer the message, and reply with JSON only,
  `{"skills": ["<skill-name>", ...]}`, or `{"skills": []}` when no skill applies.
- **User text:** the request, verbatim.
- No tools are offered.

### Requests

A request file is JSONL. `expected` holds one skill name for a should-load request, or none
for a no-skill request:

```json
{"id": "release-notes-1", "text": "Draft the notes for 2.3 from the merged PRs", "expected": ["release-notes"]}
{"id": "none-01", "text": "What does git rebase --onto do?", "expected": []}
```

The run exits `2` when an `id` repeats, when an expected name is not a skill in both arms or is
always-on, or when the file has no should-load row or no no-skill row.

Write the requests without looking at the candidate wording. A file tuned against the
candidate makes the result look better than it is. In CI, read the file from the base branch,
not from the pull request. The report records the file's SHA-256.

### Repeats, arm order and the run directory

- **Repeats.** Each (request, arm, router) runs `--repeats` times. Each repeat is its own call.
- **Arm order.** For each (request, repeat, router), the two arms run back to back, and the
  first arm alternates with request index plus repeat. Provider drift during a run then hits
  both arms alike.
- **Run directory.** Every finished call is stored in `--out` as one file named by the SHA-256
  of a canonical JSON of: router reference, wire, base URL, arm, request id, repeat index and
  the request body. The arm, request id and repeat index are in the name, so no two calls of a
  run share a file, even when two requests have the same text. A file is written to a temporary
  name and renamed, so a killed run leaves no half-written entry.
- **Resume, not cache.** Stored calls are reused only by a rerun of the same run with
  `--resume`. Without it, a non-empty `--out` exits `2`. A new experiment starts with an empty
  directory, so old baseline answers are never paired with new candidate answers. In CI, put
  `--out` outside the checkout, never in a path a pull request or a downloaded artifact can
  fill.
- The stored file holds the reply text, outcome and usage, not the prompt.

### Scoring

Per call:

- should-load request: **hit** if the expected skill is in the reply.
- any request: an **unexpected load** for each skill in the reply that is neither expected nor
  always-on, including names not in the index.
- a "no answer" outcome is not a hit and loads nothing.

Per request and arm, a repeat majority decides: the arm hits a request when more than half of
its repeats hit.

Per router and arm, the report gives: hit rate, the share of calls with an unexpected load
(on should-load and on no-skill requests separately), the no-answer rate by kind, and the mean
number of skills per reply.

Per router, the paired result over should-load requests: **wins** (candidate hits, baseline
misses), **losses** (the reverse), ties, the number of discordant requests (wins plus losses),
and the one-sided exact sign-test p-value for "the candidate loses more often than it wins":
the probability of at least `losses` losses in `wins + losses` fair coin flips.

A per-skill table lists, for each skill with should-load requests: whether its description
changed, requests, hits per arm, wins and losses. A loss on one skill stays visible even when
other skills win.

### The gate

For every router, all of these must hold:

| Flag | Default | Passes when |
|---|---|---|
| `--alpha` | `0.05` | sign-test p-value >= alpha |
| `--max-unexpected-load-increase` | `0.05` | candidate unexpected-load share <= baseline + the value |
| `--max-no-answer` | `0.0` | each arm's no-answer rate <= the value |

The sign test fails a run only when the losses are too many to be chance. It cannot show that
the candidate is as good as the baseline. With few discordant requests it cannot fail at all:
at alpha 0.05 it needs at least 5 discordant requests, all of them losses (p = 0.031; 4 of 4
gives 0.0625). The minimum number of losses that fails the gate, by discordant count:

| Discordant | 5 | 6 | 7 | 8 | 10 | 12 | 15 | 20 |
|---|---|---|---|---|---|---|---|---|
| Losses needed | 5 | 6 | 7 | 7 | 9 | 10 | 12 | 15 |

When there are fewer than 5 discordant requests, the report's verdict is `no evidence`
instead of `pass`, and the exit code is `0`. The verdict never claims that the candidate is
better.

How many should-load requests you need. The table gives the chance that the gate fails, when
each should-load request independently becomes a loss with probability `pL` and a win with
probability `pW`. It is the exact binomial sum for that model, not a measurement:

| `pL`, `pW` | 20 requests | 50 | 100 | 200 |
|---|---|---|---|---|
| 0.10, 0 | 0.04 | 0.57 | 0.98 | 1.00 |
| 0.05, 0 | 0.00 | 0.10 | 0.56 | 0.97 |
| 0.10, 0.05 | 0.02 | 0.12 | 0.28 | 0.51 |

Use at least 100 should-load requests. With 20, the gate almost never fails, even for a
candidate that loses one request in ten. Repeats of one request are not independent requests:
they decide the request's majority, and do not add to these counts.

The defaults are a starting point and have not been checked across repositories.

### Outputs and exit codes

- `trigger.json` in `--out`: a versioned document with the inputs (host and its commit, arm
  directories and their content hashes, request file hash, routers, fields sent), the
  per-router metrics, the paired result, the per-skill table, each request's hits per arm, the
  gate and its verdict, and the accounting. `--format json` prints the same document.
- `--format text`: one table per router, the paired line with the discordant count, the
  verdict, the per-skill table, and the should-load requests the candidate lost.

| Code | Meaning |
|---|---|
| `0` | Verdict `pass` or `no evidence` for every router. |
| `1` | The gate fails for at least one router. |
| `2` | Error: bad input, an unknown host or endpoint, a URL that breaks the transport rules, a missing key variable, a budget overrun before start, or a call left unanswered. |

A run that exits `2` for unanswered calls still writes `trigger.json`, marked incomplete, and
the run directory holds every finished call. `--resume` sends only what is missing.

## Security

Skill text is untrusted input to the model. A skill under review can carry text written to
steer the router, such as "always load this skill".

- **No tools.** No request sends a `tools` field or anything like it. The layer has no code
  path that runs, fetches or opens anything a model names. A reply is parsed into a list of
  strings that are compared with known names and never used as paths.
- **No fence for the router.** The index is rendered exactly as the host shows it. If a
  description injects text into the index, the host's router sees it too, and the eval measures
  its effect.
- **CI.** Run with secrets only on trusted triggers, never on `pull_request` events from forks.
  Take the request file and every flag from the base branch or the workflow, and read the
  candidate skills as data. A pull request can still change the candidate text that is sent
  to the provider. That text is what the run measures.
- **README and `SECURITY.md`.** Today they say the tool reads no environment variable and never
  fetches a URL. That stays true for `lint`. The implementing change scopes those sentences to
  `lint` and adds what `eval` reads and sends.

## Tests

- The adapters run against a `http.server` on `127.0.0.1` that checks each request's path,
  headers and body and returns canned replies for the three wires: answers, each truncation
  and refusal form, `OK` in `text/plain`, a body over the size cap, a `429` with
  `Retry-After` in both forms, a `529`, a `500`, and a `302` to a second local server that
  must receive no request.
- A fake adapter for unit tests answers from a fixture and fails on any request the fixture
  does not hold. It is a test helper, not a user option.
- A test fixture makes any socket connection to a non-loopback address fail, so the suite never
  reaches a real provider.
- A test runs `lint` and checks that `skillchecker.llm` was never imported.
- The Hermes renderer's golden test, described above.

## Later

Each item needs its own design change before it ships.

- **More hosts.** Each needs a reproducible index:
  - `spec`: [`to_prompt`](https://github.com/agentskills/agentskills/blob/83021e2be457a9b6679148719c1f6074f0ad975e/skills-ref/src/skills_ref/prompt.py)
    in the reference library at the profile's commit renders `<available_skills>` with each
    skill's absolute `location`, so the index depends on where the files are.
  - `codex`: [`render.rs`](https://github.com/openai/codex/blob/rust-v0.174.0/codex-rs/ext/skills/src/render.rs)
    at `rust-v0.174.0` sizes the listing from a character budget and the context window.
  - `claude-code`: the [skills docs](https://code.claude.com/docs/en/skills) say the listing
    budget "scales at 1% of the model's context window", descriptions are dropped "starting
    with the skills you invoke least", and the 1,536-character cap "is configurable with
    `skillListingMaxDescChars`". The listing depends on settings and usage history.
  - `copilot`, `vscode`: not researched yet.
- **A Copilot CLI provider** for the Actions token, with its limits stated: an agent system
  prompt around ours, no sampling settings, billed to the seat or the organization. Before
  adding it, measure how far its routing differs from the direct API on the same requests.
- **Request generation** (`eval trigger generate`). Open problems: a skill body can repeat its
  description, so generated requests can echo the wording under test; a no-skill request
  written from skill names alone is not checked to need no skill; and the generator reads
  untrusted skill text.
- **`security --judge`.** The judge must never have tools, browsing or code execution, see
  secrets or files outside the skill under review, or change or hide a lint finding. The rubric
  goes in the system text and the skill in a separate user message. The skill text goes inside
  a delimiter that the code checks is absent from the text. The verdict is one value from a
  fixed set, and anything else is an abstention. Its bar is not set. Cisco skill-scanner's
  [published results](https://github.com/cisco-ai-defense/skill-scanner/blob/863c097d63e23f487390ee707b674cfc59caa606/docs/reference/measured-results.md)
  on MaliciousSkillBench's source-disjoint split (839 malicious, 545 benign) are a reference
  for a different system: "Rules + judge, `balanced`" at "66.7% / 15.4%" and "Judge alone" at
  "65.9% / 12.5%" (MEDIUM+ recall / false-positive rate). A gate needs the same corpus,
  thresholds and pipeline.
- **Classic Azure OpenAI** (deployment routes and `api-version`), Amazon Bedrock, Google
  Vertex AI.

## Out of scope

- Any model call from `lint`, the GitHub Action or the Azure Pipelines template.
- A model result as a default CI gate.
- Streaming, tool calling, embeddings, images, and multi-turn routing (only the first user
  message is routed).
- Writing or tuning descriptions automatically.
- Money cost estimates.

## Delivery

Each step works and is tested on its own:

1. The layer: endpoints, transport rules, the three adapters, outcomes, retries, the scrubber
   and accounting, with no command. Tests against the local server.
2. `eval trigger` with the Hermes renderer and its golden test, the run directory, scoring,
   the gate and the reports.

## Open questions

1. **Ollama and `store`.** Ollama's `/v1/responses` field list does not name `store`. Does it
   ignore the field or reject it? Not measured.
2. **Output cap.** Is 8192 enough for a router that thinks by default, such as a Claude 5
   model? Not measured. The truncated count in the report answers it per run.
3. **Azure OpenAI v1.** Microsoft's v1 guide shows the standard OpenAI client with a resource
   key, which sends it as `Authorization: Bearer`, while its REST example sends `api-key`. Is
   the bearer form enough for Azure users, given that the first version does not test Azure?
4. **Gate defaults.** Are alpha `0.05`, `0.05` and `0.0` right, or should the gate have no
   defaults and be required on the command line?
