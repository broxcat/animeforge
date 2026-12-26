/** Ce que la Connexion et la page Compte partagent : champ de mot de passe et attente après trop d'essais. */
import { ArrowBigUpDash } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent, type MouseEvent, type Ref } from "react";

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
