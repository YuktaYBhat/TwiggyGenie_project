import { useEffect, useState } from "react";
import { api } from "../api";
import type { Cart, Order } from "../types";

const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const label = (s: string) => s.replace(/_/g, " ").toLowerCase();
interface GroupGuestStatus { friend: string; submitted: boolean; item_count: number }

export function Sidebar({ cart, orders, onCart, refresh, onWalletChange }: {
  cart?: Cart; orders: Order[]; onCart: (c: Cart) => void; refresh: () => void;
  onWalletChange: () => void;
}) {
  const [link, setLink] = useState("");
  const [groupCode, setGroupCode] = useState("");
  const [groupGuests, setGroupGuests] = useState<GroupGuestStatus[]>([]);
  const [token, setMcpToken] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (!groupCode) return;
    let active = true;
    const load = async () => {
      try {
        const status = await api<{ guests: GroupGuestStatus[] }>(`/group/${groupCode}/status`);
        if (active) setGroupGuests(status.guests);
      } catch (e) {
        if (active) setError((e as Error).message);
      }
    };
    void load();
    const interval = window.setInterval(() => { void load(); }, 3000);
    return () => { active = false; window.clearInterval(interval); };
  }, [groupCode]);

  const run = (work: () => Promise<void>) => async () => {
    setError("");
    try { await work(); } catch (e) { setError((e as Error).message); }
  };

  return (
    <aside>
      <section className="card">
        <h3>Cart</h3>
        {!cart?.items.length && <p className="muted">Empty. Ask Genie for something.</p>}
        {!!cart?.items.length && (
          <>
            <p className="muted">{cart.restaurant_name} · {cart.eta_minutes} min</p>
            {cart.items.map((l) => (
              <div className="row" key={l.dish_id + l.added_by}>
                <span>{l.quantity} × {l.name}{l.added_by && <em> ({l.added_by})</em>}</span><span>₹{l.line_total}</span>
              </div>
            ))}
            <div className="row total"><span>Total</span><span>₹{cart.total}</span></div>
            {cart.over_budget && <p className="notice">Above your ₹{cart.budget} budget</p>}
            <div className="actions">
              <button onClick={run(async () => onCart(await api<Cart>("/cart", "DELETE")))}>Clear</button>
              <button onClick={run(async () => {
                const group = await api<{ code: string; path: string }>("/group", "POST");
                setGroupCode(group.code);
                setLink(location.origin + group.path);
              })}>Order with friends</button>
            </div>
          </>
        )}
        {link && <p className="secret">Share (valid 2 hours): <a href={link}>{link}</a></p>}
        {groupCode && (
          <div>
            <h3>Friend submissions</h3>
            {!groupGuests.length && <p className="muted">No friends have joined yet.</p>}
            {groupGuests.map((guest) => (
              <p className="row" key={guest.friend}>
                <span>{guest.friend} · {guest.item_count} item(s)</span>
                <strong>{guest.submitted ? "Submitted" : "Choosing"}</strong>
              </p>
            ))}
          </div>
        )}
      </section>

      <section className="card">
        <h3>Orders</h3>
        {!orders.length && <p className="muted">No orders yet.</p>}
        {orders.slice(0, 3).map((o) => (
          <div key={o.order_id} className="order">
            <div className="row"><strong>{o.restaurant_name}</strong><span>₹{o.total}</span></div>
            <small>{o.order_id} · {label(o.status)}</small>
            {o.status !== "CANCELLED" && (
              <div className="steps" title={label(o.status)}>
                {STEPS.map((s, i) => <i key={s} className={i <= STEPS.indexOf(o.status) ? "done" : ""} />)}
              </div>
            )}
            <small>{o.status === "CANCELLED" ? "Refunded to demo balance" : "Charged to demo balance"}</small>
            {o.can_cancel && <button onClick={run(async () => {
              await api(`/orders/${o.order_id}/cancel`, "POST");
              refresh();
              onWalletChange();
            })}>Cancel order · refund</button>}
          </div>
        ))}
      </section>

      <section className="card">
        <h3>Use from another AI assistant</h3>
        <p className="muted">MCP server: <code>{location.origin}/mcp</code></p>
        <button onClick={run(async () => setMcpToken((await api<{ token: string }>("/me/mcp-token", "POST")).token))}>Create MCP token</button>
        {token && <p className="secret">Shown once. Keep it private:<br /><code>{token}</code></p>}
      </section>
      {error && <p className="error">{error}</p>}
    </aside>
  );
}
