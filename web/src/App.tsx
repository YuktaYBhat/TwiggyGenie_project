import { useCallback, useEffect, useState } from "react";
import { api, getToken, setToken, stream } from "./api";
import { Auth } from "./components/Auth";
import { Chat } from "./components/Chat";
import { Group } from "./components/Group";
import { ProfileFields, toPayload, type ProfileForm } from "./components/ProfileFields";
import { Sidebar } from "./components/Sidebar";
import type { Cart, Order, User } from "./types";

export function App() {
  const groupCode = location.pathname.match(/^\/group\/([\w-]+)/)?.[1];
  const [user, setUser] = useState<User>();
  const [loading, setLoading] = useState(Boolean(getToken()));
  const [cart, setCart] = useState<Cart>();
  const [orders, setOrders] = useState<Order[]>([]);
  const [editing, setEditing] = useState<ProfileForm>();
  const [profileError, setProfileError] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);
  const [fundAmount, setFundAmount] = useState("");
  const [fundError, setFundError] = useState("");
  const [addingFunds, setAddingFunds] = useState(false);

  const refresh = useCallback(() => {
    api<Order[]>("/orders").then(setOrders).catch(() => {});
    api<Cart>("/cart").then(setCart).catch(() => {});
  }, []);
  const refreshAfterOrder = useCallback(() => {
    refresh();
    api<User>("/me").then(setUser).catch(() => {});
  }, [refresh]);

  useEffect(() => {
    if (getToken()) api<User>("/me").then(setUser).catch(() => setToken("")).finally(() => setLoading(false));
  }, []);

  // Live tracking: the server pushes every status change.
  useEffect(() => {
    if (!user) return;
    refresh();
    const controller = new AbortController();
    const connect = () =>
      stream("/events", (event) => {
        if (event.type === "cart") setCart(event.cart);
        else refresh();
      }, undefined, controller.signal)
        .catch(() => {})
        .finally(() => { if (!controller.signal.aborted) setTimeout(connect, 3000); });
    void connect();
    return () => controller.abort();
  }, [user, refresh]);

  if (groupCode) return <Group code={groupCode} />;
  if (loading) return <p className="muted center">Loading…</p>;
  if (!user) return <Auth onDone={setUser} />;

  async function saveProfile(e: React.FormEvent) {
    e.preventDefault();
    setProfileError("");
    setSavingProfile(true);
    try {
      setUser(await api<User>("/me", "PUT", toPayload(editing!)));
      setEditing(undefined);
      refresh();
    } catch (error) {
      setProfileError((error as Error).message);
    } finally {
      setSavingProfile(false);
    }
  }

  async function addDemoFunds() {
    const amount = Number(fundAmount);
    if (!Number.isSafeInteger(amount) || amount <= 0) {
      setFundError("Enter a whole amount greater than zero.");
      return;
    }
    setFundError("");
    setAddingFunds(true);
    try {
      setUser(await api<User>("/me/wallet/add", "POST", { amount }));
      setFundAmount("");
    } catch (error) {
      setFundError((error as Error).message);
    } finally {
      setAddingFunds(false);
    }
  }

  const money = (amount: number) => `₹${amount.toLocaleString("en-IN")}`;

  return (
    <div className="app">
      <header>
        <h1>Twiggy <span>Genie</span></h1>
        <div>
          <span className="muted">{user.name} · {user.city} · {user.diet}{user.allergens.length ? ` · no ${user.allergens.join(", ")}` : ""}</span>
          <span className="wallet-badge" title="Demo balance; no real money is used">{money(user.wallet_balance)} demo balance</span>
          <button onClick={() => setEditing({ ...user, allergens: user.allergens.join(", ") })}>Profile</button>
          <button onClick={async () => { await api("/auth/logout", "POST").catch(() => {}); setToken(""); setUser(undefined); }}>Log out</button>
        </div>
      </header>
      {editing && (
        <div className="profile-overlay">
          <form className="card profile-panel" onSubmit={saveProfile} role="dialog" aria-modal="true" aria-labelledby="profile-title">
            <div className="profile-heading">
              <div><h2 id="profile-title">Your profile</h2><p className="muted">Personalize recommendations and delivery details.</p></div>
              <button type="button" aria-label="Close profile" onClick={() => setEditing(undefined)}>×</button>
            </div>
            <p className="profile-account"><span>Account</span><strong>{user.email || "Guest account"}</strong></p>
            <p className="profile-account"><span>Demo wallet balance</span><strong>{money(user.wallet_balance)}</strong></p>
            <div className="wallet-funding">
              <label>Add demo funds (₹)
                <input type="number" min={1} max={1000000} step={1} value={fundAmount}
                  onChange={(e) => setFundAmount(e.target.value)} placeholder="Enter an amount" />
              </label>
              <button type="button" disabled={addingFunds || !fundAmount} onClick={() => void addDemoFunds()}>
                {addingFunds ? "Adding…" : "Add demo funds"}
              </button>
              {fundError && <p className="error">{fundError}</p>}
              <small>Adding funds updates your saved demo balance; it does not charge you.</small>
            </div>
            <ProfileFields value={editing} onChange={setEditing} />
            {profileError && <p className="error">{profileError}</p>}
            <div className="actions profile-actions">
              <button className="primary" disabled={savingProfile}>{savingProfile ? "Saving…" : "Save changes"}</button>
              <button type="button" disabled={savingProfile} onClick={() => setEditing(undefined)}>Cancel</button>
            </div>
          </form>
        </div>
      )}
      <div className="layout">
        <Chat onCart={setCart} onOrderChange={refreshAfterOrder} />
        <Sidebar cart={cart} orders={orders} onCart={setCart} refresh={refresh} onWalletChange={refreshAfterOrder} />
      </div>
    </div>
  );
}
