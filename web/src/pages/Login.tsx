import { LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { call, type ApiError, type Session } from "../api";
import { PasswordField, useWait } from "../components/Access";
import { useModal } from "../components/ui";

interface Props { ended: boolean; username: string; remember?: boolean; note?: string; onDone: () => Promise<void> }

export function Login({ ended, username, remember = false, note, onDone }: Props) {
  const [error, setError] = useState("");
  const [missing, setMissing] = useState<"username" | "password">();
  const [refused, setRefused] = useState(false);
  const [busy, setBusy] = useState(false);
  const [waited, setWaited] = useState(false);
  const wait = useWait();
  const name = useRef<HTMLInputElement>(null);
  const password = useRef<HTMLInputElement>(null);
  useEffect(() => (username ? password : name).current!.focus(), []); // eslint-disable-line

  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (busy || wait.left) return;
    setError(""); setWaited(false); setMissing(undefined);
    if (!name.current!.value.trim()) { setMissing("username"); return name.current!.focus(); }
    if (!password.current!.value) { setMissing("password"); return password.current!.focus(); }
    setBusy(true);
    try {
      await call<Session>("POST", "session", { username: name.current!.value.trim(), password: password.current!.value,
        remember: new FormData(e.currentTarget).has("remember") }, 30_000);
      await onDone();
    } catch (problem) {
      const { status, message, wait: delay } = problem as ApiError;
      setError(message); setRefused(status === 401 || status === 429);
      if (status === 429 && delay) { wait.start(delay); setWaited(true); }
      if (status === 401 && password.current) password.current.value = "";
      password.current?.focus();
    }
    setBusy(false);
  };
  const ready = waited && !wait.left;
  return <main className="login"><div className="halo" aria-hidden />
    <form onSubmit={submit} onInput={(e) => { if ((e.target as HTMLInputElement).name === missing) setMissing(undefined); }} noValidate>
      <header><img src="/logo.svg" alt="" width={44} height={44} /><h1>AnimeForge</h1>
        <p className="muted">{ended ? `Ta session a pris fin. ${note ?? "Reconnecte-toi pour continuer."}` : "Ton studio d'animation, chez toi."}</p></header>
      <div className="field"><label htmlFor="login-name">Identifiant</label>
        <input ref={name} data-autofocus={!username || undefined} id="login-name" name="username" autoComplete="username" autoCapitalize="none" autoCorrect="off" spellCheck={false} defaultValue={username}
          aria-invalid={missing === "username"} aria-describedby="login-name-error" />
        <p id="login-name-error" className="form-error" role="alert">{missing === "username" && "Écris ton identifiant."}</p></div>
      <PasswordField handle={password} first={!!username} label="Mot de passe" name="password" autoComplete="current-password" error={missing === "password" ? "Écris ton mot de passe." : undefined} />
      <div className="remember"><label className="toggle"><input type="checkbox" name="remember" defaultChecked={remember} aria-describedby="login-remember" />Rester connecté</label>
        <small id="login-remember">30 jours sur cet appareil. Sinon, 12 heures au plus, ou jusqu'à la fermeture du navigateur.</small></div>
      <p className="form-error" role="alert">{!ready && error}</p>
      {ready && <p className="form-note" role="status">Tu peux réessayer.</p>}
      <button className="button primary" disabled={busy || wait.left > 0}>{busy && <LoaderCircle size={16} className="spin" aria-hidden />}
        {wait.left ? `Réessayer dans ${wait.clock}` : busy ? "Connexion…" : "Se connecter"}</button>
      {refused && <div className="form-note"><p>Mot de passe perdu, ou provisoire expiré ? Demandes-en un nouveau à l'administrateur. Si c'est toi, réinitialise-le dans le terminal :</p>
        <code className="command">/home/forge/animeforge/.venv/bin/<wbr />animeforge account reset</code></div>}
    </form>
  </main>;
}

/** La session est finie pendant que l'app est ouverte : la Connexion se pose par-dessus, l'app reste montée avec tout ce qui y est écrit. */
export function LoginOver(props: Omit<Props, "ended">) {
  const ref = useRef<HTMLDialogElement>(null);
  const [place] = useState(() => { const s = getSelection(); return s?.rangeCount ? s.getRangeAt(0).cloneRange() : null; }); // curseur dans le texte
  useModal(ref);
  useEffect(() => () => { // après useModal, qui vient de rendre le focus
    const field = document.activeElement as HTMLElement | null;
    if (place && field?.isContentEditable && field.contains(place.startContainer)) { getSelection()!.removeAllRanges(); getSelection()!.addRange(place); }
  }, [place]);
  const reopen = () => { if (ref.current && !ref.current.open) ref.current.showModal(); }; // un deuxième Échap ferme sans prévenir
  return createPortal(<dialog ref={ref} className="login-over" aria-label="Connexion" onCancel={(e) => e.preventDefault()} onClose={reopen}>
    <Login ended {...props} /></dialog>, document.body);
}
