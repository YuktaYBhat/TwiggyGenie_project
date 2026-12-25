import { useState } from "react";
import { api, setToken } from "../api";
import type { User } from "../types";
import { ProfileFields, emptyProfile, toPayload } from "./ProfileFields";

export function Auth({ onDone }: { onDone: (user: User) => void }) {
  const [mode, setMode] = useState<"login" | "signup">("signup");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [profile, setProfile] = useState(emptyProfile);
  const [error, setError] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    try {
      const body = mode === "login" ? { email, password } : { email, password, ...toPayload(profile) };
      const result = await api<{ token: string; user: User }>(`/auth/${mode}`, "POST", body);
      setToken(result.token);
      onDone(result.user);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <main className="auth">
      <h1>Twiggy <span>Genie</span></h1>
      <p>Say what you want to eat. Genie finds it, checks it against your diet and allergies, and orders only when you say yes.</p>
      <form className="card" onSubmit={submit}>
        <div className="tabs">
          <button type="button" className={mode === "signup" ? "on" : ""} onClick={() => setMode("signup")}>Sign up</button>
          <button type="button" className={mode === "login" ? "on" : ""} onClick={() => setMode("login")}>Log in</button>
        </div>
        <label>Email<input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <label>Password<input type="password" required minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        {mode === "signup" && <ProfileFields value={profile} onChange={setProfile} startingFunds />}
        {error && <p className="error">{error}</p>}
        <button className="primary">{mode === "signup" ? "Create account" : "Log in"}</button>
      </form>
    </main>
  );
}
