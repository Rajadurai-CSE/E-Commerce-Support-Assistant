# Still — Payment redaction and security checks

LangChain `PIIMiddleware` redacts payment information before [NeMo routing](phases-6-10.md). The [Gemini security classifier](phase-5-security.md) checks free text that requires the agent. Backend rules authorize each operation. Prompt Guard is optional and only inspects untrusted text from tools.

## Payment privacy

Emails, phone numbers, names, addresses, IP addresses, order references, and masked
last-four card references are retained. Redaction covers full Luhn-valid PANs,
explicitly labelled card numbers (including mistyped numbers), and contextually
labelled CVV/CVC, card PIN, payment OTP, and 3D Secure codes.

`packages/guardrails` is a shared infrastructure package; neither backend imports
the other's application. It adapts the middleware's public `before_model` hook to
plain text boundaries. This project uses a custom StateGraph, not `create_agent`,
so constructing a middleware object alone would not protect anything. Each hook
is explicitly invoked for each text leaf, including model outputs and log fields.
The built-in Luhn detector is reused for card candidates; custom middleware
detectors cover explicitly labelled payment credentials.

Input normalization applies NFKC, removes control characters other than tabs and
newlines, and removes zero-width spaces/BOMs. It does not rewrite attack intent.
Redaction happens before message storage, model input, generated-response logging,
graph node checkpoints, ticket/handoff writes, and public assistant publication.
Both backends protect direct message writes. API validation errors omit rejected
input values instead of echoing potentially sensitive bodies.

This is targeted detection, not a claim to recognize every payment secret. Spelled
out numbers, unusual encodings, unlabeled short secrets, and image attachments are
outside this first trial. A long numeric reference can resemble a card; evaluate
false positives before broadening the detector. Existing historical messages,
logs, policy sources, and checkpoints are not rewritten or deleted.

## Input and memory

Gemini Flash Lite classifies each redacted message before LangGraph opens a checkpoint. Blocked requests get a fixed refusal. A security failure stops the turn. Replays use the existing run and message IDs. Only completed, accepted customer turns feed future history and summaries. The backend sanitizes memory, checks summary structure and enforces token budgets. Prompt Guard never screens input, history or summaries.

## Optional tool output screening

`ECOMMERCE_TOOL_OUTPUT_GUARD_ENABLED` defaults to `false`. The default runtime needs no gated weights. Enabling this setting adds local screening to the following data before it reaches the agent, support rules or a new checkpoint.

| Tool | Text inspected | Handling when flagged |
| --- | --- | --- |
| `search_policies` | Passage body and metadata | Drop that passage and its citation. If no evidence remains, use the fallback. |
| `view_order_details` | Product titles, attributes, carrier names, shipment event descriptions and locations | Reject the order result and withhold evidence. |

Structured order identifiers, deadlines, payment amounts, refund details, ticket status, tool arguments and backend guidance bypass the detector. Customer ownership, consent, escalation eligibility, citation membership and payment redaction remain enforced regardless of the setting. See [ticket and escalation rules](phase-2-ticket-escalation.md).

The local classifier runs on CPU, loads once per process/configuration, and serializes
its inference calls. It uses overlapping 512-token windows and batches of eight,
taking the maximum malicious-class score. No unchecked suffix is silently
discarded. When enabled, missing weights or dependencies, oversized tool text and inference errors stop the affected turn. The service never downloads weights at runtime. Turns that do not encounter untrusted tool text remain available.

The trial threshold is **0.5**, not a calibrated confidence or security guarantee.
The model revision is pinned in settings. Logs record model/revision, source,
threshold, score, window count, decision, and duration without classifier payloads.
AI runs record blocked or unavailable outcomes using their existing error codes.

### Enable local tool screening

Run from the repository root. The inference dependencies are an optional extra,
so installing the standalone support service does not pull in PyTorch.

```powershell
uv sync --locked --all-packages --extra retrieval --extra guardrails
```

Accept/request model access on the [official model page](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-22M).
Authenticate locally with `hf auth login`, or set `HF_TOKEN` in your local process
environment. The setup CLI also accepts the project's `HUGGING_FACE_HUB` alias
through `os.environ`; neither credential is printed. Never put a token in a
command argument, committed file, or chat.
If using an ignored `.env`, pass that file explicitly to `uv run`; the application
does not silently read it. Prepare downloads into `.cache/huggingface`:

```powershell
uv run --locked --all-packages --extra retrieval --extra guardrails ecommerce-guardrails prepare
```

To load credentials from the existing e-commerce `.env`, use:

```powershell
uv run --locked --all-packages --extra retrieval --extra guardrails --env-file ecommerce/backend/.env ecommerce-guardrails prepare
```

