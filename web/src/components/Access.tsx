/** Ce que la Connexion, la première connexion, Compte et Administration partagent : champ et formulaire de mot de passe, attente après trop d'essais, action confirmée par mot de passe. */
import { ArrowBigUpDash, LoaderCircle } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent, type MouseEvent, type ReactNode, type Ref } from "react";
import { call, type ApiError } from "../api";
import { cx, Dialog } from "./ui";

/** Le mot de passe reste dans le champ du navigateur : le formulaire le lit à l'envoi, l'état de la page ne le contient jamais. */
export function PasswordField({ label, name, autoComplete, error, hint, handle, first }: {
  label: string; name: string; autoComplete: "current-password" | "new-password"; error?: string; hint?: string; handle?: Ref<HTMLInputElement>; first?: boolean;
}) {
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const [shown, setShown] = useState(false);
  const [caps, setCaps] = useState(false);
  const look = (e: KeyboardEvent | MouseEvent) => setCaps(!!e.getModifierState("CapsLock"));
  useEffect(() => { // masqué dès l'envoi : le navigateur ne le range pas parmi les textes déjà saisis
    const form = box.current!.closest("form")!, hide = () => setShown(false);
    form.addEventListener("submit", hide);
    return () => form.removeEventListener("submit", hide);
  }, []);
  return <div className="field">
    <label id={`${id}-label`} htmlFor={id}>{label}</label>
    <div ref={box} className="secret">
      <input ref={handle} data-autofocus={first || undefined} id={id} name={name} type={shown ? "text" : "password"} autoComplete={autoComplete} autoCapitalize="none" autoCorrect="off" spellCheck={false}
        aria-invalid={!!error} aria-describedby={`${id}-notes`} onKeyDown={look} onKeyUp={look} onMouseDown={look} onBlur={() => setCaps(false)} />
      <button type="button" aria-describedby={`${id}-label`} onClick={() => setShown(!shown)}>{shown ? "Masquer" : "Afficher"}</button>
    </div>
    <div id={`${id}-notes`} className="field-notes">
      <p className="form-error" role="alert">{error}</p>
      {hint && !error && <small>{hint}</small>}
      {caps && <p className="caps" role="status"><ArrowBigUpDash size={14} aria-hidden />Verr. Maj est activé.</p>}
    </div>
  </div>;
}

/** Compte à rebours, juste même si l'appareil s'est mis en veille. */
export function useWait() {
  const [until, setUntil] = useState(0);
  const [left, setLeft] = useState(0);
  const start = useCallback((seconds: number) => { setUntil(Date.now() + seconds * 1000); setLeft(Math.ceil(seconds)); }, []);
  useEffect(() => {
    if (!until) return;
    const timer = setInterval(() => {
      const rest = Math.max(0, Math.ceil((until - Date.now()) / 1000));
      setLeft(rest);
      if (!rest) setUntil(0);
    }, 250);
    return () => clearInterval(timer);
  }, [until]);
  return { left, clock: `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`, start };
}

const MINIMUM = 12;
type Spot = "current" | "new" | "again" | "form";
/** Changer son mot de passe. Chaque refus s'affiche sous le champ en cause ; une session perdue passe par la Connexion. */
export function PasswordForm({ username, current: label, action, first, done }: {
  username: string; current: string; action: string; first?: boolean; done: () => Promise<unknown>;
}) {
  const [error, setError] = useState<{ at: Spot; text: string }>();
  const [busy, setBusy] = useState(false);
  const sending = useRef(false); // un double envoi n'attend pas l'affichage du bouton grisé
  const [waited, setWaited] = useState(false);
  const wait = useWait();
  const fields = { current: useRef<HTMLInputElement>(null), new: useRef<HTMLInputElement>(null), again: useRef<HTMLInputElement>(null) };
  useEffect(() => { if (first) fields.current.current!.focus(); }, []); // eslint-disable-line
  const fail = (at: Spot, text: string) => { setError({ at, text }); if (at !== "form") fields[at].current?.focus(); };
  const of = (at: Spot) => error?.at === at ? error.text : undefined;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (sending.current || wait.left) return;
    setError(undefined); setWaited(false);
    const [current, next, again] = [fields.current.current!.value, fields.new.current!.value, fields.again.current!.value];
    if (!current) return fail("current", first ? "Écris le mot de passe provisoire." : "Écris ton mot de passe actuel.");
    if ([...next].length < MINIMUM) return fail("new", `Il faut ${MINIMUM} caractères au moins.`);
    if (next !== again) return fail("again", "Les deux mots de passe sont différents.");
    sending.current = true; setBusy(true);
    try {
      await call("POST", "account/password", { current, new: next }, 30_000);
      for (const field of Object.values(fields)) if (field.current) field.current.value = "";
      await done();
    } catch (problem) {
      const { status, message, wait: delay } = problem as ApiError;
      if (status === 429 && delay) { wait.start(delay); setWaited(true); }
      if (status === 403 && fields.current.current) fields.current.current.value = "";
      if (status !== 401) fail(status === 403 ? "current" : status === 422 ? "new" : "form", first && status === 403 ? "Mot de passe provisoire incorrect." : message);
    }
    sending.current = false; setBusy(false);
  };
  const ready = waited && !wait.left;
  return <form onSubmit={submit} onInput={(e) => { if ((e.target as HTMLInputElement).name === error?.at) setError(undefined); }} noValidate>
    <input name="username" autoComplete="username" value={username} readOnly hidden />
    <PasswordField handle={fields.current} label={label} name="current" autoComplete="current-password" error={of("current")} />
    <PasswordField handle={fields.new} label="Nouveau mot de passe" name="new" autoComplete="new-password" error={of("new")}
      hint={`${MINIMUM} caractères au moins. Ni un mot de passe courant, ni ton identifiant.`} />
    <PasswordField handle={fields.again} label="Confirmation" name="again" autoComplete="new-password" error={of("again")} />
    <p className="form-error" role="alert">{!ready && of("form")}</p>
    {ready && <p className="form-note" role="status">Tu peux réessayer.</p>}
    <button className="button primary" disabled={busy || wait.left > 0}>{busy && <LoaderCircle size={16} className="spin" aria-hidden />}
      {wait.left ? `Réessayer dans ${wait.clock}` : action}</button>
  </form>;
}

