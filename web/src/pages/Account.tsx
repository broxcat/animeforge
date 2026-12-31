import { LoaderCircle, Monitor, ShieldAlert, ShieldCheck, Smartphone } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { call, events, type Account as Data, type ApiError, type OpenSession } from "../api";
import { PasswordForm } from "../components/Access";
import { Confirm, cx, Failure } from "../components/ui";
import { Accounts } from "../components/Accounts";
import { BaseCard, PriceCard } from "../components/Credits";
import { useBase, useStore } from "../store";

const SHOWN = 10;
const day = (at: number) => new Date(at * 1000).toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });
const moment = (at: number) => new Date(at * 1000).toLocaleString("fr-FR", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
function ago(at: number) {
  const minutes = Math.floor((Date.now() / 1000 - at) / 60);
  return minutes < 2 ? "active à l'instant" : minutes < 60 ? `active il y a ${minutes} min` : minutes < 24 * 60 ? `active il y a ${Math.floor(minutes / 60)} h` : `active le ${moment(at)}`;
}

/** `admin` choisit seulement ce qui est montré. Un utilisateur n'a ni certificat à surveiller, ni comptes à gérer. */
export function Account({ admin }: { admin: boolean }) {
  const { certificate: live, canRender } = useStore();
  const [data, setData] = useState<Data>();
  const [problem, setProblem] = useState("");
  const load = useCallback(async () => {
    setProblem("");
    try { setData(await call<Data>("GET", "account")); } catch (error) { setProblem((error as Error).message); }
  }, []);
  useEffect(() => {
    load();
    const back = () => { if (document.visibilityState === "visible") load(); };
    events.addEventListener("reconnected", load);
    document.addEventListener("visibilitychange", back);
    return () => { events.removeEventListener("reconnected", load); document.removeEventListener("visibilitychange", back); };
  }, [load]);

  if (!data) return <main className="account">{problem ? <Failure text={problem} retry={load} />
    : <div className="alone"><LoaderCircle size={24} className="spin" role="status" aria-label="Chargement" /></div>}</main>;
  const certificate = live ?? data.certificate;
  return <main className="account">
    <header><i className="portrait" aria-hidden>{data.username.slice(0, 1).toUpperCase()}</i>
      <div><h1>{data.username}</h1><p className="muted">Mot de passe changé le {day(data.password_changed)}</p></div></header>
    {!canRender && <p className="account-note muted">La création d'images et de films arrive bientôt pour ton compte. Tes images importées et tes personnages sont dans Ressources.</p>}
    <div className="account-columns">
      <div>
        <PasswordCard username={data.username} changed={load} />
        {admin && <section className="card" aria-labelledby="certificate-title"><h2 id="certificate-title">Certificat HTTPS</h2>
          <div className={cx("certificate", certificate.error && "failed")}>
            {certificate.error ? <ShieldAlert size={18} aria-hidden /> : <ShieldCheck size={18} aria-hidden />}
            <div><b>{certificate.error ? "À vérifier" : certificate.expires ? `Valable jusqu'au ${day(certificate.expires)}` : "Aucun certificat"}</b>
              <p className="muted">{certificate.error ?? "Il se renouvelle tout seul, avant sa fin."}</p></div>
          </div></section>}
      </div>
      <Sessions sessions={data.sessions} reload={load} />
    </div>
    {admin && <Accounts admin={data.username} />}
    {admin && <BaseCard />}
    {admin && <PriceCard />}
  </main>;
}

function PasswordCard({ username, changed }: { username: string; changed: () => Promise<void> }) {
  const { notify } = useBase();
  return <section className="card" aria-labelledby="password-title"><h2 id="password-title">Mot de passe</h2>
    <PasswordForm username={username} current="Mot de passe actuel" action="Changer le mot de passe"
      done={() => { notify("Mot de passe changé. Les autres sessions sont fermées."); return changed(); }} /></section>;
}

function Sessions({ sessions, reload }: { sessions: OpenSession[]; reload: () => Promise<void> }) {
  const { attempt, notify } = useBase();
  const [all, setAll] = useState(false);
  const [asking, setAsking] = useState(false);
  const [closing, setClosing] = useState<string>();
  const title = useRef<HTMLHeadingElement>(null);
  const list = useRef<HTMLUListElement>(null);
  // Le bouton d'où venait le focus disparaît quand il ne reste que cette session.
  const hush = () => { flushSync(() => setAsking(false)); if (document.activeElement === document.body) title.current?.focus({ preventScroll: true }); };
  const showAll = () => { flushSync(() => setAll(true)); list.current?.children[SHOWN]?.querySelector("button")?.focus(); };
  const shown = all ? sessions : sessions.slice(0, SHOWN); // triées par le serveur, celle-ci d'abord
  const others = sessions.filter((s) => !s.current).length;
  const close = async (s: OpenSession) => {
    setClosing(s.id);
    const done = await attempt(async () => {
      try { await call("DELETE", `account/sessions/${s.id}`); } catch (error) { if ((error as ApiError).status !== 404) throw error; } // déjà fermée
      return true;
    });
    if (done) { await reload(); notify("Session fermée."); title.current?.focus({ preventScroll: true }); }
    setClosing(undefined);
  };
  return <section className="card" aria-labelledby="sessions-title">
    <header><h2 ref={title} tabIndex={-1} id="sessions-title">Sessions ouvertes ({sessions.length})</h2>
      {others > 0 && <button type="button" className="button small danger" onClick={() => setAsking(true)}>Fermer les autres</button>}</header>
    <ul ref={list} className="sessions">{shown.map((s) => {
      const Icon = /android|iphone|ipad|mobile/i.test(s.device) ? Smartphone : Monitor;
      return <li key={s.id}><Icon size={18} aria-hidden />
        <div><b>{s.device} {s.current && <span className="soon">Cette session</span>}</b>
          <small>{s.address} · {s.current ? "active à l'instant" : ago(s.last_seen)}</small>
          <small>Ouverte le {moment(s.created)}, jusqu'au {moment(s.expires)}</small></div>
        {!s.current && <button type="button" className="button small" disabled={!!closing} aria-label={`Fermer la session ${s.device}, ${s.address}`} onClick={() => close(s)}>
          {closing === s.id && <LoaderCircle size={14} className="spin" aria-hidden />}Fermer</button>}</li>;
    })}</ul>
    {!others && <p className="muted">Aucune autre session n'est ouverte.</p>}
    {sessions.length > shown.length && <button type="button" className="button" onClick={showAll}>Afficher les {sessions.length - shown.length} autres</button>}
    {asking && <Confirm title="Fermer les autres sessions ?" action="Fermer les autres" onClose={hush}
      text={`${others > 1 ? `${others} sessions seront fermées` : "Une session sera fermée"}. Il faudra s'y reconnecter. Celle-ci reste ouverte.`}
      onConfirm={() => attempt(async () => {
        const { closed } = await call<{ closed: number }>("POST", "account/sessions/close-others");
        await reload();
        notify(closed > 1 ? `${closed} sessions fermées.` : "Session fermée.");
      })} />}
  </section>;
}
