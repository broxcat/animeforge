/** Tous les comptes, dans la page Administration. */
import { Coins, Copy, Check, Ellipsis, Eye, KeyRound, LoaderCircle, Trash2, TriangleAlert, UserRoundCheck, UserRoundPlus, UserRoundX } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { call, day, events, many, type ApiError, type Deleted, type Managed } from "../api";
import { go } from "../router";
import { useBase } from "../store";
import { Guarded } from "./Access";
import { BaseNote, CreditsDialog, creditsOf } from "./Credits";
import { Confirm, cx, Dialog, Failure, Menu, Popover } from "./ui";

const SHOWN = 10;
const until = (at: number) => new Date(at * 1000).toLocaleString("fr-FR", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
interface Given { account: Managed; temporary_password: string }
type Doing = { what: "create" } | { what: "renew" | "disable" | "remove" | "credits"; account: Managed } | { what: "visit"; uid: string; name: string } | { what: "given"; fresh: boolean; given: Given };

export function Accounts({ admin }: { admin: string }) {
  const { attempt, notify } = useBase();
  const [accounts, setAccounts] = useState<Managed[]>();
  const [deleted, setDeleted] = useState<Deleted[] | null>([]); // null : pas pu être lus
  const [problem, setProblem] = useState("");
  const [doing, setDoing] = useState<Doing>();
  const [enabling, setEnabling] = useState<string>();
  const [all, setAll] = useState(false);
  const title = useRef<HTMLHeadingElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const serial = useRef(0);
  const load = useCallback(async () => {
    const mine = ++serial.current;
    try {
      const [now, old] = await Promise.all([call<Managed[]>("GET", "accounts"), call<Deleted[]>("GET", "accounts/deleted").catch(() => null)]);
      if (mine === serial.current) { setAccounts(now); setDeleted(old); setProblem(""); }
    } catch (error) { if (mine === serial.current) setProblem((error as Error).message); }
  }, []);
  useEffect(() => {
    load();
    const back = () => { if (document.visibilityState === "visible") load(); };
    let timer = 0; // la file bouge : un solde a pu changer
    const later = () => { clearTimeout(timer); timer = window.setTimeout(load, 1000); };
    events.addEventListener("queue", later);
    events.addEventListener("reconnected", load);
    document.addEventListener("visibilitychange", back);
    return () => { clearTimeout(timer); events.removeEventListener("queue", later); events.removeEventListener("reconnected", load); document.removeEventListener("visibilitychange", back); };
  }, [load]);

  // Le compte d'où venait le focus a pu disparaître de la liste.
  const close = () => { flushSync(() => setDoing(undefined)); if (document.activeElement === document.body) title.current?.focus({ preventScroll: true }); };
  const gone = async () => { notify("Ce compte n'existe plus. La liste est à jour.", true); await load(); close(); };
  const given = (fresh: boolean) => (reply: Given) => { if (fresh) setAll(true); setDoing({ what: "given", fresh, given: reply }); load(); };
  /** Désactiver ou réactiver : sans mot de passe, donc sans formulaire. */
  const change = (a: Managed, action: "disable" | "enable") => attempt(async () => {
    try { await call("POST", `accounts/${a.uid}/${action}`); } catch (error) {
      if ((error as ApiError).status === 404) return gone();
      throw error;
    }
    await load();
    notify(action === "disable" ? `Compte ${a.username} désactivé.` : a.password_expired
      ? `Compte ${a.username} réactivé, mais son mot de passe provisoire a expiré : redonnes-en un.` : `Compte ${a.username} réactivé.`);
  });
  const enable = async (a: Managed) => { if (enabling) return; setEnabling(a.uid); await change(a, "enable"); setEnabling(undefined); };
  const showAll = () => { flushSync(() => setAll(true)); list.current?.children[SHOWN + 1]?.querySelector("button")?.focus(); };

  const shown = all ? accounts : accounts?.slice(0, SHOWN);
  return <section className="card accounts" aria-labelledby="accounts-title">
    <header><h2 ref={title} tabIndex={-1} id="accounts-title">Comptes{accounts ? ` (${accounts.length + 1})` : ""}</h2>
      {accounts && <button type="button" className="button small" onClick={() => setDoing({ what: "create" })}><UserRoundPlus size={14} aria-hidden />Créer un compte</button>}</header>
    {!accounts ? problem ? <Failure text={problem} retry={() => { setProblem(""); load(); }} />
      : <LoaderCircle size={20} className="spin" role="status" aria-label="Chargement des comptes" />
      : <>
        <p className="form-error" role="alert">{problem && `La liste n'est peut-être plus à jour. ${problem}`}</p>
        <ul ref={list} className="sessions"><li>
          <i className="portrait" aria-hidden>{admin.slice(0, 1).toUpperCase()}</i>
          <div><b>{admin} <span className="soon">Ton compte</span></b><small className="account-state fine">Actif</small><small>Administrateur</small></div>
          <span className="account-credits"><Coins size={13} aria-hidden /><span className="sr-only">Crédits : </span>Illimité</span><i className="no-menu" aria-hidden /></li>
          {shown!.map((a) => <li key={a.uid}>
          <i className="portrait" aria-hidden>{a.username.slice(0, 1).toUpperCase()}</i>
          <div><b>{a.username}</b><State account={a} /><small>Utilisateur · Créé le {day(a.created)}</small></div>
          {enabling === a.uid && <LoaderCircle size={16} className="spin" role="status" aria-label="Réactivation" />}
          <span className={cx("account-credits", !a.credits && "none")}>{a.credits && <Coins size={13} aria-hidden />}{(!a.credits || a.credits.unlimited) && <span className="sr-only">Crédits : </span>}{creditsOf(a)}</span>
          <Popover className="icon-button" label={`Actions pour ${a.username}`} button={<Ellipsis size={18} aria-hidden />}>
            {(shut) => <Menu label={`Actions pour ${a.username}`} close={shut} items={[
              { id: "visit", label: "Voir l'espace", note: "En lecture seule", icon: Eye, run: () => setDoing({ what: "visit", uid: a.uid, name: a.username }) },
              { id: "credits", label: "Crédits", note: a.credits ? undefined : "Ouvre Générer et Films à ce compte", icon: Coins, run: () => setDoing({ what: "credits", account: a }) },
              { id: "renew", label: "Redonner un mot de passe", icon: KeyRound, run: () => setDoing({ what: "renew", account: a }) },
              a.disabled ? { id: "enable", label: "Réactiver", icon: UserRoundCheck, run: () => enable(a) }
                : { id: "disable", label: "Désactiver", icon: UserRoundX, run: () => setDoing({ what: "disable", account: a }) },
              { id: "remove", label: "Supprimer", icon: Trash2, danger: true, run: () => setDoing({ what: "remove", account: a }) }]} />}
          </Popover></li>)}</ul>
        {!accounts.length && <p className="muted">Aucun autre compte que le tien. Crées-en un pour donner un accès à quelqu'un.</p>}
        {accounts.length > shown!.length && <button type="button" className="button" onClick={showAll}>Afficher {accounts.length - SHOWN > 1 ? `les ${many(accounts.length - SHOWN, "autre")}` : "le dernier"}</button>}
        {deleted === null ? <p className="form-error" role="alert">Les comptes supprimés n'ont pas pu être lus. Recharge la page pour réessayer.</p>
          : deleted.length > 0 && <div className="deleted-accounts"><h3>Comptes supprimés ({deleted.length})</h3><p className="muted">Ils ne peuvent plus se connecter. Leurs créations sont gardées.</p>
            <ul className="sessions">{deleted.map((d) => <li key={d.uid}><i className="portrait" aria-hidden><UserRoundX size={15} /></i>
              <div><b>{d.username}</b><small>{many(d.count, "élément")}{d.username === "compte supprimé" && ` · ${d.uid}`}</small></div>
              <button type="button" className="button small" aria-label={`Voir l'espace de ${d.username}`} onClick={() => setDoing({ what: "visit", uid: d.uid, name: d.username })}><Eye size={14} aria-hidden />Voir l'espace</button></li>)}</ul></div>}
      </>}

    {doing?.what === "create" && <Guarded title="Créer un compte" action="Créer le compte" admin={admin} onClose={close} gone={gone} unsure={load}
      text={<>Pour inviter quelqu'un, crée son compte, puis remets-lui l'identifiant et le mot de passe provisoire, affiché une seule fois. <BaseNote /></>}
      field={{ label: "Identifiant du nouveau compte", hint: "3 à 32 signes : lettres sans accent, chiffres, points, tirets ou soulignés.",
        check: (name) => name ? undefined : "Écris un identifiant." }}
      send={(password, username) => call<Given>("POST", "accounts", { username, password }, 30_000)} done={given(true)} />}
    {doing?.what === "visit" && <VisitDialog uid={doing.uid} name={doing.name} admin={admin} onClose={close} gone={gone} done={() => go(`/espace/${doing.uid}`)} />}
    {doing?.what === "renew" && <Guarded title="Redonner un mot de passe" action="Redonner un mot de passe" admin={admin} onClose={close} gone={gone} unsure={load}
      text={<><b>{doing.account.username}</b> recevra un nouveau mot de passe provisoire. L'ancien ne marchera plus et ses sessions ouvertes seront fermées.{doing.account.disabled && " Le compte restera désactivé."}</>}
      send={(password) => call<Given>("POST", `accounts/${doing.account.uid}/password`, { password }, 30_000)} done={given(false)} />}
    {doing?.what === "remove" && <Guarded title="Supprimer ce compte ?" action="Supprimer définitivement" danger admin={admin} onClose={close} gone={gone} unsure={load}
      text={<><b>{doing.account.username}</b> ne pourra plus se connecter et ses sessions seront fermées. C'est définitif. Ses créations restent : tu les verras sous « Comptes supprimés ».</>}
      field={{ label: "Retape l'identifiant du compte", check: (name) => name.toLowerCase() === doing.account.username.toLowerCase() ? undefined : `Écris exactement : ${doing.account.username}` }}
      send={(password, confirm) => call("DELETE", `accounts/${doing.account.uid}`, { password, confirm }, 30_000)}
      done={async () => { await load(); close(); notify(`Compte ${doing.account.username} supprimé.`); }} />}
    {doing?.what === "disable" && <Confirm title={`Désactiver ${doing.account.username} ?`} action="Désactiver" onClose={close}
      text="Ses sessions se ferment et la connexion lui est refusée. Ses créations restent. Tu pourras réactiver le compte."
      onConfirm={async () => { await change(doing.account, "disable"); }} />}
    {doing?.what === "credits" && <CreditsDialog account={accounts?.find((a) => a.uid === doing.account.uid) ?? doing.account} admin={admin} changed={load} gone={gone} onClose={close} />}
    {doing?.what === "given" && <GivenDialog {...doing} empty={accounts?.find((a) => a.uid === doing.given.account.uid)?.credits?.balance === 0} onClose={close} />}
  </section>;
}

/** Ouvrir l'espace d'un compte. Sert aussi à le rouvrir, une fois les 15 minutes passées. */
export function VisitDialog({ uid, name, ...rest }: { uid: string; name: string; admin: string; onClose: () => void; gone: () => unknown; done: () => unknown }) {
  return <Guarded {...rest} title="Voir l'espace" action="Voir l'espace" unsure={() => {}}
    text={<>Tu verras les projets, les images et les personnages de <b>{name}</b> pendant 15 minutes, sans rien pouvoir changer. Cette ouverture est notée.</>}
    send={(password) => call("POST", `accounts/${uid}/space`, { password }, 30_000)} />;
}

/** L'état se lit : la couleur ne fait que l'appuyer. */
function State({ account: a }: { account: Managed }) {
  const temporary = !a.password_expires ? "" : a.password_expired ? `Mot de passe provisoire expiré le ${until(a.password_expires)}` : `Mot de passe provisoire jusqu'au ${until(a.password_expires)}`;
  return <small className={cx("account-state", a.disabled ? "off" : a.password_expired ? "late" : a.must_change_password ? "" : "fine")}>
    {[a.disabled ? "Désactivé" : !temporary && "Actif", temporary].filter(Boolean).join(" · ")}</small>;
}

/** Le mot de passe provisoire, montré une fois. La boîte ne se ferme que copiée, ou par son bouton.
 *  Il est écrit dans la page sans passer par React, qui garderait une copie du texte, et il est effacé à la fermeture. */
function GivenDialog({ fresh, given, empty, onClose }: { fresh: boolean; given: Given; /** aucun crédit de base */ empty: boolean; onClose: () => void }) {
  const [copied, setCopied] = useState<boolean>(); // false : refusé par le navigateur
  const [held, setHeld] = useState(false);
  const code = useRef<HTMLElement>(null);
  const { account } = given;
  useLayoutEffect(() => { code.current!.textContent = given.temporary_password; }, [given]);
  const leave = () => { given.temporary_password = ""; code.current!.textContent = ""; onClose(); };
  const copy = async () => {
    try { await navigator.clipboard.writeText(given.temporary_password); setCopied(true); setHeld(false); } catch {
      setCopied(false);
      getSelection()?.selectAllChildren(code.current!);
    }
  };
  return <Dialog title={fresh ? "Compte créé" : "Nouveau mot de passe"} firm onClose={() => copied ? leave() : setHeld(true)}>
    <p className="muted">Donne l'identifiant et ce mot de passe à la personne, de la main à la main. Elle choisira le sien à la première connexion{!fresh ? "" : empty ? ". Pour qu'elle puisse créer, recharge d'abord son compte" : ", puis pourra créer : ses crédits de base sont déjà sur son compte"}.</p>
    <dl className="given"><dt>Identifiant</dt><dd>{account.username}</dd>
      <dt>Mot de passe provisoire</dt><dd><code ref={code} className="command" />
        <button type="button" className="button" data-autofocus onClick={copy}>{copied ? <Check size={16} aria-hidden /> : <Copy size={16} aria-hidden />}{copied ? "Copié" : "Copier"}</button></dd></dl>
    <p className="given-status" role="status">{copied === true ? "Mot de passe copié." : copied === false ? "Le navigateur refuse la copie. Le mot de passe est sélectionné : copie-le toi-même, ou note-le." : ""}</p>
    <p className="given-warning"><TriangleAlert size={16} aria-hidden /><span>Il ne sera plus jamais affiché. Il est valable 7 jours{account.password_expires ? `, jusqu'au ${until(account.password_expires)}` : ""}.</span></p>
    <p className="form-error" role="alert">{held && "Note ou copie d'abord le mot de passe, puis ferme avec le bouton."}</p>
    <footer><button type="button" className="button primary" onClick={leave}>C'est noté, fermer</button></footer>
  </Dialog>;
}
