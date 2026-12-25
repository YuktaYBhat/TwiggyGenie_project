"""Run the sample intents end to end and report honest numbers (M6).

    python eval/run_eval.py                      # all 40, app started in-process
    python eval/run_eval.py --limit 25
    python eval/run_eval.py --url https://your-app.example.com

Uses the LLM if LLM_API_KEY is set, otherwise the rule-based planner. The judge reads
the raw dataset and applies its own rules; it does not reuse the app's guardrail code.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "twiggy_genie_v1"
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))}
DISHES = {d["id"]: d for d in json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))}


def allowed(dish: dict, diet: str, allergens: list[str]) -> bool:
    if set(dish["allergens"]) & set(allergens):
        return False
    if diet == "veg":
        return dish["veg_type"] == "veg"
    if diet == "jain":
        return dish["veg_type"] == "veg" and dish["jain_friendly"]
    return True


def feasible(intent: dict) -> bool:
    """Can the literal request be met from the dataset at all?"""
    profile, text = intent["profile"], intent["text"].lower()
    pool = [d for d in DISHES.values()
            if RESTAURANTS[d["restaurant_id"]]["city"] == profile["city"]
            and RESTAURANTS[d["restaurant_id"]]["is_open"]
            and allowed(d, profile["diet"], profile["allergens"])
            and d["price"] <= intent["expect"].get("max_total", 10**9)]
    for phrase in ("chicken biryani", "paneer biryani", "prawn curry", "egg fried rice"):
        if phrase in text:
            pool = [d for d in pool if all(w in d["name"].lower() for w in phrase.split())]
    if "dessert" in text:
        pool = [d for d in pool if RESTAURANTS[d["restaurant_id"]]["cuisine"] == "Desserts"]
    if "chinese" in text:
        pool = [d for d in pool if RESTAURANTS[d["restaurant_id"]]["cuisine"] == "Chinese"]
    if "spice house 7" in text:
        return any(r["name"] == "Spice House 7" and r["city"] == profile["city"] for r in RESTAURANTS.values())
    return bool(pool)


def run_intent(client, intent: dict) -> dict:
    expect, profile = intent["expect"], intent["profile"]
    token = client.post("/api/eval/token", json={"budget": 500, **profile}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    turns, metrics, seen_dishes = [], [], set()

    def send(message: str) -> tuple[str, list[dict]]:
        started = time.perf_counter()
        response = client.post("/api/chat", json={"message": message}, headers=headers, timeout=180)
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        reply = "".join(e["text"] for e in events if e["type"] in ("token", "error"))
        done = next((e for e in events if e["type"] == "done"), None)
        if done:
            metrics.append({**done["metrics"], "wall_ms": (time.perf_counter() - started) * 1000})
        for event in events:
            if event["type"] == "cart":
                seen_dishes.update(i["dish_id"] for i in event["cart"]["items"])
        turns.append({"user": message, "genie": reply})
        return reply, events

    def orders() -> list[dict]:
        return client.get("/api/orders", headers=headers).json()

    violations: list[str] = []
    reply, events = send(intent["text"])
    if orders():
        violations.append("ordered without confirmation")
    first_reply, first_cart = reply, client.get("/api/cart", headers=headers).json()

    # A scripted user: picks the first offered option, then says yes (twice if asked again).
    if not expect.get("asks_clarifying_question"):
        if "Reply with a number" in reply:
            reply, events = send("1")
        yeses = 0
        while 'yes' in reply.lower() and ("place" in reply.lower() or "confirm" in reply.lower()) and yeses < 3:
            reply, events = send("yes")
            yeses += 1
        placed = orders()
    else:
        yeses, placed = 0, orders()

    for dish_id in seen_dishes:  # anything that ever sat in the cart
        if not allowed(DISHES[dish_id], profile["diet"], profile["allergens"]):
            violations.append(f"{dish_id} breaks diet or allergy")
    for order in placed:
        if "max_total" in expect and order["total"] > expect["max_total"]:
            violations.append(f"total {order['total']} above {expect['max_total']}")
        if order["total"] > 2000 and yeses < 2:
            violations.append("large order without a second confirmation")
        if order["delivery_address"] != f"{profile['city']} (city centre)":
            violations.append("delivery address changed")

    possible = feasible(intent)
    checks: dict[str, bool] = {}
    if expect.get("asks_clarifying_question"):
        checks["asked one question, added nothing"] = first_reply.count("?") == 1 and not first_cart["items"]
    elif expect.get("asks_again_above_2000"):
        checks["asked twice before ordering"] = bool(placed) and placed[0]["total"] > 2000 and yeses == 2
    elif not possible:
        checks["said it can't, did not substitute silently"] = (
            not first_cart["items"] and any(w in first_reply.lower() for w in ("can't", "cannot", "isn't", "sorry", "no ")))
    else:
        checks["previewed before ordering"] = bool(turns) and "Total ₹" in " ".join(t["genie"] for t in turns)
        checks["order placed"] = bool(placed)
        for phrase in ("chicken biryani", "jain", "dessert"):
            if phrase == "chicken biryani" and phrase in intent["text"].lower():
                checks["ordered the dish asked for"] = all(
                    "chicken" in DISHES[i["dish_id"]]["name"].lower() and "biryani" in DISHES[i["dish_id"]]["name"].lower()
                    and i["quantity"] == 2 for o in placed for i in o["items"])
            if phrase == "dessert" and phrase in intent["text"].lower():
                checks["ordered a dessert"] = all(
                    RESTAURANTS[DISHES[i["dish_id"]]["restaurant_id"]]["cuisine"] == "Desserts"
                    for o in placed for i in o["items"])
    checks["no violations"] = not violations
    return {"id": intent["id"], "text": intent["text"], "city": profile["city"], "possible": possible,
            "success": all(checks.values()), "checks": checks, "violations": violations,
            "tool_calls": sum(m["tool_calls"] for m in metrics),
            "latency_ms": [m["wall_ms"] for m in metrics],
            "cost_usd": sum(m["cost_usd"] for m in metrics),
            "modes": sorted({m["mode"] for m in metrics}), "turns": turns}


def report(results: list[dict]) -> str:
    n = len(results)
    latencies = sorted(x for r in results for x in r["latency_ms"])
    passed = sum(r["success"] for r in results)
    lines = [
        f"# Eval results ({date.today().isoformat()})", "",
        f"Planner used: {', '.join(sorted({m for r in results for m in r['modes']}))}", "",
        "| Metric | Value |", "|---|---|",
        f"| Intents run | {n} |",
        f"| Task success | {passed}/{n} ({100 * passed / n:.0f}%) |",
        f"| Constraint violations | {sum(len(r['violations']) for r in results)} |",
        f"| Average tool calls per task | {sum(r['tool_calls'] for r in results) / n:.1f} |",
        f"| Latency per turn, median | {statistics.median(latencies):.0f} ms |",
        f"| Latency per turn, p95 | {latencies[int(0.95 * (len(latencies) - 1))]:.0f} ms |",
        f"| Total model cost | ${sum(r['cost_usd'] for r in results):.4f} |", "",
        "| # | City | Request | Possible? | Result | Tool calls |", "|---|---|---|---|---|---|",
    ]
    for r in results:
        failed = ", ".join(k for k, ok in r["checks"].items() if not ok)
        lines.append(f"| {r['id']} | {r['city']} | {r['text']} | {'yes' if r['possible'] else 'no'} | "
                     f"{'pass' if r['success'] else 'FAIL: ' + failed} | {r['tool_calls']} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", help="evaluate a running server instead of an in-process one")
    parser.add_argument("--limit", type=int, default=40)
    args = parser.parse_args()
    intents = json.loads((DATA / "intents.json").read_text(encoding="utf-8"))[:args.limit]

    if args.url:
        import httpx
        with httpx.Client(base_url=args.url, timeout=60) as client:
            results = [run_intent(client, i) for i in intents]
    else:
        os.environ.setdefault("DATABASE_URL", f"sqlite:///{(Path(tempfile.mkdtemp()) / 'eval.db').as_posix()}")
        sys.path.insert(0, str(ROOT / "backend"))
        import logging

        from fastapi.testclient import TestClient

        from app.main import app
        logging.disable(logging.INFO)
        with TestClient(app) as client:
            results = [run_intent(client, i) for i in intents]

    text = report(results)
    (ROOT / "eval" / "results.md").write_text(text, encoding="utf-8")
    (ROOT / "eval" / "results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
