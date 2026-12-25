export interface ProfileForm { name: string; city: string; address: string; diet: string; allergens: string; budget: number }

export const emptyProfile: ProfileForm = { name: "", city: "Bengaluru", address: "", diet: "veg", allergens: "", budget: 500 };

export const toPayload = (form: ProfileForm) => ({
  ...form, name: form.name || "Guest",
  allergens: form.allergens.split(",").map((a) => a.trim()).filter(Boolean),
});

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS = [["veg", "Vegetarian"], ["jain", "Jain"], ["eggetarian", "Eggetarian"], ["nonveg", "Non-vegetarian"]];

export function ProfileFields({ value, onChange, startingFunds = false }: {
  value: ProfileForm; onChange: (v: ProfileForm) => void; startingFunds?: boolean;
}) {
  const set = (key: keyof ProfileForm) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    onChange({ ...value, [key]: key === "budget" ? Number(e.target.value) : e.target.value });
  return (
    <>
      <div className="profile-section">
        <h3>About you</h3>
        <label>Name<input autoComplete="name" value={value.name} onChange={set("name")} /></label>
        <label>City<select value={value.city} onChange={set("city")}>{CITIES.map((c) => <option key={c}>{c}</option>)}</select></label>
      </div>
      <div className="profile-section">
        <h3>Delivery</h3>
        <label>Delivery address<input autoComplete="street-address" value={value.address} onChange={set("address")} placeholder="Flat, street, area" /></label>
        <label>{startingFunds ? "Starting balance or budget (₹)" : "Default food budget (₹)"}
          <input type="number" min={1} max={100000} value={value.budget} onChange={set("budget")} />
        </label>
        {startingFunds && <small>The amount you set is also your starting demo balance. No real money is used
          .</small>}
      </div>
      <div className="profile-section">
        <h3>Food preferences</h3>
        <label>Diet<select value={value.diet} onChange={set("diet")}>{DIETS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>
        <label>Allergies (comma separated)<input value={value.allergens} onChange={set("allergens")} placeholder="peanut, dairy" /></label>
        <small>We use these preferences to filter dishes and apply food-safety checks.</small>
      </div>
    </>
  );
}
