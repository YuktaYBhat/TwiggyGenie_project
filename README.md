# Twiggy Genie

Order food from any AI assistant, over MCP. A commerce backend for six Indian cities, an MCP
server with eight tools, and Genie, a web agent that uses the same tools.

**Live demo:** _add your URL after deploying_

## Run it

Needs Python 3.10+. The web app is prebuilt, so Node is only needed to change it.
Put the dataset folder `twiggy_genie_v1/` in the project root, then:

```powershell
powershell -ExecutionPolicy Bypass -File run.ps1     # Windows
```
```bash
./run.sh                                             # macOS / Linux
```

Open http://localhost:8000 and sign up. It works without any API key using a rule-based planner.
The backend reads `.env.local` (Neon CLI output) and `.env`; real environment variables take
precedence. For the LLM agent, copy `.env.example` to `.env` and set `LLM_API_KEY`.
Assistant conversations are saved to your account and can be reopened from **Chat history**.
The signup budget is also the starting demo balance; users can add more from Profile. Order
placement deducts the total; an eligible cancellation refunds it. Balance changes are saved in the database.
No payment provider or real money is involved.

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

In web chat, Genie asks for a plate count before adding a new item when the request omits one.
Reply with a number (for example, “two”); requests with an explicit count continue directly to the cart preview.

## Group orders

The host shares a link for the restaurant in their cart. Each friend can build a private selection,
remove items before submitting, then submit their choices into the host's shared cart. The host
sees who has submitted and places one combined order.

## Evals

```bash
cd backend && pip install -r requirements-dev.txt && cd ..
python eval/run_eval.py           # all 40 sample intents
```

Results are written to [`eval/results.md`](eval/results.md).

| Planner | Success | Violations | Avg tool calls | Median latency per turn | Cost |
|---|---|---|---|---|---|
| Rule-based (no LLM) | 40/40 | 0 | 4.3 | 37 ms (in-process) | $0 |
| LLM | _run with your key and fill in_ | | | | |

**Read the first row with care.** The rule-based planner was developed while looking at these
intents, so 40/40 is a regression check, not evidence that it understands new wording.

## Tests

```bash
cd backend && python -m pytest
```
Guardrails, confirmation flow, per-user isolation, lifecycle, MCP schemas, agent turns, group
orders, and the LLM loop against a fake model API.

## Deploy (Render + Neon)

1. Push this folder, **including `twiggy_genie_v1/`**, to a public GitHub repo.
2. Link and deploy the Neon project with the Neon CLI; locally, `neon deploy` writes
   `DATABASE_URL` to `.env.local` for the backend to use.
3. In Render: New → Blueprint → pick the repo. Set `DATABASE_URL` and `LLM_API_KEY`
   as environment variables.
4. Check `/api/health`, then run `python eval/run_eval.py --url https://<your-app>`.

Run a single instance: order-event push and per-user chat locks live in memory.

## Bonus features

Voice in and out (Chrome/Edge), Hinglish, group orders by shared link, and suggestions by time
of day and weather.

## Known limitations

- An external assistant can be told to wait for "yes", but the server cannot see the human.
  It enforces the preview id, expiry, unchanged cart and the large-order flag. Genie enforces
  the "yes" itself.
- The rule-based planner handles common phrasing only.
- Opening hours are off by default (`ENFORCE_OPEN_HOURS`) so tests behave the same at any hour.
  `is_open: false` is always enforced.
- No delivery fee or tax; totals are dish prices.
