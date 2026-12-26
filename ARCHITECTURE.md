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

One Python service runs the API, the MCP server and the web app. Genie reaches food and orders
through the same MCP tools that outside assistants use, so there is one path to test and secure.

## Data model

```
restaurants 1--* dishes
users 1--* auth_tokens
users 1--* cart_items *--1 dishes
users 1--* confirmations
users 1--* orders *--1 restaurants
users 1--* chat_conversations
users 1--* group_links 1--* group_guests 1--* group_guest_items
```

| Table | Holds | Worth knowing |
|---|---|---|
| `restaurants`, `dishes` | The dataset | Read only. Descriptions are treated as untrusted text |
| `users` | City, address, diet, allergens, budget | Password stored as a hash |
| `auth_tokens` | Web, MCP and test tokens | Only the hash is stored, with an expiry |
| `cart_items` | One cart per user | Records which friend added a line and their diet |
| `confirmations` | Permission to place one previewed cart | Expires and works once |
| `orders` | Placed orders and status history | Copies names and prices, so old orders do not change |
| `chat_conversations` | Saved chats | Also holds what Genie is waiting for |
| `group_links`, `group_guests`, `group_guest_items` | Group orders | A friend's choices stay private until submitted |

`chat_states` is an older single-chat table, kept so earlier chats can be moved over.

Money is stored as whole rupees. Every query on user data is filtered by the user's id.

## Where each rule lives

| Rule | Enforced in |
|---|---|
| Allergens and diet | `guardrails/rules.py`, checked on add, preview and place |
| Closed restaurant, delivery area | `commerce/cart.py` |
| An order needs a preview | `commerce/orders.py` |
| Above ₹2,000 asks again | `commerce/orders.py` and `agent/orchestrator.py` |
| Wait for "yes" | `agent/orchestrator.py`; the model is not given `place_order` |
| Stated allergies are remembered | `agent/intent.py` and `agent/toolbox.py` |
| Injected text | `guardrails/sanitize.py` |

## Why the confirmation id is in code

A prompt only asks a model to behave. The model can ignore it, or text hidden in restaurant data
can try to change it. So only `preview_order` can create an id. The id is random, only its hash is
stored, and it is tied to one user and one exact cart. It expires, and `place_order` marks it used
in a single database update, so two requests at once cannot both succeed.

## When Genie asks and when it acts

- It **acts** when there is something to search for, such as a dish, cuisine, taste or budget.
- It **asks** when the request is vague, several dishes match, or an edit has nothing to change.
- It **explains and offers other dishes** when the request cannot be met safely.
- While a question is open, it does not preview an order, so a "yes" cannot buy an older cart.

With a Gemini key, the model handles requests that the rule-based planner does not take first.
The safety rules apply in both cases.

## Protection against injected text

1. Sentences that look like commands are removed from restaurant text.
2. The model has no tool to change the address or place an order.
3. An order is cancelled only if the user's own message asks for it.
4. Every order needs a preview and a "yes".

## Trade-offs

| Choice | Why | Cost |
|---|---|---|
| Own agent loop, no framework | Small and easy to explain | Features a framework has must be written by hand |
| Rule-based fallback | The app still works without a key or quota | Two paths to keep correct |
| Order status worked out from elapsed time | Stays correct after a restart | Simulated, not real delivery |
| Live updates held in memory | Simple for one server | Several servers would need Redis or similar |
| Straight-line distance for delivery time | No map service needed | Less accurate than real routes |