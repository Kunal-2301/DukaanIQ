# AI integration

Two features use a language model: the **AI assistant** (`app/copilot/`) and **document intake**
(`app/documents/`). Both work without one: the assistant falls back to a rule-based router that is labelled "not
AI", and documents fall back to deterministic parsing plus manual entry.

## Choosing a provider

All model access goes through **LangChain** (`app/copilot/providers/langchain_provider.py`, `init_chat_model`).
Switching between OpenAI, Claude, Gemini or another LangChain provider is configuration only:

```bash
# .env
LLM_PROVIDER=openai            # or anthropic | google_genai | none | another LangChain provider id
LLM_MODEL=<the provider's model id>
OPENAI_API_KEY=sk-...          # each platform's key under its usual name
```

* Keys of any platform can sit in `.env` side by side (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`,
  `GROQ_API_KEY`, `MISTRAL_API_KEY`, ...). The settings loader copies credential-shaped variables from `.env` into the
  process environment (a variable already set in the environment wins), where each integration reads its own.
  `LLM_API_KEY` overrides the platform's variable. Tests never see these keys.
* Installed with the `ai` extra: `langchain-openai`, `langchain-anthropic`, `langchain-google-genai`. For another
  provider, add its package (e.g. `langchain-aws` for `bedrock_converse`, `langchain-ollama` for local models).
* `LLM_BASE_URL` points at an OpenAI-compatible gateway, a proxy or an Ollama host; `LLM_OPTIONS` passes extra
  model arguments as JSON.
* **Set `LLM_COST_*` to your model's prices.** The defaults are Claude Opus 5.5 list prices; the usage ledger
  multiplies tokens by these numbers, so with another model the cost figures are wrong until you change them.
* `GET /api/v1/copilot/status` shows the active provider and model, or the configuration problem (for example a
  missing key) as a readable message. A broken provider never turns into a 500.

Provider-specific tuning lives only in `build_chat_model`: Claude gets strict tool schemas, prompt caching, `effort`
(`ANTHROPIC_EFFORT`) and the server-side refusal fallback; OpenAI and Gemini get standard (non-strict) function
calling. Business code never imports a provider SDK.

## The assistant

`POST /api/v1/copilot/chat {"message", "conversation_id"?}` (permission `ai.copilot.use`). The answer cites its sources.

* **The model never sees the database.** It can only call 13 typed tools (`app/copilot/tools.py`) that run the same
  services as the app, scoped to the user's business and store: `find_product`, `get_sales_summary`,
  `get_product_profitability`, `get_inventory_status`, `get_purchase_history`, `get_supplier_comparison`,
  `get_demand_forecast`, `get_business_expenses`, `get_promotion_performance`, `generate_purchase_recommendation`,
  `generate_business_report`, `run_price_scenario`, `propose_action`.
* **Permissions apply to tools.** The model is offered only the tools the user's role may use, and every call is
  checked again in the backend.
* **It cannot change anything.** `propose_action` only creates a recommendation (source `copilot`) that a person
  approves or rejects in the Action Centre.
* **Untrusted input**: tool results and document text are passed as data, never as instructions; user input is
  length-limited and sanitised.
* **Limits**: `AI_CHAT_RATE_LIMIT_PER_MINUTE` per user; a monthly token budget per business (`AI_MONTHLY_TOKEN_BUDGET`
  or the plan's figure); at most 6 model turns per message.
* **Audit**: every tool call (input, outcome ok/denied/invalid/error, output) is kept in the append-only
  `ai_tool_calls` table; calls that are not read-only also go to the audit log. Token usage and estimated cost per
  call are kept in `ai_usage_records` (`GET /copilot/usage`), and Prometheus counts calls, tokens and latency per
  provider.
* Conversations can be archived (`DELETE /copilot/conversations/{id}`), not erased, because the tool-call audit is
  append-only.
* With `LLM_PROVIDER=none` the rule-based assistant answers common questions in English, Hindi and Hinglish by
  keyword, calling the same tools, and says it is not AI.

## Document intake

`POST /api/v1/documents` uploads a supplier invoice, quotation or price list (PDF, image, CSV or Excel).

1. **Storage**: file type checked by magic bytes, size-limited, SHA-256 recorded; the original is kept unchanged in
   object storage (local directory or S3) under a server-generated key.
2. **Extraction**: CSV and Excel by deterministic header mapping (no AI). PDFs and images by the model's structured
   output (`with_structured_output`, JSON schema) when a provider is configured. Without one: PDF text-layer
   patterns for header fields (low confidence), and images go to manual entry. Each field has a confidence and an
   append-only history of values (parser, AI, heuristic, user).
3. **Normalisation**: supplier by GSTIN, then fuzzy name; products by previously approved mapping, then the
   supplier's catalogue, then the product catalogue, with candidates; units by synonym, checking convertibility.
4. **Validation**: line maths, subtotal/GST/total reconciliation, missing fields, implausible dates, duplicate files,
   duplicate invoice numbers, GSTIN mismatch.
5. **Review**: a person corrects fields (audited; the original extraction is kept) and approves
   (`documents.approve` plus the procurement or supplier permission). Approval records a purchase invoice through
   the normal procurement service (optionally receiving stock), or a quotation with unverified supplier prices.
   Every price keeps its source and date.

## What has been verified

* All three installed integrations (OpenAI, Claude, Gemini) are tested against recorded HTTP responses in each
  provider's wire format: tool round trips, PDF input, refusals, truncation, malformed output and error mapping
  (`tests/test_copilot.py`). The rest of the suite replaces the model with a scripted provider.
* **Live**, on 2026-12-04, with OpenAI (`gpt-6-luna`) through LangChain on a development database: the assistant
  answered sales, stock and pricing questions in English, Hinglish and Hindi through tool calls, with sources,
  without changing anything; invoice extraction returned the structured fields of a test invoice; usage and cost were
  recorded.
* Claude and Gemini have not been run against their live APIs. Other LangChain providers are untested.

## Limits

* Answers stream (`POST /copilot/chat/stream`) for OpenAI and Claude, checked against recorded stream responses;
  Gemini streams through the same LangChain call without a recorded test, and no live stream has been checked.
  `POST /copilot/chat` still returns the whole answer at once.
* No OCR without a model: scanned PDFs and photos need manual entry. Documents longer than 20 pages are cut.
* No Hindi-specific evaluation set yet.
* Cost figures are estimates from the configured prices.
