import { useCallback, useEffect, useState } from "react";
import { api } from "../api";

interface Dish { dish_id: string; name: string; price: number; spice_level: number }
interface Menu { host: string; restaurant: string; dishes: Dish[]; hidden: number }
interface GuestLine { dish_id: string; name: string; quantity: number; unit_price: number; line_total: number }
interface GuestState {
  guest_token: string; friend: string; diet: string; allergens: string[];
  items: GuestLine[]; submitted: boolean;
}

function readGuestState(code: string): GuestState | undefined {
  try {
    const stored = localStorage.getItem(`twiggy_group_${code}`);
    if (!stored) return undefined;
    const state = JSON.parse(stored) as Partial<GuestState>;
    if (typeof state.guest_token === "string" && typeof state.friend === "string"
      && typeof state.diet === "string" && Array.isArray(state.allergens)
      && Array.isArray(state.items) && typeof state.submitted === "boolean") {
      return state as GuestState;
    }
    return undefined;
  } catch {
    return undefined;
  }
}

/** Page a friend opens from a shared link. No account needed. */
export function Group({ code }: { code: string }) {
  const [stored] = useState(() => readGuestState(code));
  const [friend, setFriend] = useState(stored?.friend ?? "");
  const [diet, setDiet] = useState(stored?.diet ?? "nonveg");
  const [allergens, setAllergens] = useState(stored?.allergens.join(", ") ?? "");
  const [guestToken, setGuestToken] = useState(stored?.guest_token ?? "");
  const [items, setItems] = useState<GuestLine[]>(stored?.items ?? []);
  const [submitted, setSubmitted] = useState(stored?.submitted ?? false);
  const [menu, setMenu] = useState<Menu>();
  const [status, setStatus] = useState("");

  const applyGuestState = useCallback((state: GuestState): boolean => {
    setGuestToken(state.guest_token);
    setFriend(state.friend);
    setDiet(state.diet);
    setAllergens(state.allergens.join(", "));
    setItems(state.items);
    setSubmitted(state.submitted);
    try {
      localStorage.setItem(`twiggy_group_${code}`, JSON.stringify(state));
      return true;
    } catch {
      setStatus("Your browser could not save this session. Keep this tab open to manage your selections.");
      return false;
    }
  }, [code]);

  useEffect(() => {
    const query = new URLSearchParams({ diet, allergens });
    api<Menu>(`/group/${code}?${query}`).then(setMenu).catch((e) => setStatus(e.message));
  }, [code, diet, allergens]);

  useEffect(() => {
    if (!guestToken) return;
    api<GuestState>(`/group/${code}/me`, "POST", { guest_token: guestToken })
      .then(applyGuestState)
      .catch((e) => setStatus(e.message));
  }, [code, guestToken, applyGuestState]);

  async function add(dish: Dish) {
    if (!friend.trim()) return setStatus("Enter your name first");
    try {
      const state = await api<GuestState>(`/group/${code}/items`, "POST", {
        friend, diet, dish_id: dish.dish_id,
        allergens: allergens.split(",").map((a) => a.trim()).filter(Boolean),
        guest_token: guestToken || undefined,
      });
      const saved = applyGuestState(state);
      if (saved) setStatus(`Added ${dish.name} to your selections`);
    } catch (e) {
      setStatus((e as Error).message);
    }
  }

  async function remove(dishId: string) {
    try {
      const state = await api<GuestState>(`/group/${code}/items/remove`, "POST", {
        dish_id: dishId, guest_token: guestToken,
      });
      const saved = applyGuestState(state);
      if (saved) setStatus("Removed from your selections");
    } catch (e) {
      setStatus((e as Error).message);
    }
  }

  async function submit() {
    try {
      const state = await api<GuestState>(`/group/${code}/submit`, "POST", { guest_token: guestToken });
      const saved = applyGuestState(state);
      if (saved) setStatus("Submitted. The host can now place the combined order.");
    } catch (e) {
      setStatus((e as Error).message);
    }
  }

  return (
    <main className="auth">
      <h1>Add to {menu?.host ?? "the"}'s order</h1>
      <p>{menu?.restaurant}</p>
      <div className="card">
        <label>Your name<input value={friend} disabled={Boolean(guestToken)} onChange={(e) => setFriend(e.target.value)} /></label>
        <label>Your diet
          <select value={diet} disabled={Boolean(guestToken)} onChange={(e) => setDiet(e.target.value)}>
            <option value="nonveg">Non-vegetarian</option><option value="eggetarian">Eggetarian</option>
            <option value="veg">Vegetarian</option><option value="jain">Jain</option>
          </select>
        </label>
        <label>Your allergies<input value={allergens} disabled={Boolean(guestToken)} onChange={(e) => setAllergens(e.target.value)} placeholder="peanut, dairy" /></label>
        {status && <p className="notice">{status}</p>}
        {menu?.dishes.map((d) => (
          <div className="row" key={d.dish_id}>
            <span>{d.name} {"🌶".repeat(Math.max(0, d.spice_level - 2))}</span>
            <button disabled={submitted} onClick={() => add(d)}>Add ₹{d.price}</button>
          </div>
        ))}
        {!!menu?.hidden && <p className="muted">{menu.hidden} dishes hidden for your diet or allergies.</p>}
        {!!guestToken && (
          <>
            <h3>Your selections</h3>
            {!items.length && <p className="muted">No dishes selected yet.</p>}
            {items.map((item) => (
              <div className="row" key={item.dish_id}>
                <span>{item.quantity} × {item.name} · ₹{item.line_total}</span>
                {!submitted && <button onClick={() => remove(item.dish_id)}>Remove</button>}
              </div>
            ))}
            <button className="primary" disabled={!items.length || submitted} onClick={submit}>
              {submitted ? "Submitted" : "Submit my order"}
            </button>
            <p className="muted">Your choices join the host's shared cart when submitted. The host places one combined order.</p>
          </>
        )}
      </div>
    </main>
  );
}