/** Une action que l'administrateur confirme par son mot de passe. Les refus s'affichent sous le champ en cause. */
export function Guarded<T>({ title, text, action, danger, admin, field, send, done, gone, unsure, back, onClose }: {
  title: string; text: ReactNode; action: string; danger?: boolean; admin: string;
  field?: { label: string; hint?: string; check: (value: string) => string | undefined };
  send: (password: string, value: string) => Promise<T>; done: (reply: T) => unknown;
  gone: () => unknown; /** sans réponse du serveur, l'action a pu être faite : relire la liste */ unsure: () => unknown;
  /** « Revenir » à la boîte d'avant, à la place d'« Annuler » */ back?: () => void; onClose: () => void;
}) {
  const [error, setError] = useState<{ at: "account" | "password" | "form"; text: string }>();
  const [busy, setBusy] = useState(false);
  const [waited, setWaited] = useState(false);
  const sending = useRef(false);
  const wait = useWait();
  const value = useRef<HTMLInputElement>(null);
  const password = useRef<HTMLInputElement>(null);
  useEffect(() => { // fermée, même après un refus : rien de saisi ne reste dans la page
    const box = password.current!;
    return () => { box.value = ""; };
  }, []);
  const fail = (at: "account" | "password" | "form", message: string) => {
    setError({ at, text: message });
    (at === "account" ? value : at === "password" ? password : undefined)?.current?.focus();
  };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (sending.current || wait.left) return;
    setError(undefined); setWaited(false);
    const typed = value.current?.value.trim() ?? "", wrong = field?.check(typed);
    if (wrong) return fail("account", wrong);
    if (!password.current!.value) return fail("password", "Écris ton mot de passe.");
    sending.current = true; setBusy(true);
    try {
      const reply = await send(password.current!.value, typed);
      if (password.current) password.current.value = "";
      await done(reply);
    } catch (problem) {
      const { status, message, wait: delay } = problem as ApiError;
      if (status === 404) await gone();
      else {
        if (status === 0) unsure();
        if (status === 429 && delay) { wait.start(delay); setWaited(true); }
        if (status === 403 && password.current) password.current.value = "";
        if (status !== 401) fail(status === 403 ? "password" : field && (status === 409 || status === 422) ? "account" : "form", message);
      }
    }
    sending.current = false; setBusy(false);
  };
  const ready = waited && !wait.left;
  // Pendant l'envoi, la boîte reste : le mot de passe provisoire arrive dans la réponse, une seule fois.
  return <Dialog title={title} firm onClose={() => { if (!sending.current) onClose(); }}>
    <p className="muted">{text}</p>
    <form onSubmit={submit} noValidate autoComplete="off" onInput={(e) => { if ((e.target as HTMLInputElement).name === error?.at) setError(undefined); }}>
      {field && <div className="field"><label htmlFor="managed-account">{field.label}</label>
        <input ref={value} data-autofocus id="managed-account" name="account" autoComplete="off" autoCapitalize="none" autoCorrect="off" spellCheck={false}
          aria-invalid={error?.at === "account"} aria-describedby="managed-account-notes" />
        <div id="managed-account-notes" className="field-notes"><p className="form-error" role="alert">{error?.at === "account" && error.text}</p>
          {field.hint && error?.at !== "account" && <small>{field.hint}</small>}</div></div>}
      {/* Le navigateur rattache le mot de passe à ce nom, pas à celui du compte géré. */}
      <input name="username" autoComplete="username" value={admin} readOnly hidden />
      <PasswordField handle={password} first={!field} label="Ton mot de passe" name="password" autoComplete="current-password" error={error?.at === "password" ? error.text : undefined} />
      <p className="form-error" role="alert">{!ready && error?.at === "form" && error.text}</p>
      {ready && <p className="form-note" role="status">Tu peux réessayer.</p>}
      <footer><button type="button" className="button" disabled={busy} onClick={back ?? onClose}>{back ? "Revenir" : "Annuler"}</button>
        <button className={cx("button", danger ? "danger-solid" : "primary")} disabled={busy || wait.left > 0}>{busy && <LoaderCircle size={16} className="spin" aria-hidden />}
          {wait.left ? `Réessayer dans ${wait.clock}` : action}</button></footer>
    </form>
  </Dialog>;
}
