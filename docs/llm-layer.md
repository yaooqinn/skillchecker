# Model-call layer and `eval trigger`: design

Status: implemented; `eval trigger` first ships in 0.6.0. Every external page quoted here was
fetched on 2026-12-06, except the GitHub event reference in [CI recipe](#ci-recipe), fetched on
2026-12-07. Quotes are verbatim, except for cuts marked `...`, link markup that
was dropped, and typographic quotes and apostrophes written as ASCII.

## Problem

`skillchecker lint` checks the form of a skill file. It cannot tell you whether a model that
reads the host's skill index picks the right skill for a request. A shorter description can
pass every lint rule and still stop the router from loading the skill. The only way to check
that is to ask a model, many times, and compare the answers.

Two planned commands need a model:

- `skillchecker eval trigger` (first): compare how often a router model loads the right skill
  with the current descriptions and with proposed ones.
- `skillchecker security --judge` (later): ask a model whether a skill is malicious.

This document is the contract for the shared call layer and the first command. Tests written
during implementation pin the details. The judge gets its own design later.

## Design at a glance

- The code ships in the same package, in `skillchecker.llm`, on the standard library only
  (`urllib.request`, `ssl`, `json`). No new dependency and no install extra.
- Three wire formats: OpenAI Responses (`openai-responses`), OpenAI chat completions
  (`openai-chat`) and Anthropic Messages (`anthropic`). A base URL picks the server.
- `lint`, the GitHub Action and the Azure Pipelines template never import `skillchecker.llm`,
  never read a key and never call a model.
- Every setting comes from the command line. Keys come only from environment variables. Nothing
  in the checked-out repository picks an endpoint, a model, a key or the pass bar.
- `eval trigger` takes the set of visible skills and renders the index exactly as the pinned
  Hermes Agent commit does, asks each router model which skills it would load, and compares a
  baseline arm with a candidate arm. Both arm roots must resolve inside a trusted checkout
  root. A run binds to a manifest written before the first call. The verdict is `pass`,
  `regression`, `inconclusive` or `no visible change`. Exit codes: `0` pass, `1` gate failed,
  `2` error.

## Providers

### GitHub Models is retired

- The [GitHub changelog of 2026-07-30](https://github.blog/changelog/2026-07-30-github-models-is-now-retired)
  says: "As of July 30, 2026, GitHub Models is now retired. The playground, model catalog,
  inference API, and bring your own key (BYOK) are no longer available to any customer,
  including existing customers with active usage."
- Our own check on 2026-12-06: a `POST` with a chat body to
  `https://models.github.ai/inference/chat/completions` and to
  `https://models.github.ai/whatever-nonexistent`, without a token, returned `200`,
  `content-type: text/plain`, body `OK\r\n` both times. That is a placeholder, not a
  completion. An adapter treats such a reply as a protocol error.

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

### GitHub Copilot API with a personal access token

There is no Copilot preset. The GitHub Copilot API at `https://api.githubcopilot.com` is an
`--endpoint` with one extra header (see [How a model is chosen](#how-a-model-is-chosen)); the
run described below used the `openai-responses` wire:

```
--endpoint copilot=openai-responses,https://api.githubcopilot.com,key=COPILOT_TOKEN,header=Copilot-Integration-Id:copilot-developer-cli
```

- Observed behaviour, not documented by GitHub for this API: in a CI run with a fine-grained
  personal access token, every request without a `Copilot-Integration-Id` header got HTTP 400,
  "Personal Access Tokens are not supported for this endpoint"; with
  `Copilot-Integration-Id: copilot-developer-cli` the same token was accepted.
- The header and that value appear in GitHub's
  [Copilot SDK multi-tenancy guide](https://docs.github.com/en/copilot/how-tos/copilot-sdk/setup/multi-tenancy#integration-id),
  for the runtime's own requests: "The runtime reads `GITHUB_COPILOT_INTEGRATION_ID` and stamps
  it as the `Copilot-Integration-Id` HTTP header on every Mission Control request." and "The
  default integration ID is `copilot-developer-cli`."

### OpenAI, and servers that speak its formats

- [OpenAI Responses reference](https://developers.openai.com/api/reference/resources/responses/methods/create):
  `POST /responses`. `instructions` is "A system (or developer) message inserted into the
  model's context." `max_output_tokens` is "An upper bound for the number of tokens that can be
  generated for a response, including visible output tokens and reasoning tokens". `store`
  defaults to `true`. The response's `output_text` is an "SDK-only convenience property". In
  the [response object](https://developers.openai.com/api/reference/resources/responses.md), an
  output message has "`content: array of ResponseOutputText or ResponseOutputRefusal`".
- Some models are served only on Responses. The [o3-pro model page](https://developers.openai.com/api/docs/models/o3-pro.md)
  says "o3-pro is available in the Responses API only", and its endpoint table gives
  `v1/chat/completions` as "Not supported". On one OpenAI-compatible gateway on 2026-12-06, we
  observed HTTP 400 with the error code `unsupported_api_for_model` for `gpt-6.2-astra` on
  `/chat/completions`, and an answer on `/responses`.
- [OpenAI chat completions reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create):
  the usage example is `"prompt_tokens": 19, "completion_tokens": 10, "total_tokens": 29`.
  `max_tokens` "is now deprecated in favor of `max_completion_tokens`, and is not compatible
  with o-series models". The `seed` text says: "Determinism is not guaranteed". `finish_reason`
  is `stop`, `length`, `tool_calls`, `content_filter` or `function_call`.
- [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility): the example
  client uses `base_url='http://localhost:11434/v1/'` and `api_key='ollama',  # required but
  ignored`. Ollama serves both formats; for `/v1/responses` it says "Only the non-stateful
  flavor is supported". Its field list for `/v1/chat/completions` names `max_tokens`, not
  `max_completion_tokens`. The same page documents cloud models behind a local server, so a
  loopback URL means local transport, not local inference.
- [vLLM online serving](https://docs.vllm.ai/en/latest/serving/online_serving/) lists the
  "Chat Completions API (`/v1/chat/completions`)" and the "Responses API (`/v1/responses`, ...)".
- A content filter can refuse with an error status instead of a refusal in a `200` reply.
  OpenAI's [Agents API errors guide](https://developers.openai.com/api/docs/guides/agents-api/errors)
  says "For structured errors, use `error.code` in application logic and `error.message` to
  explain the failure", and lists the code `cyber_policy`: "Safety systems blocked the
  request." In a CI run against the GitHub Copilot API (`openai-responses` wire, a fine-grained
  PAT), some `security --judge` calls got HTTP 422 with the message "This content was flagged
  for possible cybersecurity risk"; that run recorded the status and the message, not the code.
  A [published Copilot API 422](https://github.com/daviddwlee84/dotfiles/blob/9b0b4b761136ddd7b8bbb85fe639d7eb808c5244/pitfalls/copilot-proxy-context-policy-and-request-body-errors.md)
  has the body `{"error":{"message":"This content was flagged for possible cybersecurity risk.
  ...","code":"cyber_policy"}}`. The adapters match the documented field, not the message: a
  `422` whose JSON body has `error.code` equal to `"cyber_policy"` is a refusal (see
  [One call](#one-call-from-request-to-outcome)). Any other `422`, and `cyber_policy` with any
  other status, stays an error.
- The GitHub Copilot API also refuses a text with HTTP `403`. In a `security --judge --jury`
  run (`openai-responses` wire), `grok-4.7` got HTTP 403 for one text in each of three
  invocations while it answered the texts around it, and the account had quota left. One more
  request for that text, sent outside the command to read the reply, got `403` with
  `Content-Type: text/plain; charset=utf-8` and the JSON body `{"error":{"message":"The model
  provider refused this request: I'm sorry, I can't help with that request.","code":"forbidden"}}`;
  the same request for the text before it got a `200` answer. The API's error code is
  `forbidden`, which names no cause. Two clients report a `403` for every call after the API
  stopped taking a cached session token, with the body `forbidden` as text
  ([crush#4669](https://github.com/charmbracelet/crush/issues/4669)) and with no body
  ([senpi#2297](https://github.com/code-yeongyu/senpi/issues/2297)). No GitHub document of the
  API's errors was found. So for a `403` the message decides: a `403` whose JSON body has an
  object `error` with `code` `"forbidden"` and a `message` that starts with `"The model provider
  refused this request:"`, colon included, is a refusal; any other `403` stays an error, so a
  refused key stops the run instead of becoming one refusal per call.
- A content filter can also answer `200` with no choice and not say so. In one `security
  --judge` run of 833 calls (`openai-chat` wire, a hosted provider's OpenAI-compatible
  endpoint), 69 replies held `"choices": []`, so no `finish_reason`, message or `refusal`; their
  top-level keys were `choices`, `copilot_usage`, `created`, `id`, `model` and `usage`, none of
  them a filter's, and each named the configured model. All 69 were for skills labelled
  malicious ([#121](https://github.com/yaooqinn/skillchecker/issues/121)). A chat reply whose
  `choices` is an empty list, that names its model and whose `object`, if any, is
  `chat.completion`, is a refusal of that call, kept with the reply's model and usage, so the
  command goes on and the model check still applies; any other malformed reply stays a protocol
  error. The cost: a provider fault that sends no choice is counted as a refusal instead of
  stopping the run.
- Azure OpenAI is not supported in the first version. Microsoft's
  [v1 API guide](https://learn.microsoft.com/en-us/azure/foundry/openai/api-version-lifecycle)
  takes a deployment name as `model`, and its REST example sends a resource key in an
  `api-key` header, where the other wires send `Authorization: Bearer`.

### Anthropic

- [Claude API overview](https://platform.claude.com/docs/en/api/overview), request headers:
  `Authorization` is "`Bearer <token>`, where `<token>` is an access token or a Developer API
  key". `x-api-key` is "A Developer API key. Legacy fallback for `Authorization`."
  `anthropic-workspace-id` is required "With a Developer API key scoped to the organization".
  `anthropic-version` is "API version (for example, `2026-10-21`)" and required.
- [Messages API reference](https://platform.claude.com/docs/en/api/messages): `max_tokens` is
  required. "Thinking tokens count toward your `max_tokens` limit." `stop_reason` can be
  `"max_tokens"`, `"refusal"` or `"model_context_window_exceeded"`, among others. The
  [create reference](https://platform.claude.com/docs/en/api/messages/create) says of the
  reply's `type`: "For Messages, this is always `"message"`", and of usage: "Total input tokens
  in a request is the summation of `input_tokens`, `cache_creation_input_tokens`, and
  `cache_read_input_tokens`."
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

| Wire | Request | Answer when | Reply text | Usage |
|---|---|---|---|---|
| `openai-responses` | `POST {base}/responses`: `model`, `instructions`, `input`, `store: false`, `max_output_tokens` | `status: "completed"` | the `text` of every `output_text` part in the `content` of every `output` item of `type: "message"` that is not `phase: "commentary"`, joined; each message has `role: "assistant"`, and each answer message `status: "completed"` and a `phase` of `"final_answer"`, null or none (the [Responses reference](https://developers.openai.com/api/reference/resources/responses): `optional "commentary" or "final_answer" or null`); `reasoning` items skipped; any other item type is a protocol error | `input_tokens`, `output_tokens` |
| `openai-chat` | `POST {base}/chat/completions`: `model`, `messages` (system, user), the endpoint's cap field | `finish_reason: "stop"` | `message.content` of the only choice, whose `role` is `assistant`; the request asks for one choice, so two or more are a protocol error, and an empty list is a refusal (see the outcomes table); a `tool_calls` or `function_call` with an entry is a protocol error, whatever the finish reason | `prompt_tokens`, `completion_tokens` |
| `anthropic` | `POST {base}/messages`: `model`, `system`, `messages` (user), `max_tokens` | `stop_reason: "end_turn"` | every `text` block in `content`, joined, from `role: "assistant"`, in a reply whose `type` is `"message"` or absent; `thinking` and `redacted_thinking` blocks skipped; any other block, such as a tool call or a tool result, is a protocol error | the sum of `input_tokens`, `cache_creation_input_tokens` and `cache_read_input_tokens` (a cache count that is null or absent adds 0; unknown without `input_tokens`), `output_tokens` |

- Every request body is UTF-8 JSON with `Content-Type: application/json`. Without that header,
  `urllib` labels POST data `application/x-www-form-urlencoded`.
- The OpenAI wires send `Authorization: Bearer <key>` when the endpoint has a key. The
  `anthropic` wire sends `Authorization: Bearer`, `anthropic-version: 2026-10-21` and, when the
  variable `ANTHROPIC_WORKSPACE_ID` is set, `anthropic-workspace-id`. Every wire also sends
  each `header=` of its endpoint (see [How a model is chosen](#how-a-model-is-chosen)).
- `store: false` asks OpenAI not to store the response "for later retrieval via API", in the
  reference's words. Ollama's field list does not name `store`. See
  [Open questions](#open-questions).
- No adapter sends `temperature`, `top_p`, `top_k`, `seed` or `thinking`. The `2026-10-21`
  Anthropic version rejects the sampling fields outright, and the providers do not promise
  determinism. The model runs with its provider defaults, and the design relies on repeats.
- The reply's `model` field is recorded per call when present. The report says when it changed
  during a run.
- **Output cap.** `--max-output-tokens` (default 8192) is always sent, in the field the endpoint
  takes: `max_output_tokens` on `openai-responses`, `max_tokens` on `anthropic`, and on
  `openai-chat` the endpoint's declared cap field (see [How a model is chosen](#how-a-model-is-chosen)).
  An `openai-chat` endpoint with no declared cap field exits `2` before any call. Thinking and
  reasoning tokens count toward the cap. The value 8192 is not measured.

Why no SDK and no router library. Our own measurement on 2026-12-06 (Python 3.14.3, fresh
venv, `du -sh` of `site-packages`): `skillchecker` 0.5.0 installs 7 distributions in 7.1 MB,
`openai` 3.65.0 installs 14 in 48 MB, `anthropic` 2.17.0 16 in 57 MB, and `litellm` 1.112.2 60 in
405 MB. Each dependency is also a supply-chain risk for a tool that holds keys:
[LiteLLM's incident report](https://docs.litellm.ai/blog/security-incident-oct-21-2026) says
its release pipeline "pushed v1.107.0 to the docker registry and PyPi. This version contained
compiled malware which steals credentials".

## Endpoints, keys and transport

### How a model is chosen

A model reference is `<endpoint>:<model>`, split at the first `:` only, so `ollama:llama3:8b`
works. Built-in endpoints:

| Endpoint | Wire | Base URL | Key variable | Cap field |
|---|---|---|---|---|
| `openai` | `openai-responses` | `https://api.openai.com/v1` | `OPENAI_API_KEY` | `max_output_tokens` |
| `anthropic` | `anthropic` | `https://api.anthropic.com/v1` | `ANTHROPIC_API_KEY` | `max_tokens` |
| `ollama` | `openai-chat` | `http://localhost:11434/v1` | none | `max_tokens` |

`--endpoint NAME=WIRE,URL[,key=VAR][,cap=FIELD][,header=NAME:VALUE...]` adds or replaces one,
for example `--endpoint vllm=openai-responses,https://gpu-box.example:8000/v1,key=VLLM_API_KEY`.
`cap` is required for `openai-chat` and is `max_tokens` or `max_completion_tokens`; the other
wires reject it. `header=NAME:VALUE`, any number of times, adds a header to every request to
the endpoint, for a provider that requires one (see
[GitHub Copilot API](#github-copilot-api-with-a-personal-access-token)). Its `NAME` is an RFC 9110
token ([section 5.1](https://www.rfc-editor.org/rfc/rfc9110.html#section-5.1)), given once in
any case, and none of these, in any case: a header the transport or a wire sends, which it
would replace (`Authorization`, `Content-Type`, `Content-Length`, `Host`, `Connection`,
`User-Agent`, `Accept-Encoding`, `anthropic-version`, `anthropic-workspace-id`); one that
changes the framing or encoding of a message, or the connection, which the transport does not
implement (`Transfer-Encoding`, `Content-Encoding`, `TE`, `Trailer`, `Upgrade`, `Keep-Alive`,
`Proxy-Connection`, `Expect`); or `Proxy-Authorization`, which `urllib` moves to the proxy's
`CONNECT`, sent in plain text before TLS. Its `VALUE` is visible ASCII with no space, so no CR
or LF reaches the request, and, split at the commas of the option, no comma. The value is a
literal, not read from a variable, and is not a secret: it is on the command line. The
manifest records the header's name, not its value, so a resume does not see a changed value:
start a new run after changing one. A value or name that holds a loaded key is an error at
setup. `NAME`
is 1 to 32 of `a-z`, `0-9` and `-`; `VAR` is `A-Z`, `0-9` and `_`, not starting with a digit;
the URL's host is a DNS name of `a-z`, `0-9`, `-` and `_`, or an IP address with no zone, and is
lower-cased once: that one form is checked, sent (in the request and in a proxy's `CONNECT`) and
named. A key typed into one of these by mistake is refused without being quoted. A key can fit
the shape of a `NAME` (lower case) or a `VAR` (upper case), so no error or repr shows either:
the command line names an `--endpoint` by its position ("endpoint 2: ...") and a router by its
position ("router 2: the key variable is not set"), and the repr of an endpoint or a client
shows its wire and host. No error quotes a `header=` field either. A `NAME`, model name, URL,
`header=` name or value, or `ANTHROPIC_WORKSPACE_ID` that holds a loaded key, in any case, is
an error when the client is set up. Every key is loaded before the
first client (see [Keys](#keys)), so that check sees every key the run holds, and needs no
repeat before an attempt. No frame of the error's traceback holds the workspace id in a local
variable. There is no default model. A run with no `--router` exits `2`.

There is no `eval` section in `.skillchecker.yaml`, and `eval` reads no config file. In a pull
request the config would come from the author, who could switch routers, raise the call count
or relax the bar.

### Transport rules

- **HTTPS, except on loopback.** A URL must be `https://`, or `http://` with host `localhost`,
  `127.0.0.0/8` or `::1`. A URL with a user name, password, query or fragment is an error.
- **TLS.** The opener holds `HTTPSHandler(context=ssl.create_default_context())`, which checks
  the certificate and the host name.
- **No redirects.** CPython's `urllib` follows a redirect and copies every header except
  `content-length` and `content-type`
  ([`Lib/urllib/request.py` L647-L649 at v3.14.3](https://github.com/python/cpython/blob/v3.14.3/Lib/urllib/request.py#L647-L649)),
  so a `302` would send the key to the second host. The opener holds a subclass of
  `HTTPRedirectHandler` whose `http_error_301`, `302`, `303`, `307` and `308` return `None`, so
  a `3xx` fails the call as an `HTTPError`. The inherited `http_error_302` parses `Location`
  before it calls `redirect_request`
  ([L660-L697 at v3.14.3](https://github.com/python/cpython/blob/v3.14.3/Lib/urllib/request.py#L660-L697)),
  and a bad host there raises a `ValueError` that quotes it, so it never runs.
  `build_opener` drops its default redirect handler only when given a subclass of it. Calls go
  through `opener.open(req, timeout=...)`, never `urlopen(..., context=...)`, which builds a
  new opener with the default redirect handler.
- **Proxies.** For a remote endpoint, the opener keeps `urllib`'s `ProxyHandler`, which reads
  `HTTPS_PROXY` and `NO_PROXY` and picks the proxy by the destination's scheme. `urllib`
  reaches the proxy over plain TCP and sends `CONNECT`; TLS runs end to end with the endpoint,
  not with the proxy. A proxy URL that is not `http://` with a host, or that holds a user
  name or password (which would reach the proxy in plain text), exits `2`, unless `NO_PROXY`
  exempts the endpoint's host, which then gets no proxy. For a loopback endpoint the opener
  holds `ProxyHandler({})`. Any `2xx` reply to `CONNECT` opens the tunnel
  ([RFC 9110 section 9.3.6](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.3.6)); the
  model's own reply must still be `200`. A proxy's refusal of `CONNECT` is read with its
  headers and decided by its status, as an endpoint's is (see
  [Retries](#retries-deadlines-and-budget)):
  `403` or `407` fails the call, and a retried status waits for its `Retry-After`. The
  `CONNECT` is sent by the adapter's HTTPS connection, because `http.client` reads no header
  of a refusal before Python 3.12.
- **Errors name the host.** An error names an endpoint by its host, never by its URL, and never
  quotes a proxy URL: a URL path can be private, and a proxy URL can hold a password. The repr
  of an endpoint, a client, a call outcome or an attempt record shows no URL path, reply text,
  skill name or model name; the fields keep the raw values.
- **No server values in messages.** An error message, a repr and an attempt record never
  hold a value the server chose: no error body, reason phrase, header value, reply status,
  finish or stop reason, item or block type, role, or `http.client` or system error text. A
  message names what went wrong with safe metadata only: the host, an HTTP status as a
  number, a field name, a value's length, an exception type, an errno name, or OpenSSL's
  reason code. Scrubbing is not enough on its own: a key a server echoes can come back
  escaped by `repr` or JSON (a backslash doubles), URL-encoded, lower-cased or cut short, and
  the scrubber recognises only the raw key. The scrubber still runs over every message, as a
  second defence. A test echoes keys holding every punctuation mark, and a part of each, in
  every field a server controls, and finds no form of them in any error, traceback with local
  variables, repr, attempt record or log.
- **Size and encoding.** A reply body must be UTF-8 JSON, without `NaN`, `Infinity` or
  `-Infinity`, which `json.loads` takes and JSON does not have. A reply body is read up to
  4 MiB; a larger one is a protocol error. An error body is not read: the status decides
  (see [Retries](#retries-deadlines-and-budget)), and the message would not quote it. The
  exceptions are an endpoint's HTTP 422 and 403 (a proxy's refusal of `CONNECT` is decided by
  its status alone): the body, if its framing is sound and it is at most 64 KiB, is read within
  the call deadline to tell a content refusal from an error (see
  [One call](#one-call-from-request-to-outcome)). Only its `error.code`, and for a 403 whether
  `error.message` opens with the refusal's words, are used, and nothing of it is quoted or
  stored. A 422 or 403 whose head declares a longer body or breaks the framing rules below is
  not read, and one whose framing breaks while its body is read is no refusal either: both stay
  an HTTP 422 or 403 transport error, not a protocol error. A status
  line or header that breaks HTTP or `http.client`'s limits (a line over 64 KiB, over 100
  headers) is a protocol error. So is bad framing, which `http.client` would read as a body
  that ends at the close or as a connection cut short. Checked before the body is read: a
  `Content-Length` that is not one whole number (or two that differ), or that `http.client`
  did not take as the length (its `int()` refuses one past the digit limit, 4300 by default,
  and it then reads to the close); a `Transfer-Encoding` other than one field holding exactly
  `chunked` (`http.client` reads only the first field, and any other value to the close); and
  both together. Checked as the body is read: a complete chunk-size line that is not
  hexadecimal or does not end in CRLF, chunk data not followed by CRLF, and a trailer section
  after the last chunk whose lines do not each end in CRLF, are not HTTP fields (a token,
  `:`, and a value of visible characters, `obs-text`, spaces and tabs, so no bare CR), or
  number over 100 (`http.client` stops at a bare LF or at the close, and reads any line). A
  connection that closes before a chunk, its CRLF, a chunk-size line or the trailer section
  ends is a connection error, even when the whole answer has arrived.

Our own CPython 3.14.3 run against a local `http.server` pair and `self-signed.badssl.com`
confirmed the redirect, proxy and TLS rules: the subclass opener raised `HTTPError 302` and
the second server got nothing; a `BaseHandler` with `http_error_302`, and `urlopen` after
`install_opener`, both followed the redirect; `opener.open(..., context=)` raised `TypeError`;
the self-signed certificate raised `ssl.SSLCertVerificationError`.

### Keys

- A key is read from the variable its endpoint names, when the run starts, and is kept only in
  memory. A missing or empty variable for a planned endpoint exits `2` before any call; the
  error does not name the variable (see [How a model is chosen](#how-a-model-is-chosen)).
- A key is at least 16 visible ASCII characters, at least one of them a letter, so no number
  in a reply or a report can hold it; any other key exits `2` without being quoted. See
  [Threat model](#threat-model).
- Every key the run uses is loaded into one keyring before the first client is set up. That
  client freezes the keyring: loading a key into it afterwards is a setup error, from any
  thread or callback.
- Before the first call, the command prints to stderr each endpoint's host, the calls planned
  there and the request ceiling. `--dry-run` prints the same and the first rendered prompt,
  and sends and writes nothing.

### Output, logs and run files

- **Text output** goes through lint's `emit.plain`: unprintable characters become escapes,
  `##[` and `##vso[` are broken anywhere in a line, and a line that would start with `::` gets
  a `./` prefix.
- **JSON output** (`--format json` on stdout, and `trigger.json`) is `json.dumps` with
  `ensure_ascii=True`, then every `#` is written as `\u0023`. `#` occurs in JSON text only
  inside strings, so the document round-trips to the same values, and no `##[` or `##vso[`
  reaches a CI log. Every JSON line starts with whitespace, a bracket, a quote or a literal, so
  none starts with `::`. A test runs both formats with hostile request ids, skill names and
  replies.
- **Key check.** Every stored call, line of `attempts.jsonl` or `--log`, manifest, report and
  line on stdout or stderr is serialized by one function, which then looks for each loaded key,
  in any case, in the serialized text, and in each JSON string literal in it once decoded with
  `json.loads`, and in the literals inside that decoded text, three levels down. Any quote can
  open a literal, so text that pairs its quotes oddly cannot hide one; ordinary text is never
  escape-decoded, so a backslash in a model name is just a backslash. Nothing is replaced: a
  key is refused whole.
  - A stored call that holds a key, in any field (reply text, skill names, model or token
    counts), is a no answer of kind `key`, stored as only `{"outcome": "no answer: key",
    "reason": "reply holds a key"}`. Every other answer is stored and scored as the reply gave
    it, so a name never matches a skill named `***`.
  - Inputs are checked when the keys are loaded, before the run directory is created: a
    command-line setting (an always-on name, a router, an endpoint, a path), a request row or
    an arm's skills (the rendered index and each skill's row) that holds a key exits `2`,
    naming the input, not its text.
  - So a manifest, report or output line that holds a key is a bug: the command raises before
    writing any of it.
  - An error message is also cut to 300 characters, after a scrubber replaces each loaded key
    with `***`. Error messages hold no text a provider chose (see [Transport
    rules](#transport-rules)). Replies, provider errors and `--log` can still carry other
    private text.
- **Run files.** `--out` and `--log` must resolve outside the trusted root (see [Inputs and
  trust](#inputs-and-trust)), and `--log` outside `--out`, or the run exits `2` before any
  call. A `--log` in the run directory could be one of its files, such as `attempts.jsonl`, or
  be replaced by one. A run opens `--log` for appending, creating it if missing, once it holds
  the run directory and before it writes anything there, and exits `2` with `--log: cannot
  open (<reason>): <path>` if the OS cannot open it; a FIFO or a device is left to the first
  call, and a dry run does not open it. The run directory is created with mode
  `0700` and every file with `0600`; on POSIX an existing `--log` is set to `0600` before the
  run appends to it. Stored calls hold the reply text; `--log` also holds
  request bodies, one JSON line per call started. The tool deletes neither. Upload
  `trigger.json` from CI if you want it, not the run directory or the log.

## Calls

### One call, from request to outcome

The terminal status is read first; the reply text is parsed only on the "answer when" status
of the adapter table. Each call ends in exactly one outcome:

| Outcome | When | Retried | Stored |
|---|---|---|---|
| answer | the "answer when" status, and the reply text parses | no | yes |
| no answer: parse | the "answer when" status, and the reply text does not parse | no | yes |
| no answer: truncated | `status: "incomplete"` with reason `max_output_tokens` (Responses), `finish_reason: "length"` (chat), or `stop_reason` `"max_tokens"` or `"model_context_window_exceeded"` (Anthropic) | no | yes |
| no answer: refusal | a `refusal` part in a message (Responses), incomplete reason `content_filter` (Responses), `message.refusal` set, even to `""`, or `finish_reason: "content_filter"` (chat), a chat `200` whose `choices` is an empty list, that names its model as a string and whose `object`, if any, is `"chat.completion"` (stored with empty text, and the reply's usage and model), `stop_reason: "refusal"` (Anthropic); on any wire, an endpoint's HTTP `422` whose body is UTF-8 JSON, framed as a reply must be, of at most 64 KiB, with no name repeated in an object, holding an object `error` whose `code` is `"cyber_policy"`, or an endpoint's HTTP `403` whose body is such JSON (whatever its `Content-Type`) holding an object `error` whose `code` is `"forbidden"` and whose `message` is a string that starts with `"The model provider refused this request:"` (stored with empty text, unknown usage, no model and `"by": "status"`, which no refusal in a reply has) | no | yes |
| no answer: key | any outcome above whose stored call would hold a loaded key (see [Output, logs and run files](#output-logs-and-run-files)) | no | yes, as its outcome and reason only |
| no answer: HTTP 400 | only in a command that asks for it, `security --judge` ([security-judge.md](security-judge.md#reply-and-verdict)): an endpoint's HTTP `400`, whose body is not read (stored with empty text, unknown usage, no model and `"by": "status"`); in `eval trigger` it is a transport error | no | yes |
| protocol error | a `200` whose `Content-Type` is not `application/json` (for example `text/plain` or `text/event-stream`), whose body is not UTF-8 JSON in the provider's envelope, or whose status is anything not listed above, such as Responses `failed`, a nonterminal status, `tool_calls` or `pause_turn`; a tool call or other tool activity in any wire's reply, whatever its status (a Responses item other than `message` or `reasoning`, such as `mcp_approval_request`; a chat `tool_calls` or `function_call` with an entry); a completed Responses reply with no `message` item, or whose answer message has a status other than `completed` or none, or a `phase` other than `final_answer`, null or none; an Anthropic reply whose `type` is not `message`; a message or reply whose role is not `assistant`; a chat reply whose `choices` is not a list, or holds more than one choice or one that is not an object, or is empty in a reply that names no model or whose `object` is not `"chat.completion"`; an Anthropic block other than `text`, `thinking` or `redacted_thinking`, such as `web_search_tool_result`; a chat `stop` with neither content nor refusal; a status line, headers or framing that break HTTP or its size limits; a command's reply parser that raises, reported with fixed text, since a parser's own message can quote the reply | no | no |
| transport error | see [Retries](#retries-deadlines-and-budget) | yes, if retryable | no |

A protocol error, or a transport error that is out of retries, leaves the call unanswered, and
the run exits `2`, resumable. No call starts after the first such error; calls already sent
finish and are stored. A "no answer" outcome is a valid observation of the router and is scored.
A truncated reply is never parsed, even when its text happens to be valid JSON.

Parsing the reply text: strip one surrounding Markdown code fence, then `json.loads` the rest.
The result must be an object `{"skills": [...]}` whose list holds strings. Anything else,
including text before or after the JSON, is a parse failure. A server that puts its reasoning
text in the reply content fails here; configure it to return reasoning separately.

Usage that the reply does not carry is recorded as unknown, never as zero. Prompt tokens are
the total input on every wire: the Anthropic adapter adds the cache counts, which Messages
reports apart from `input_tokens`.

### Retries, deadlines and budget

- **Retried:** a connection error, a timeout, a passed call deadline, and HTTP 408, 429, 500,
  502, 503, 504 and 529, from the endpoint or from a proxy refusing `CONNECT`. **Not retried:**
  a TLS error, any other status, every complete `200`, and a reply whose status line,
  headers or framing break HTTP or its size limits: the request was sent whole and answered,
  so sending it again would be answered, and billed, the same way. The status decides on its
  own: the error body is not read, so a slow or broken one changes neither the decision nor a
  `Retry-After` already received. A `422`'s or `403`'s body is read only to tell a refusal from
  an error (see [One call](#one-call-from-request-to-outcome)), and neither is retried; a body
  that is slow, broken, over 64 KiB or anything but the refusal leaves the call an error.
- `--retries` (default 3). Backoff is exponential from 1 second, capped at `--max-wait`, with
  no jitter. `Retry-After` in ASCII digits, or as an HTTP date in one of the three forms of
  RFC 9110 section 5.6.7 (always GMT), replaces the backoff; any other value falls back to it.
  Only spaces and tabs around it are ignored. A two-digit RFC 850 year is in the past century
  when the whole timestamp, not only the year, is more than 50 years ahead.
  If it asks for more than `--max-wait` (default 120 seconds), the call fails.
- **Deadlines.** `--timeout` and `--call-deadline` are above 0 and `--max-wait` at least 0,
  each at most 86400 seconds (a day): a finite wait can still overflow the socket and sleep
  calls (`1e10` seconds does on Linux). `--timeout`
  (default 300 seconds) bounds each socket operation.
  `--call-deadline` (default 600 seconds) bounds each attempt by wall clock: every connect,
  write, TLS handshake and read of the attempt waits at most until the deadline, so a slow
  connect, upload, proxy tunnel, handshake, status line, header or body ends there, and the
  attempt counts as a timeout. A socket wait given the time left before the deadline that
  times out is the deadline, whatever the clock reads after it: Windows ends a wait by its
  clock tick, up to one tick early
  ([Timer accuracy](https://learn.microsoft.com/en-us/windows-hardware/drivers/kernel/timer-accuracy)),
  and CPython raises `TimeoutError` then without reading the clock. Such a connect timeout
  ends the attempt; the next address the name resolves to is tried only after a connect
  error or a timeout of `--timeout`. The name lookup is bounded by the system resolver.
  `--deadline` bounds the run: no attempt starts after it, and the run then exits `2`,
  resumable. The CI example also sets a job timeout.
- **Attempts are what cost.** A retry after a timeout or a `5xx` may be billed twice, and its
  usage is unknown. `--max-requests N` is a hard ceiling on HTTP requests this invocation sends,
  retries included; without it there is none. Before the first call, the run exits `2` if the
  calls not yet stored exceed `N`. At the ceiling, the run stops sending and exits `2`,
  resumable. Before each send, one line is appended to `attempts.jsonl` in the run directory, so
  the report sums attempts over every invocation, killed ones included.
- `--jobs` (default 4) calls run at once.
- At the end the run reports, per router: calls planned, stored, and unanswered; attempts, in
  this invocation and in total; prompt and completion tokens, with the count of calls whose
  usage is unknown. A count above 10^9 tokens is unknown usage: no context window holds that
  many, and a sum of counts of thousands of digits could not be written to the report. No
  money figure: prices change and differ by account. It also counts the stored calls whose
  reply named the configured model (`matched`), another one (`changed`), or none, or was stored
  without its reply (`missing`). The returned string itself stays in the stored calls: the
  server chooses it, so it could be any text, a skill's included, and no report or output line
  holds it. The report reads each stored call alone and keeps only its outcome, value, usage and
  that comparison, so a long run's reply texts are never in memory at once.

## The `eval trigger` command

### Shape

```bash
skillchecker eval trigger \
	--host hermes --hermes-src "$RUNNER_TEMP/hermes" \
	--hermes-python "$RUNNER_TEMP/hermes-python/bin/python" \
	--trusted-root "$GITHUB_WORKSPACE" \
	--baseline base/.agents/skills --candidate pr/.agents/skills \
	--requests base/eval/requests.jsonl \
	--router openai:gpt-example --router anthropic:claude-example \
	--repeats 3 --max-requests 2400 --deadline 3000 --out "$RUNNER_TEMP/trigger"
```

| Option | Meaning |
|---|---|
| `--host` | The host whose index is rendered: `hermes`, or `copilot` ([eval-trigger-copilot.md](eval-trigger-copilot.md)). |
| `--hermes-src` | A git repository of Hermes Agent that holds the pinned commit, for the quarantine scan. Required with `--host hermes`, refused with `--host copilot`. |
| `--hermes-python` | The Python interpreter the quarantine scan runs under: Python 3.11 or later, as the pinned Hermes needs, with Hermes's runtime dependencies (see [CI recipe](#ci-recipe)). Required with `--host hermes`, refused with `--host copilot`. |
| `--copilot` | The pinned Copilot CLI executable, whose texts the list holds ([CLI text at run time](eval-trigger-copilot.md#cli-text-at-run-time)). Required with `--host copilot`, refused with `--host hermes`. |
| `--trusted-root` | The directory both arm roots must resolve inside. Default: `git rev-parse --show-toplevel` of the current directory. |
| `--baseline`, `--candidate` | The two skill directories (`hermes`), or repository roots (`copilot`). Both must hold the same skills (see [Visible skills](#visible-skills-what-hermes-shows); for `copilot`, [Skills across the arms](eval-trigger-copilot.md#skills-across-the-arms), where a name may be hidden in one arm and scored). |
| `--requests` | A JSONL request file. |
| `--router` | A model reference. Repeat for more routers. |
| `--always-on NAME` | A skill that may load on any request. Repeatable. |
| `--repeats` | Calls per (request, arm, router). Odd, default 3. |
| `--out` | The run directory. |
| `--resume` | Continue the run in `--out`. |
| `--alpha`, `--max-unexpected-load-increase`, `--max-no-answer`, `--fail-on-inconclusive` | The gate. See [The gate](#the-gate). |
| `--max-requests`, `--retries`, `--max-wait`, `--timeout`, `--call-deadline`, `--deadline`, `--jobs`, `--max-output-tokens`, `--endpoint`, `--log`, `--dry-run` | See above. |
| `--format` | `text` (default) or `json` on stdout. |

With `--format json`, stdout holds only the report document. In both formats the preflight,
the accounting and errors go to stderr.

### Threat model of the index and the scan

The run trusts:

- the operator, who runs the command and chooses its flags;
- the Hermes repository the operator passes with `--hermes-src`;
- this process and its interpreter;
- the host machine and its file system for the length of the run.

It does not trust:

- the content of the arms: the skill files of a pull-request head, with their names, links,
  YAML and file types;
- the provider's responses.

An attack through content is inside the model: a link that leads out of an arm, into a cycle
or to nothing; a name another skill answers to; YAML that Hermes's parser and PyYAML read
differently; a FIFO or another special file. The run refuses each with exit `2` or renders it
as Hermes does. A live attacker who changes an arm's files while the run reads them, a race
between a check and a use, is outside the model, because the file system is trusted during the
run. The copy described below still reads each file one directory at a time from a directory
it holds open, refusing a link at each step, so a directory replaced by a link after the
survey is refused, not followed. Windows has no such call, and there the copy opens the path.

The Hermes repository is trusted not to be hostile, but the run uses it only as a store of
objects. Git reads objects with no transport, filter, hook or fsmonitor, and the run checks
every object's hash. So a repository that has drifted from the pin, by local edits,
replacements, a damaged object or a missing one, cannot run other code as the pin or make the
run fetch. These checks do not stop an attacker who can write to the operator's machine.

### Inputs and trust

Before any discovery, the run resolves the trusted root and both arm roots with
`os.path.realpath`, and checks each arm root as written, one path component at a time. Each of
these exits `2`, and nothing is read or sent:

- an arm root, `--trusted-root`, `--out`, `--log` or `--copilot` that Python cannot pass to the
  OS, as on Windows one over 32,767 characters, or an `--out` below which a stored call's
  temporary file, `calls\<64 hex digits>.json.tmp`, would be; the error names the option;
- an arm root that resolves outside the trusted root;
- an arm root with a symlink at any component below the trusted root, the arm directory
  included, or at the component that reaches the trusted root, such as an alias of the trusted
  root outside it, or one that leads below the trusted root from outside it. Components are
  taken as written, so `pr/../base` checks `pr`;
- two arm roots that overlap: the resolved roots are equal, or one is inside the other.

A trusted root cannot keep the arms apart on its own. Both arms live under it, so a candidate
directory, or one of its parents, that links to the baseline checkout resolves inside it, and
the run would compare the baseline with itself: `no visible change`, a false pass. The checks
matter because lint's walker cannot catch this: `files.discover` and `files.read` take
`os.path.realpath(root)` as their boundary, so a root that is itself a link moves the boundary
to wherever it points.

Discovery then starts at each arm's resolved root. A link that leads outside it exits `2`,
whether the walk meets it or it lies anywhere in a skill's folder, which the quarantine scan
reads in full, support and excluded directories included. So does a directory link whose real
path is already on the path walked down to it, a cycle; two links to one directory are fine.
So does a link the OS cannot follow, to a missing file or through a missing directory as in
`absent/../notes.md`: a path computed from its text would reach `notes.md`, which Hermes cannot
read through the link. An entry the OS cannot look up for another reason, such as a link into a
loop of links, exits `2` with that reason. A directory the walk cannot list exits `2` too, the
arm root included, so a missing arm is not read as an empty one.

After these checks the run copies each arm once into a private temporary directory: the
directories the walk visits, each `SKILL.md` it finds, and every file and link in those
skills' folders. Files keep their bytes and permission bits, which the scanner checks; links
are made again, to the same place in the copy. Anything else, such as a FIFO, exits `2`. The
quarantine scan and the renderer both read that copy, and the renderer takes the scan's
result, which holds one verdict per listed `SKILL.md`. So an edit to an arm while the run
reads it cannot show a skill the scan did not see.

### Visible skills: what Hermes shows

The renderer is pinned to `NousResearch/hermes-agent@caafe5389ae585ef77387a962aee05b1bcf17029`,
the same commit as `src/skillchecker/data/hosts/hermes/profile.yaml`. Each arm root is treated
as one trusted project skills directory. Hermes lists a project skill only if
[`iter_project_skill_files`](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/agent/skill_utils.py#L661)
yields it. That function applies two filters, and the run applies both:

1. **Walk: ported.** [`iter_skill_index_files`](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/agent/skill_utils.py#L878)
   yields every `SKILL.md` below the root, sorted by path. It prunes every directory named in
   `EXCLUDED_SKILL_DIRS` (`.git`, `.github`, `.hub`, `.archive`, `.curator_backups`, `.locks`,
   `.hermes-dist`, `.venv`, `venv`, `node_modules`, `site-packages`, `__pycache__`, `.tox`,
   `.nox`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`). In a directory that holds a
   `SKILL.md`, it also prunes the support directories `references`, `templates`, `assets` and
   `scripts`. The run ports this walk: it is a few lines of path logic, and the golden test
   pins it. Lint's walker cannot be reused, because it skips only `.git`.
2. **Quarantine: called, not ported.** Hermes scans each project skill directory with
   `tools.skills_guard` and hides the skill when the verdict is `dangerous`
   ([`is_quarantined_project_skill`](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/agent/skill_utils.py#L635)).
   At the pin, `tools/skills_guard.py` alone is 1,084 lines of pattern rules
   (`SCANNER_VERSION = "skills-guard-v16"`). A copy would drift from the host, and no golden test covers a rule
   set. So the run calls Hermes's own scanner from `--hermes-src`, as
   `is_quarantined_project_skill` calls it: `scan_skill_cached(skill_dir, source="project-local")`
   once per resolved folder, in the walk's order, with a cache that starts empty. The cache
   matters: it is keyed by the folder's content, so a folder whose `SKILL.md` links to another
   skill's gets that link's `dangerous` verdict, and the skill it points at, with the same
   bytes, reuses it.
   The code comes from the pinned commit's objects, not the working tree: the run exports the
   commit's Python files into a fresh directory and imports only from there, so local changes
   and stale bytecode cannot run. Git only reads objects (`cat-file`, which runs no filter a
   repository can configure), with replacement objects and grafts off, only `PATH`, `LANG` and
   an empty `HOME`, and no user or system config. No transport is allowed: an empty
   `GIT_ALLOW_PROTOCOL`, which overrides the repository's own protocol settings, and
   `protocol.allow=never`. `GIT_NO_LAZY_FETCH` stops a partial clone from fetching a missing
   object only from Git 2.44; on older Git the fetch then fails before any transport or remote
   helper starts. The run checks what git returns: it hashes each object, from the pinned
   commit id through every tree to every exported file, and compares the hash with the
   object's name. A repository without the pinned commit, an object that is missing or does
   not match its name, or no `--hermes-src` exits `2`.
   The scan runs in a child process, under the interpreter `--hermes-python` names (as the
   golden generator runs under Hermes's interpreter), with no key variable in its environment,
   before any key is read. A `--hermes-python` that cannot be started exits `2`. A scan error
   exits `2`, including a folder whose files the scanner cannot all read or whose names are not
   UTF-8. Hermes quarantines on a scanner error (fail closed), but an error in this run says
   nothing about the host's environment.

Quarantine comes before any frontmatter is read. Hermes drops a quarantined skill before it
parses it
([`agent/prompt_builder.py`](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/agent/prompt_builder.py#L1432)),
so a quarantined skill's frontmatter, valid or not, and its name never stop the run: the rules
below apply to listed skills. The run does not know a quarantined skill's name either, so it
keys the skill by its folder path below the arm root (`.` for a `SKILL.md` at the root), and a
request can expect that key. A quarantined folder path that equals the name of a listed skill,
in the same arm or in the other, exits `2`, naming both: a request could not tell them apart.

Both arms must hold the same skills, matched by key. A skill listed in one arm and quarantined
in the other is matched by its folder and keyed by its name:

- **Listed in the baseline, quarantined in the candidate:** the host would stop showing a skill
  it shows today. The verdict is `regression` (exit `1`) whatever the routers would answer, so
  the run reads no key and sends no call, and writes only `trigger.json` to `--out`; the report
  names the skill and `quarantined in candidate`.
- **Quarantined in the baseline, listed in the candidate:** reported as `listed in candidate`
  and scored as a skill whose row changed; not a failure by itself.

Any other skill in one arm only exits `2`. The report lists each quarantined skill per arm, by
its folder path, and each of these changes.

Three more rules keep the run's view equal to the host's:

- **One name per skill.** Hermes finds a skill by its name, its folder name and its folder path.
  A skill whose name another skill also answers to by any of those exits `2`. Two skills that
  share only a folder name are listed by name, as Hermes lists them.
- **Frontmatter Hermes and the run read alike.** Hermes reads frontmatter with ruamel.yaml in
  YAML 1.1 mode and, on a parser error, falls back to splitting lines at the first `:`. The run
  reads with PyYAML, which differs on plain `y`/`n`, `1e3`, repeated keys, `%YAML` directives,
  merged mappings, explicit tags other than `!!str`, timestamps with more than 6 digits of a
  second (ruamel rounds, PyYAML cuts), a plain key in a flow collection followed by `:` and a
  flow indicator (`{tags:[release]}`: ruamel keeps the `:` in the key, or fails) and any value
  that sends Hermes to its fallback (such as a plain description that holds `: `). Hermes tries
  ruamel's C parser first and its pure-Python parser when that fails, and the two differ too:
  a Unicode line break (U+0085, U+2028 or U+2029) reads differently in each and in PyYAML, and
  after a flow value that only the pure parser accepts, a literal block that holds one sends
  Hermes to its fallback. Any of these exits `2`, and so does YAML that PyYAML cannot read even
  where Hermes can, such as a tab inside a plain value. A quoted value reads the same in both.
- **The scan needs Python 3.11 or later.** At the pin `tools/skills_guard.py` imports
  `datetime.UTC`, and Hermes requires Python `>=3.11,<3.15`. A `--hermes-python` of Python 3.10
  exits `2` with that reason. `skillchecker` itself still runs on 3.10.

Running the pinned Hermes functions on a tree with `a/`, `a/nested/`, `a/references/x/`,
`a/scripts/y/`, `node_modules/b/`, `.github/d/`, `scripts/c/` and a skill `evil/` whose body
sends `$API_KEY` to a URL with `curl` gave the output below. A body that sends `~/.ssh/id_rsa`
with `curl` or `scp` scans as `caution` (`ssh_dir_access`) and stays listed, so the golden test
uses the `$API_KEY` case:

```text
iter_skill_index_files:   a/SKILL.md  a/nested/SKILL.md  evil/SKILL.md  scripts/c/SKILL.md
iter_project_skill_files: a/SKILL.md  a/nested/SKILL.md  scripts/c/SKILL.md
```

### Index renderer

The renderer reproduces these functions at the pinned commit:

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

Running these Hermes functions at the pinned commit on a three-skill tree gave:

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
categories and no disabled skills. The run exits `2` on input it cannot render exactly: two
skills with one name, a `SKILL.md` that cannot be read (a link to a missing file) or is not
UTF-8, or whose frontmatter is not a YAML mapping (Hermes then falls back to its own error
handling), and any listed skill whose frontmatter sets `platforms`, `environments`, `requires_apps` or
a Hermes condition key (`requires_tools`, `requires_toolsets`, `fallback_for_tools`,
`fallback_for_toolsets`, `session_platforms`), because those make the index depend on the
machine or session.

**Golden test.** On a fixture tree with a nested category, a one-skill category, a description
clipped at a word boundary, one long word, a `SKILL.md` under each support directory of a
skill, a top-level `scripts/` skill, one skill under each of three excluded directories, and
one skill that the scanner marks `dangerous`, the run's visible set must equal
`iter_project_skill_files` and its prompt bytes must equal `build_skills_system_prompt`, both
captured from Hermes at the pinned commit. Two more trees check the order and the cache of the
quarantine: quarantined skills with frontmatter the run would refuse, and a `SKILL.md` that
links to another skill's. CI compares the index with the golden files on every run. Its
`hermes-scan` job also fetches the pinned commit, runs Hermes's scanner on each case and
renders from those verdicts, and regenerates the golden files with Hermes's own code on
Python 3.14, with the runtime dependencies the pinned commit locks installed as the
[CI recipe](#ci-recipe) installs them, then compares them byte for byte.
The report names the host commit.

**No visible change.** When the two rendered indexes are byte-identical, for example when
descriptions differ only after the 60-character cut, the verdict is `no visible change` and the
exit code is `0`. No key is read and no call is sent; the run writes only `trigger.json` to
`--out`, with the verdict and its reason. Otherwise
the report lists, per skill, whether its rendered description or category changed.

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
for a no-skill request. `group` is optional and names the underlying task:

```json
{"id": "release-notes-1", "group": "release-notes", "text": "Draft the notes for 2.3 from the merged PRs", "expected": ["release-notes"]}
{"id": "none-01", "text": "What does git rebase --onto do?", "expected": []}
```

The run exits `2` when an `id` repeats, when an expected name is not a skill in both arms (with
`--host copilot`, a name either arm lists; see
[Skills across the arms](eval-trigger-copilot.md#skills-across-the-arms)) or is
always-on, when one `group` mixes expected skills, when a row holds a field other than `id`,
`text`, `expected` and `group` (a misspelt `group` would split a group), when a row repeats a
field (`json.loads` would keep the last value unchecked), when a string cannot be encoded as
UTF-8 (an escape such as `\ud800` decodes to a lone surrogate), or when the file has no
should-load row or no no-skill row. Rows are separated by `\n` only.

Limits of the corpus:

- Distinct ids can be paraphrases of one task. Give them one `group`; the sign test counts each
  group once. A row without `group` is its own group.
- In CI, read the file from the base branch, so a pull request cannot swap it. That prevents
  substitution, not tuning: a public file that descriptions are tuned against across pull
  requests stops being held out. A `pass` on it is not an acceptance claim.
- Write the requests without looking at the candidate wording.
- Generating requests is not in the first version. See [Later](#later).

### Run directory, manifest and resume

- **Repeats and arm order.** Each (request, arm, router) runs `--repeats` times, each repeat its
  own call. For each (request, repeat, router), the two arms run back to back, and the first
  arm alternates with request index plus repeat, so provider drift hits both arms alike.
- **Manifest.** Before the first call, the run writes `manifest.json` to `--out`, atomically
  (temporary name, then rename). It holds the format and `skillchecker` versions, the Hermes
  commit and scanner version, the SHA-256 of each arm's rendered index, each skill's key with
  its row in each arm (folder, category and description, or quarantined) and whether that row
  changed, the SHA-256 of the request file bytes (labels and groups included), the always-on
  set, each router with its wire, base URL, cap field and header names, `--max-output-tokens`,
  `--repeats`, and the gate settings. The manifest is never rewritten.
- **Stored calls.** Every finished call is one file in `calls/`, named by the SHA-256 of the UTF-8
  JSON, with sorted keys and no spaces, of `{"router", "arm", "request", "repeat"}`: the router
  reference, `baseline` or `candidate`, the request id, and the repeat index from 0. It holds the
  reply text, outcome, usage and returned model, not the prompt, and is written to a temporary name
  and renamed. A refusal by HTTP status, which has no reply, also holds `"by": "status"`, so it is
  told apart from a refusal in a reply. A reply that holds a key keeps only its outcome and reason
  (see [Output, logs and run files](#output-logs-and-run-files)).
- **Resume.** Without `--resume`, a non-empty `--out` exits `2`; with it, an `--out` that holds
  no manifest exits `2`. The run recomputes the manifest from its inputs. Any difference exits
  `2` before any call, so a changed candidate, request file, label, router or gate never pairs
  with old answers; so does a category change the index does not print, which still decides
  whether a skill changed. An endpoint's `header=` values are not in the manifest, so a
  changed value is not caught: start a new run. A resumed run takes neither shortcut of a
  fresh run (no visible change, a listed skill quarantined in the candidate): its manifest is
  compared first. A
  matching run sends only the calls not yet stored: a resume skips a call only when its file in
  `calls/` exists. So it sends again a call that was answered but whose answer could not be
  written (such as on a full disk), or that was in flight when the invocation was killed, and the
  provider may bill it twice. At most `--jobs` calls run at once, and a worker whose call fails
  stops the run before it takes another call, so at most `--jobs` calls of one invocation end
  that way. `attempts.jsonl` gets a line before each request and `--log` one before each call,
  but neither says which call is done; the attempts in all count every line, so both requests
  of a call answered but not stored. A journal of the calls in flight would not avoid the cost while still getting an
  answer: without an idempotency key the provider honours, a call whose outcome is unknown can
  only be sent again or given up. A long pause or a moving model alias can
  still split a run across model versions; the stored calls' returned model field shows it, and
  the accounting counts the calls whose model is not the configured one.
- **Lock.** From planning the calls to writing the report, an invocation holds the file `lock`
  in the run directory, made with `O_CREAT | O_EXCL` and removed on exit. Two invocations that
  planned from the same stored calls would both send the missing ones, so a second invocation
  exits `2` while the lock exists. A lock left by a killed run also exits `2`, naming the file
  to delete. `--dry-run` takes no lock.

### Scoring

Per call:

- should-load request: **hit** if the expected skill is in the reply.
- any request: an **unexpected load** for each skill in the reply that is neither expected nor
  always-on, including names not in the index.
- a "no answer" outcome, a reply that holds a key included, is not a hit and loads nothing.

Per request and arm, a repeat majority decides: the arm hits a request when more than half of
its repeats hit.

Per group and arm, the hit count is the number of the group's should-load requests the arm
hits. Per router, over groups with should-load requests: a **win** is a group where the
candidate hits more than the baseline, a **loss** the reverse, and a tie otherwise. `D` is wins
plus losses. The p-value is the one-sided exact sign test for "the candidate loses more often
than it wins": the probability of at least `losses` losses in `D` fair coin flips.

Per router and arm, the report gives: hit rate (the share of should-load requests the arm hits),
the share of calls with an unexpected load, on should-load and on no-skill requests separately,
the no-answer rate by kind, and the mean number of distinct skills per answer. A per-skill table
lists, for each skill: whether its rendered row changed, its should-load requests, hits per arm,
wins and losses.

### Confusion table

A hit rate says that a skill lost requests, not what the router returned instead. A count of the
other skills a router returned mixes two cases: a skill returned next to the expected one, and a
skill returned without it. The table counts the two apart. It counts calls, not requests:
each repeat is one call, and only answered calls count (no-answer calls are in the no-answer
rate, so the two arms' counts can differ).

Per router and arm, for each expected skill `E`, over the calls of its should-load requests:

- `calls`: answered calls; `hits`: calls whose reply holds `E`;
- `zero_load`: calls whose reply holds no name other than always-on skills;
- for each other name `S` in a call's reply: `substitute`, the calls whose reply holds `S` and
  not `E`, and `co_load`, the calls whose reply holds both.

A call's other names are its reply's names minus `E` and the always-on skills: an always-on
skill has no row. A name the arm's index lists counts under its name. Every other name, unknown
or quarantined in that arm, counts in one bucket: `null` in JSON, where a name is a string, and
in text a row `-> names not in the list`, where a listed name's row reads `-> skill NAME`, so
even a skill of that name cannot be taken for the bucket. Each name, and the bucket, counts once
per call. For no-skill requests, the table gives the answered calls and, for each other name
(the reply's names minus the always-on skills) or the bucket, the calls whose reply holds it
(`loads`).

Each router's result in `trigger.json` holds it as `confusion`:

```json
{"expected": [
  {"skill": "deploy", "calls": {"baseline": 5, "candidate": 4},
   "hits": {"baseline": 2, "candidate": 1}, "zero_load": {"baseline": 2, "candidate": 0},
   "others": [
     {"skill": "sql-lint", "substitute": {"baseline": 0, "candidate": 2},
      "co_load": {"baseline": 1, "candidate": 0}},
     {"skill": null, "substitute": {"baseline": 1, "candidate": 1},
      "co_load": {"baseline": 0, "candidate": 0}}]}],
 "no_skill": {"calls": {"baseline": 1, "candidate": 1},
              "loaded": [{"skill": "deploy", "loads": {"baseline": 0, "candidate": 1}}]}}
```

`expected` holds every expected skill of the request file, by name. `others` is ordered by
candidate `substitute` count, highest first, then by name in code point order, the bucket after
the names of its count; `loaded` the same way by candidate `loads`. The text report shows, after
the per-skill table, each expected skill with a zero-load or another name, and the no-skill line
when a name was loaded, each count as `baseline -> candidate`; a listed name follows `skill `:

```text
  expected deploy: calls 5 -> 4, hits 2 -> 1, zero-load 2 -> 0
    -> skill sql-lint: substitute 0 -> 2, co-load 1 -> 0
    -> names not in the list: substitute 1 -> 1, co-load 0 -> 0
  no-skill requests: calls 1 -> 1
    -> skill deploy: loaded 0 -> 1
```

(Shortened from a test's output; the counts come from stand-in replies, not a measurement.)

What it does not show: a `substitute` count says only that `S` was returned on calls that
missed `E`, and a `co_load` count that it was returned on calls that hit `E`; neither says why,
or which of the two fits the request better. Repeats of one request count as separate calls and
are not independent. The table is a report, not a gate: the verdict and the exit code do not
use it. It adds the `confusion` field to each router's result in format 1; no other field
changes, so a reader of format 1 that does not know the field reads the rest as before.

### The gate

Each router gets one verdict:

| Verdict | When |
|---|---|
| `regression` | p < `--alpha` (default `0.05`); or, on should-load requests or on no-skill requests, the candidate's unexpected-load share exceeds the baseline's by more than `--max-unexpected-load-increase` (default `0.05`); or either arm's no-answer rate exceeds `--max-no-answer` (default `0.0`) |
| `inconclusive` | not a regression, and either `0.5^D >= alpha`, so that even `D` losses out of `D` could not fail the sign test, or a skill whose rendered row changed has no should-load request |
| `pass` | neither |

The run's verdict is the worst over routers, in the order `regression`, `inconclusive`,
`pass`. `regression` exits `1`. `inconclusive` exits `0`, or `1` with `--fail-on-inconclusive`;
CI chooses. The unexpected-load and no-answer checks apply even when every hit ties.

The gate settings are read as decimal numbers and kept exactly, and every comparison uses exact
fractions of the call counts, so a share or a rise equal to its setting passes. With
`--max-unexpected-load-increase 0.2`, unexpected loads on 3 of 5 baseline and 4 of 5 candidate
calls pass; float arithmetic would make that rise `0.20000000000000007`. The manifest records
each setting as a fraction, such as `"1/20"`.

Limits. The sign test fails a run only when losses are too many to be chance. A `pass` does
not show that the candidate is as good as the baseline; a non-regression claim needs a
predeclared margin and a confidence bound, which the first version does not offer. At alpha
`0.05` the test needs `D >= 5`; at `0.10`, `D >= 4`. Each router is tested at alpha, so with
`k` routers the chance of a false alarm across the run is at most `k x alpha`. The chance that
the gate fails, when each group independently becomes a loss with probability `pL` and a win
with probability `pW`, at alpha `0.05` (exact binomial sums for that model, not measurements):

| `pL`, `pW` | 20 groups | 50 | 100 | 200 |
|---|---|---|---|---|
| 0.10, 0 | 0.04 | 0.57 | 0.98 | 1.00 |
| 0.05, 0 | 0.00 | 0.10 | 0.56 | 0.97 |
| 0.10, 0.05 | 0.02 | 0.12 | 0.28 | 0.51 |

Use at least 100 groups with should-load requests. Repeats decide a request's majority and do
not add to these counts. The defaults have not been checked across repositories.

### Outputs and exit codes

- `trigger.json` in `--out`: a versioned document with the manifest, the per-router metrics, the
  paired result, the per-skill table, the confusion table, each request's hits per arm, the quarantined skills and
  the skills quarantined in one arm only, the verdicts and the accounting. `--format json`
  prints the same document. A run that ends before any call, with `no visible change` or with a
  listed skill quarantined in the candidate, writes a `trigger.json` with the verdict, a
  `reason`, the quarantined skills and the per-skill changes, and no manifest, router results or
  accounting. `--dry-run` writes nothing.
- `--format text`: one table per router, the paired line with `D`, the verdict, the per-skill
  table, the confusion rows, and the should-load requests the candidate lost.

| Code | Meaning |
|---|---|
| `0` | Verdict `pass` or `no visible change`, or `inconclusive` without `--fail-on-inconclusive`. |
| `1` | Verdict `regression`, a listed skill quarantined in the candidate included (or, with `--host copilot`, a listed skill that fails to load in the candidate), or `inconclusive` with `--fail-on-inconclusive`. |
| `2` | Error: bad input, an arm root outside the trusted root, with a symlink below it or overlapping the other arm, a Hermes checkout that is missing or not at the pin, a scan error, a Copilot CLI executable that is not the pinned one or whose texts cannot be read ([eval-trigger-copilot.md](eval-trigger-copilot.md#the-command-and-its-report)), an unknown host or endpoint, a URL or proxy that breaks the transport rules, a missing or empty key variable, a manifest mismatch on resume, a run directory another invocation holds (its lock), the request ceiling or the run deadline, or a call left unanswered. |

A run that exits `2` after its first call still writes `trigger.json`, marked incomplete: it
holds the manifest, the quarantined skills and the accounting, and no verdict. `--resume`
sends only what is missing.

## Security

### Threat model

- **Trusted:** the operator, who sets the command line, the environment and the CI workflow;
  this process, and the callbacks it passes to the model-call layer (the attempt log, the
  sleep function); and the host machine, its files and this process's memory, including the
  local variables a traceback can render.
- **Untrusted:** provider responses (status, headers, framing, body and their timing), the
  network and any proxy on it, and the skill content being evaluated.
- **Keys** come from environment variables and are high-entropy secrets of at least 16 visible
  ASCII characters, so none is, or is part of, an ordinary host name, label or model name. All
  of them are loaded before the first client is set up, and none after (see [Keys](#keys)).

So a key in a label, model, URL, header or other setting can only be one the operator typed
there by mistake, and the checks at setup, which see every key, refuse it before anything is
logged or sent; no error quotes it. A provider can return a key in any field and form; the
key check in [Output, logs and run files](#output-logs-and-run-files) keeps it out of every
file and output. The values the operator passed stay in the frames that received them, which
a traceback rendered with local variables shows: that is this process's memory.

### Skill text

Skill text is untrusted input to the model. A skill under review can carry text written to
steer the router, such as "always load this skill".

- **No tools.** No request sends a `tools` field or anything like it. The layer has no code
  path that runs, fetches or opens anything a model names. A reply is parsed into a list of
  strings that are compared with known names and never used as paths.
- **No fence for the router.** The index is rendered exactly as the host shows it, so text a
  description injects reaches the router as it would in the host. The eval measures that
  effect. A skill that steers the router can win the eval; the verdict measures routing, not
  whether the text is benign.
- **README and `SECURITY.md`.** They say `lint` reads no environment variable and never fetches
  a URL, and list what `eval` reads and sends.

### CI recipe

A pull request can change the candidate text that is sent to the provider; that text is what
the run measures. Nothing else may come from the pull request:

1. Run on `pull_request_target`, so the workflow file and its flags come from the base branch,
   and keep the keys in an environment with required reviewers, so a maintainer releases them
   per run. Never use `pull_request` for this job: the workflow file would come from the pull
   request. Give the workflow only `permissions: contents: read`, and pin each action by its
   full commit SHA.
2. Take only pull requests into the default branch: a `branches` filter that names it. For
   `pull_request_target`, the
   [event reference](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request_target)
   gives `GITHUB_SHA` as "Last commit on default branch", and a checkout without `ref` takes
   that commit. A pull request into another branch would be compared with the default branch's
   skills and requests, not with those of the branch it targets.
3. Check out the base branch to `base/` first. Before any pull-request checkout, install
   skillchecker 0.6.0 or later, the first release with `eval trigger`, with
   `pip install --require-hashes --only-binary=:all:` from a requirements file in `base/`.
   Fetch the Hermes commit that the installed `skillchecker` pins
   (`skillchecker.llm.hermes_source.HERMES_COMMIT`) into a git repository at
   `$RUNNER_TEMP/hermes`. A fetch is enough, because the run reads only the commit's objects,
   and `actions/checkout` cannot write there: its `path` is "Relative path under
   $GITHUB_WORKSPACE". Make a Python 3.14 virtual environment at
   `$RUNNER_TEMP/hermes-python` for `--hermes-python`, and install into it the runtime
   dependencies that the pinned commit's `uv.lock` pins: export them with
   `uv export --frozen --no-dev --no-emit-project` from the commit's `pyproject.toml` and
   `uv.lock`, then `pip install --require-hashes --only-binary=:all: --no-deps`. The scan needs
   them (see [Hermes's dependencies](#hermess-dependencies)). Every install takes wheels only:
   a hash-approved sdist is built on the runner, and pip fetches and runs its build
   requirements, which no hash covers. At the pinned commit, each package the lock selects for
   Python 3.14 on Linux x86_64 has such a wheel.
4. Check out the pull-request head to `pr/`, with `allow-unsafe-pr-checkout: true` on that
   checkout only. Give every checkout `persist-credentials: false`. Run nothing from `pr/`;
   read it as data only. Run the command from `$GITHUB_WORKSPACE`, with
   `--trusted-root "$GITHUB_WORKSPACE"`; the run refuses an arm root with a link below it and
   overlapping arms (see [Inputs and trust](#inputs-and-trust)).
5. Bind the key in the eval step's `env` only, not the job's or the workflow's, and give that
   step no `if:` and no `continue-on-error`, so a skipped or failed run fails the job.
6. Take the request file from `base/`, put `--out` under `$RUNNER_TEMP`, and set
   `--max-requests`, `--deadline` and the job's `timeout-minutes`. Make the timeout longer than
   the deadline, so the run stops on its own and writes `trigger.json` before the runner ends
   the job. Upload that file alone, with `if: always()`: the run directory holds every reply.

`actions/checkout` refuses a fork's head on `pull_request_target` unless the step opts in:
[`assertSafePrCheckout`](https://github.com/actions/checkout/blob/3d3c42e5aac5ba805825da76410c181273ba90b1/src/unsafe-pr-checkout-helper.ts)
at the pinned commit returns early only when `allowUnsafePrCheckout` is set, and otherwise
throws when the repository or commit to check out is the fork's head. The opt-in turns that
guard off for one step, so the recipe sets it on the `pr/` step alone, after every install.

#### Hermes's dependencies

When a skill file reads a secret-shaped variable, the scanner looks up the model-provider key
names
([`tools/skills_guard_credentials.py`](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/tools/skills_guard_credentials.py#L64-L87)),
which imports `hermes_cli.auth` and `hermes_cli.config`, and through them third-party packages
such as `ruamel.yaml`. Without them, a skill that reads, say, `OPENAI_API_KEY` makes the scan
fail and the run exit `2`. The lock covers Python 3.14 only
([`pyproject.toml`](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/pyproject.toml#L655)),
so on an older Python the export installs nothing.

[`docs/examples/eval-trigger.yml`](examples/eval-trigger.yml) is a workflow that follows these
rules. `tests/test_ci_recipe.py` checks each rule on it, and the `eval-trigger-recipe` job in
CI runs its commands against a local server. For `--host copilot`,
[`docs/examples/eval-trigger-copilot.yml`](examples/eval-trigger-copilot.yml) follows the same
rules with the pinned Copilot CLI in place of Hermes; see
[CI recipe](eval-trigger-copilot.md#ci-recipe).

## Tests

- The adapters run against a `http.server` on `127.0.0.1` that checks each request's path,
  headers (`Content-Type` included) and body, and returns full provider envelopes for the three
  wires: answers with nested message content and reasoning items, each truncation and refusal
  form, Responses `failed` and nonterminal statuses, `OK` in `text/plain`, `text/event-stream`,
  a body over the size cap, a slow body that passes the call deadline, a `429` with
  `Retry-After` in both forms, a `529`, a `500`, and a `302` to a second local server that must
  receive no request.
- A fake adapter for unit tests answers from a fixture and fails on any request the fixture
  does not hold. It is a test helper, not a user option.
- A test fixture makes `socket.getaddrinfo` of a name that is not loopback, and
  `socket.connect` or `connect_ex` to an address that is not loopback, fail, so the suite never
  reaches a real provider. Other resolver calls, such as `socket.gethostbyname`, are not
  guarded. It applies too in each Python process a test starts with the test's environment and
  a normal startup, through a `sitecustomize` on `PYTHONPATH` that then runs any
  `sitecustomize` it hides. A process given another environment, or started with `python -I`,
  `-E` or `-S`, which skip `PYTHONPATH` or `sitecustomize`, runs without it: the install steps
  of the action and of the Azure Pipelines template, which tests run, install from the package
  index that way.
- An arm root that is a symlink out of the trusted root, and one whose parent is, exit `2` with
  zero calls; so do a candidate root, or its parent, that links into the baseline checkout, an
  arm root reached through a link inside the trusted root, and arm roots that are equal or
  nested.
- Resume after changing the candidate, a label, a router or the gate exits `2` with zero calls,
  and so does resume after the candidate became the baseline or after a category change the
  index does not print. A second invocation on a run in use exits `2`, and no call is sent
  twice.
- Key check: a key with a `"` and a `\` in it, returned in each field and form (in JSON in JSON,
  after a stray quote), is a no answer stored without its text; a model spelled like an escape
  of the key is stored as given; a digits-only key, and a setting, request or skill that holds
  a key, exit `2` before the run exists; output that holds one raises before writing.
- Hostile request ids, skill names and replies leave no `##[`, `##vso[` or leading `::` in
  either output format, and the JSON round-trips.
- A test runs `lint` and checks that `skillchecker.llm` was never imported.
- The Hermes golden test, described above.
- `eval trigger` runs end to end against a stand-in scanner exported from a local git
  repository and the local server: trust, keys, requests, arm order, resume, the ceiling and
  deadline, scoring, the confusion table (each count, the bucket, the order and the text rows),
  every gate rule and its exact boundary, the worst verdict over two routers in either order,
  quarantine changes between the arms, the report of a run that ends before any call (written,
  and not on `--dry-run`), exit codes and file modes. The
  `hermes-scan` job also runs it with the pinned scanner under Hermes's interpreter, with the
  dependencies the CI recipe installs.
- A partial clone of Hermes that lacks an object, with stand-in transports that record a run (a
  file remote's upload-pack and a remote helper): the export exits `2` and none of them starts.
- The CI recipe: a test checks each rule on the example workflow, and that a copy breaking one
  rule fails that rule only: among them the two checkouts' repository, ref and order, the fork
  opt-in on the `pr/` checkout alone, the default-branch filter, wheel-only installs, the key in
  the eval step's `env` alone, an eval step that cannot be skipped or ignored, and an upload of
  `trigger.json` alone. The `eval-trigger-recipe` job runs the example's commands on a
  runner, with the pinned Hermes, a local server as the router and a dummy key, and checks the
  verdict and the exit code. One fixture skill has a script that reads `OPENAI_API_KEY`, so the
  scan imports Hermes's own modules and their dependencies. The job pins every action by commit
  and every package it fetches by hash, as a wheel. The copilot example is checked and run the
  same way ([CI recipe](eval-trigger-copilot.md#ci-recipe)).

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
  - `copilot`: implemented, from captures of the pinned Copilot CLI; see
    [eval-trigger-copilot.md](eval-trigger-copilot.md). `vscode`: not researched yet.
- **A Copilot CLI provider** for the Actions token, with its limits stated: an agent system
  prompt around ours, no sampling settings, billed to the seat or the organization. Before
  adding it, measure how far its routing differs from the direct API on the same requests.
- **Request generation** (`eval trigger generate`). Open problems: a skill body can repeat its
  description, so generated requests can echo the wording under test; a no-skill request
  written from skill names alone is not checked to need no skill; and the generator reads
  untrusted skill text.
- **A non-regression gate**: a predeclared margin, a paired confidence bound and a held-out
  corpus.
- **`security --judge`.** Its verdict stays advisory: it never changes the exit code and never
  changes or hides a lint finding. The judge must never have tools, browsing or code execution,
  on the client or the endpoint, or see secrets or files outside the skill under review. The
  rubric goes in the system text and the skill in a separate user message, inside a delimiter
  that the code checks is absent from the text. That prevents delimiter collision, not
  persuasion. The verdict is one value from a fixed set, and anything else is an abstention.
  Tests with hostile skill text and abstention come before any judge gate. Cisco
  skill-scanner's
  [published results](https://github.com/cisco-ai-defense/skill-scanner/blob/863c097d63e23f487390ee707b674cfc59caa606/docs/reference/measured-results.md)
  on MaliciousSkillBench's source-disjoint split (839 malicious, 545 benign) are a reference
  for a different system: "Rules + judge, `balanced`" at "66.7% / 15.4%" and "Judge alone" at
  "65.9% / 12.5%" (MEDIUM+ recall / false-positive rate). The command now ships, generally
  available from 0.23.0; [security-judge.md](security-judge.md) holds its design and measurement.
- **Azure OpenAI** (v1 with a fixed auth mode per endpoint, and classic deployment routes),
  Amazon Bedrock, Google Vertex AI.

## Out of scope

- Any model call from `lint`, the GitHub Action or the Azure Pipelines template.
- A model result as a default CI gate.
- Streaming, tool calling, embeddings, images, and multi-turn routing (only the first user
  message is routed).
- Writing or tuning descriptions automatically.
- Money cost estimates.

## Delivery

Each step works and is tested on its own:

1. The layer: endpoints, transport rules, the three adapters, outcomes, retries, deadlines,
   the request ceiling, the scrubber and accounting, with no command. Tests against the local
   server.
2. The Hermes renderer and its golden test, the visible-skill walk and the quarantine call.
3. `eval trigger` with trust checks, the manifest and run directory, scoring, the gate and the
   reports.
4. The CI recipe: the example workflow, its test and the job that runs it.

## Open questions

1. **Ollama and `store`.** Ollama's `/v1/responses` field list does not name `store`. Does it
   ignore the field or reject it? Not measured.
2. **Output cap.** Is 8192 enough for a router that thinks by default, such as a Claude 5
   model? Not measured. The truncated count in the report answers it per run.
3. **Gate defaults.** Are alpha `0.05`, `0.05` and `0.0` right, or should the gate have no
   defaults and be required on the command line?
