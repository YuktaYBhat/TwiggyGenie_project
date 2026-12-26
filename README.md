# Twiggy Genie

Twiggy Genie lets you order food by chatting. It covers six Indian cities and has three parts: a
food ordering backend, an MCP server that AI assistants such as Claude or Cursor can connect to,
and Genie, a chat agent on the web that uses the same tools.

Live demo: https://twiggy-genie-3076.onrender.com

Getting Started: Visit the live application and create your own account using the Sign Up option to start ordering food through chat.

## Setup

You need Python 3.10+, Node 22 and the dataset folder `twiggy_genie_v1/` (included here).

```bash
cd web
npm ci
npm run build
cd ..
```

Then start the app:

```powershell
powershell -ExecutionPolicy Bypass -File run.ps1     # Windows
```
```bash
./run.sh                                             # macOS / Linux
```

Open http://localhost:8000.

To use Gemini, copy `.env.example` to `.env` and set `LLM_API_KEY`. Without a key, Genie still
works with a simpler rule-based planner that understands common phrases only. To use Postgres,
set `DATABASE_URL`; otherwise it uses a local SQLite file.

## Get a test token (for the MCP server)

```bash
curl -X POST http://localhost:8000/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```
```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/eval/token -ContentType "application/json" `
  -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Each call creates a fresh user. Signed-up users can also press **Create MCP token** in the app.

## Connect an MCP client

Endpoint `/mcp` (Streamable HTTP), header `Authorization: Bearer <token>`.

**MCP Inspector**
```bash
npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp --transport http \
  --header "Authorization: Bearer <token>" --method tools/list
```

**Cursor** (`.cursor/mcp.json`)
```json
{ "mcpServers": { "twiggy": { "url": "http://localhost:8000/mcp",
  "headers": { "Authorization": "Bearer <token>" } } } }
```

**Claude Desktop** (through the `mcp-remote` bridge)
```json
{ "mcpServers": { "twiggy": { "command": "npx",
  "args": ["mcp-remote", "http://localhost:8000/mcp", "--header", "Authorization:${AUTH}"],
  "env": { "AUTH": "Bearer <token>" } } } }
```

## Tools

| Tool | What it does |
|------|--------------|
| `search_restaurants` | Filter by dish, cuisine, veg, price, rating, ETA, spice |
| `get_menu` | A restaurant's dishes that are safe for you |
| `add_to_cart` | Add; `mode="set"` changes quantity, 0 removes |
| `view_cart` | Current cart |
| `preview_order` | Total, ETA, warnings and a single-use `confirmation_id` |
| `place_order` | Needs that id; above ₹2,000 also `acknowledge_large_order` |
| `track_order` | PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED |
| `cancel_order` | Only before preparation starts |

## How ordering works

1. You say what you want.
2. If several dishes match, Genie shows up to three and asks you to pick.
3. It adds one plate unless you give a number, then shows the cart, total and delivery time.
4. You reply "yes" to order. Orders above ₹2,000 need a second "yes".

In a group order, you share a link, each friend chooses their dishes, and you place one order.

## Feature status

| Feature | Status | Note |
|---|---|---|
| Sign-up, login, separate data per user | Done | |
| Search, cart, orders, order status | Done | |
| MCP server with 8 tools | Done | Checked with MCP Inspector |
| Genie chat agent | Partly done | A dish named without a plate count is handled by the rule-based planner, even with a Gemini key |
| Allergy, diet, ₹2,000 and injected-text checks | Done | Enforced in code |
| Eval script | Partly done | Rule-based results only; no Gemini results yet |
| Streaming replies and tool trace | Done | |
| Order memory ("my usual") | Done | |
| Live order tracking | Done | |
| Voice | Built | Chrome or Edge; not covered by automated tests |
| Hinglish and Hindi | Partly done | Common words and dish names only |
| Group orders | Done | |
| Time and weather suggestions | Built | The weather lookup is not covered by live testing |

## Evals

```bash
pip install -r backend/requirements-dev.txt
python eval/run_eval.py                               # all 40 sample requests
python eval/run_eval.py --url https://<your-app>      # against the live app
```

| Planner | Success | Violations | Avg tool calls | Median time per turn | Cost |
|---|---|---|---|---|---|
| Rule-based (no LLM) | 40/40 | 0 | 4.3 | 93 ms (local) | $0 |
| Gemini | not measured yet | | | | |

The rule-based planner was improved while looking at these same requests. So 40/40 shows that
nothing has broken, not that it understands any new sentence. Details are in
[`eval/results.md`](eval/results.md).

**One failure and the fix:** Genie started asking "How many plates?" before adding any dish. The
eval fell from 40/40 to 25/40, because orders stopped at the question instead of reaching the cart
preview. It now assumes one plate and lets you change the number before saying "yes".

## Tests

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest
```

The tests cover the safety rules, order confirmation, user separation, order status, MCP tools,
chat turns and group orders. The model is replaced by a fake one in tests.

## Deploy (Render and Neon)

1. In Neon, create a project and copy its connection string.
2. In Render, choose New, then Blueprint, and pick this repo.
3. Enter `DATABASE_URL` and `LLM_API_KEY`.
4. Open `/api/health` to check that it is running.

Run only one instance, because live order updates and chat locks are kept in memory.

## Known limitations

- The server cannot see whether a person really said "yes" to an outside assistant. It does check
  the confirmation id, its expiry, that the cart has not changed, and the large-order flag.
- Opening hours are ignored unless `ENFORCE_OPEN_HOURS=true`. Closed restaurants are always blocked.
- There is no delivery fee, tax or real payment.
- On a free host, the first visit after a quiet period can be slow.

## AI usage log

| Tool | Used for |
|---|---|
| Claude | Wrote the first version of the code, tests and documents; reviewed later changes and found bugs |
| GitHub Copilot | Made follow-up fixes and changes |
| Gemini API | The model behind Genie's chat when a key is set |

My part: I chose what to change (for example how plate counts and dish choices work, group order
behaviour and removing a wallet feature), tested the app by hand and asked for fixes.
