import { LoaderCircle } from "lucide-react";
import { useRef, useState } from "react";
import { call } from "../api";

export function Login({ onDone }: { onDone: () => void }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  return <main className="login"><div className="halo" aria-hidden />
    <form onSubmit={async (e) => {
      e.preventDefault(); setBusy(true); setError("");
      try { await call("POST", "session", { password }); onDone(); } catch (problem) { setError((problem as Error).message); setPassword(""); field.current?.focus(); }
      setBusy(false);
    }}>
      <img src="/logo.svg" alt="" width={44} height={44} /><h1>AnimeForge</h1><p className="muted">Ton studio d'animation, chez toi.</p>
      <label className="field">Mot de passe
        <input ref={field} type="password" autoComplete="current-password" autoFocus required value={password} aria-invalid={!!error} aria-describedby="login-error" onChange={(e) => setPassword(e.target.value)} /></label>
      <p id="login-error" className="form-error" role="alert">{error}</p>
      <button className="button primary" disabled={busy || !password}>{busy && <LoaderCircle size={16} className="spin" aria-hidden />}Se connecter</button>
    </form>
  </main>;
}
