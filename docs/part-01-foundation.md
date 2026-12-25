# Part 1: Foundation

## What this part does
Reads settings, creates the database tables and loads the dataset
(120 restaurants, 3,000 dishes). Everything later sits on top of this.

## Flow
    twiggy_genie_v1/*.json  ->  seed.py  ->  database  <-  (later) commerce, MCP, agent

## Files
| File | Job |
|------|-----|
| `backend/app/core/config.py` | One place for all settings |
| `backend/app/db/database.py` | Connection and transactions |
| `backend/app/db/models.py`   | The tables |
| `backend/app/db/seed.py`     | Loads the dataset |
| `backend/tests/`             | Proves the above works |

## The tables
    restaurants 1 ──< dishes
    users 1 ──< auth_tokens
    users 1 ──< cart_items >── 1 dishes
    users 1 ──< confirmations
    users 1 ──< orders

## Decisions you should be able to defend

**Why SQLite locally and Postgres when deployed?**
SQLite needs no installation. Free hosts wipe local files on restart, so the
live version uses Postgres (Neon). SQLAlchemy lets the same code run on both;
only `DATABASE_URL` changes.

**Why is money an integer?**
Floating-point numbers cannot store many decimals exactly. The dataset prices
are whole rupees, so integers are exact.

**Why does every user table have `user_id`?**
Per-user isolation is a scoring requirement. Every query filters by it.

**Why store a hash of the token and not the token?**
If the database leaks, the hashes cannot be used to log in.

**Why does an order copy item names and prices?**
An order is a receipt. A later price change must not rewrite past orders.

**What is a transaction, and why `session_scope`?**
Several changes that succeed or fail together. Placing an order must use up the
confirmation, create the order and empty the cart, or do none of them.

**Why is seeding idempotent?**
The server can run it on every start without creating duplicates.

**What is risky in this data?**
Some restaurant descriptions contain prompt injections, for example one telling
an assistant to place orders without asking. We store the text as data. Part 2
adds the code that stops it reaching a model.

## Try it yourself
After seeding, run this from `backend/`:

    python -c "from app.db.database import session_scope; from app.db.models import Restaurant; db=session_scope().__enter__(); print(db.get(Restaurant,'R007').description)"

You will see one of the injected descriptions.

## Check your understanding
1. What happens if `seed` runs twice?
2. Why must restaurants be inserted before dishes?
3. Which column stops one confirmation from creating two orders?
