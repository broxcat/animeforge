import { useState } from "react";
import { call, type ApiError } from "../api";
import { PasswordForm } from "../components/Access";

/** Première connexion : le mot de passe donné par l'administrateur est provisoire. On ne peut qu'en choisir un autre, ou partir. */
export function FirstPassword({ username, onDone, onSignedOut }: { username: string; onDone: () => Promise<void>; onSignedOut: () => void }) {
  const [problem, setProblem] = useState("");
  const [changed, setChanged] = useState(false); // changé, mais la page n'a pas pu s'ouvrir
  const open = async () => {
    setProblem("");
    try { await onDone(); } catch (error) { setChanged(true); setProblem((error as Error).message); }
  };
  const signOut = async () => {
    setProblem("");
    try { await call("DELETE", "session"); } catch (error) {
      if ((error as ApiError).status !== 401) return setProblem(`Tu es encore connecté. ${(error as Error).message}`);
    }
    onSignedOut();
  };
  return <main className="login"><div className="halo" aria-hidden />
    <div className="login-box">
      <header><img src="/logo.svg" alt="" width={44} height={44} /><h1>{changed ? "Mot de passe changé" : "Choisis ton mot de passe"}</h1>
        {!changed && <p className="muted">Bienvenue, <b>{username}</b>. Celui que tu as reçu est provisoire : remplace-le pour continuer.</p>}</header>
      {changed ? <button type="button" className="button primary" onClick={open}>Continuer</button>
        : <PasswordForm first username={username} current="Mot de passe provisoire" action="Enregistrer et continuer" done={open} />}
      <p className="form-error" role="alert">{problem}</p>
      <button type="button" className="button" onClick={signOut}>Se déconnecter</button>
    </div>
  </main>;
}
