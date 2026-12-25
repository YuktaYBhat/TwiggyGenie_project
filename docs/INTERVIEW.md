# Interview notes

Read the code next to each answer, then say it in your own words.

## The path of one order
1. `api/routes.py` receives the chat message.
2. `agent/intent.py` reads allergies, diet, budget and quantity.
3. `agent/orchestrator.py`: is this a "yes" to a pending preview? If not, plan.
4. `agent/llm.py` (or `planner.py`) calls tools through `agent/toolbox.py`.
5. `mcp_server/server.py` authenticates the token and calls `commerce/`.
6. The orchestrator previews the cart and waits.

## Likely questions
**What is MCP?** A standard way for AI assistants to discover and call an app's tools, with
typed inputs and outputs. One server works with many assistants.

**Why does Genie use MCP instead of calling functions directly?** The brief asks for the same
tools, and it means there is one path to test and secure.

**What if the model ignores the allergy instruction?** `add_to_cart` refuses. The toolbox also
adds the allergen list to every call, overwriting what the model sent.
Test: `test_llm_cannot_override_the_allergy_filter`.

**How do you stop one user seeing another's order?** Every query filters by the token's user id.

**What would you improve?** Redis for multiple instances, per-IP rate limits, real delivery
routing instead of straight-line distance, more languages in the fallback planner.

## Failures found while building, and the fixes
These are real and came from probing the rule-based planner:

| Failure | Cause | Fix |
|---|---|---|
| "I want biryani", then "yes", ordered an older dosa in the cart | A preview stayed open while a question was pending | No preview while a question is open |
| "Don't order anything spicy" searched for spicy food | Negation ignored | Detect it and cap spice level |
| Searching "dosa" offered crab masala | It matched the restaurant name "Dosa Point" | Match dish names |
| "I am allergic to dairy" added food | A statement was treated as an order | Acknowledge and ask |

The walkthrough asks about an **eval** failure. After you run the evals with your LLM, pick one
that failed there, fix it, and add it to this table.