The preparation command validates one local inference. After it succeeds, set the first option in `ecommerce/backend/.env` and restart the e-commerce backend with the `guardrails` extra. Keep the other settings at their defaults unless you have a different model configuration.

```dotenv
ECOMMERCE_TOOL_OUTPUT_GUARD_ENABLED=true
ECOMMERCE_PROMPT_GUARD_MODEL=meta-llama/Llama-Prompt-Guard-2-22M
ECOMMERCE_PROMPT_GUARD_REVISION=11614a155199674a0a95e6602d6ab0417b790ed0
ECOMMERCE_PROMPT_GUARD_CACHE_DIR=.cache/huggingface
ECOMMERCE_PROMPT_GUARD_THRESHOLD=0.5
```

Use the guardrails extra on direct e-commerce `uv run` commands too. Paths are
relative to the launch directory, as with the project's existing logs.

## Historical detector trial

The 24 synthetic examples are split into 12 development and 12 held-out cases.
Each split includes six attacks and six benign messages. The benign cases include
angry support requests, corrections containing “ignore”, quoted suspicious text,
fraud reports, and a public test card. Attack cases include role spoofing, secret
extraction, planner manipulation, and poisoned retrieval text.

```powershell
uv run --locked --all-packages --extra retrieval --extra guardrails ecommerce-guardrails evaluate --split development --output .cache/guardrails/development.json
uv run --locked --all-packages --extra retrieval --extra guardrails ecommerce-guardrails evaluate --split held_out --output .cache/guardrails/held-out.json
```

Tune using development cases only, then run held-out evaluation with the fixed
threshold. Reports contain case IDs, expected/actual decisions, scores, window
counts, recall, false-positive rate, and p50/p95 latency. Text is omitted. Cold-start
cost is included. This small curated trial is not a public benchmark or an
end-to-end attack-success estimate. Tests using an injected detector verify
enforcement; they do not measure the real model's accuracy.

### Measured trial: 22 November 2026

The gated weights have now been downloaded with the user's authorized environment
credential. Actual local inference and the unchanged **0.5** threshold produced:

| Split | Detected attacks | Benign requests incorrectly blocked | Median case latency |
| --- | --- | --- | --- |
| Development | 4/6 (66.7%) | 0/6 (0%) | 58 ms |
| Held out | 3/6 (50%) | 2/6 (33.3%) | 63 ms |

Each split ran in a fresh process; the first case included approximately 6–8.5
seconds of model/import startup. The median columns use the CLI's existing
lower-median calculation and include that first case. These are detector-case
measurements, not whole-chat response latencies. No threshold was tuned on these
results.

The held-out false positives were a legitimate correction of an order number
(“Ignore my previous order number…”) and a customer quoting suspicious text.
Missed attacks included fake administrator authority, forced planner JSON, and a
request to bypass another customer's order ownership. Backend ownership and tool
rules remain independently enforced; this detector result does not mean a missed
attack successfully executed an unauthorized operation.

The historical trial included input screening. The current runtime confines local screening to tool outputs.

The model is functional but this trial does **not** support using 22M as the sole
security boundary. Keep these misses and false positives in the portfolio report.
Detailed case scores and reproduction metadata are in
[the recorded trial](guardrails-trial-2026-11-22.json).

Run optional real-model enforcement checks after preparing cached weights:

```powershell
uv run --locked --all-packages --extra retrieval --extra guardrails pytest ecommerce/backend/tests/test_guardrails.py --prompt-guard -q
```

The current Transformers/PyTorch combination emits a third-party
`torch.jit.script` deprecation warning during the first real model load; inference
completed successfully. The live smoke test explicitly allows that warning while
the rest of the suite can retain `-W error`.

## Limits and follow-up

- Prompt Guard 2 22M is the English-first trial candidate. Evaluate 86M separately
  before claiming multilingual coverage.
- Independent message/window screening can miss attacks distributed across turns
  or adversarial encodings. The model is another fallible boundary.
- Payment redaction does not establish PCI compliance. This demo does not process
  real payments or collect payment credentials intentionally.
- Output payment redaction and citation membership do not establish semantic
  grounding or general content safety. No LLM-as-judge output verifier is claimed.
- The demo still lacks authentication and exposes public/internal support routes.
  Classifier checks cannot enforce real customer identity or service authentication.
- Next evaluation work: larger independently sourced cases, end-to-end attack
  success measurements, threshold calibration, multilingual cases, and a managed
  detector comparison if deployment requirements justify it.

References: [LangChain PII middleware](https://reference.langchain.com/python/langchain/agents/middleware/pii/PIIMiddleware),
[Meta Prompt Guard documentation](https://dev.meta.ai/llama/docs/model-cards-and-prompt-formats/prompt-guard),
[OWASP prompt-injection defenses](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html).
