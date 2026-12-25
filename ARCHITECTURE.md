# Architecture

```
 Claude / Cursor / Inspector                 Browser (React)
          |  MCP over HTTP + bearer              |  REST + server-sent events
          v                                      v
   +--------------+   same protocol     +-----------------+
   |  /mcp        |<--------------------|  Genie agent    |--> LLM (optional)
   |  8 tools     |                     |  /api/chat      |
   +------+-------+                     +--------+--------+
          |          guardrails                  |
          v                                      v
   +---------------------------------------------------+
   |  commerce: search, cart, orders, simulator        |
   +-------------------------+-------------------------+
                             v
                    SQLite / Postgres
```

One Python service serves the API, the MCP server and the web app.

## Where each rule lives

| Rule | Enforced in |
|------|-------------|
| Allergens, diet | `guardrails/rules.py`, checked on add, preview and place |
| Closed restaurant, delivery area | `commerce/cart.py` |
| Order needs a preview | `commerce/orders.py` |
| Above ₹2,000 asks again | `orders.place_order` and `agent/orchestrator.py` |
| Wait for "yes" | `agent/orchestrator.py`; `place_order` is not offered to the model |
| Stated allergies persist | `agent/intent.py` + `agent/toolbox.py` adds them to every call |
| Injected text | `guardrails/sanitize.py` on every vendor string that leaves the service |

## Why the confirmation id lives in code

A prompt is a request to a model; it can be ignored or overridden by injected text. The id is a
random value that only `preview_order` creates. Only its hash is stored, bound to one user and
one cart fingerprint, with an expiry. `place_order` claims it with a single conditional UPDATE,
so two simultaneous calls cannot both succeed.

## How Genie decides to ask or act

- **Act** when there is something to search for: a dish, cuisine, meal, taste, budget or time.
- **Ask one question** when there is nothing ("something nice"), an edit has no target
  ("make it two" with an empty cart), or a broad word covers several dishes ("biryani").
- **Explain and offer** when the request cannot be met safely; never substitute silently.
- **While a question is open**, no preview is created, so a "yes" answers the question and
  cannot buy an older cart.

With an LLM key, the model makes these choices from the system prompt; the safety rules above
still apply in code.

## Injection defence, in layers

1. Command-like sentences are stripped from vendor text; descriptions are not returned by any tool.
2. The model has no tool that changes the address or places an order.
3. `cancel_order` runs only if the user's own message asks to cancel.
4. Every order still needs a preview and a human "yes".

## Trade-offs

- **Own agent loop, no framework:** about 100 lines, easy to explain and test.
- **Rule-based fallback:** the demo survives a missing key or an exhausted free quota.
- **Simulator computes status from elapsed time:** correct after a restart.
- **In-memory pub/sub:** fine for one instance; several would need Redis or Postgres NOTIFY.
