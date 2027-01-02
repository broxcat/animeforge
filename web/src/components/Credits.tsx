/** Crédits d'un compte : solde, coût annoncé avant de lancer, et réglages de l'administrateur. Tout prix vient du serveur. */
import { Coins, Infinity as Endless, ListOrdered, LoaderCircle } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { call, emit, events, many, type ApiError, type Managed, type Plan, type Price, type Prices } from "../api";
import { useFilms } from "../films";
import { useBase, useStore } from "../store";
import { Guarded } from "./Access";
import { QueueDialog } from "./Queue";
import { cx, Dialog, Popover, Segmented } from "./ui";

const MAX = 1_000_000;
export const PRICES: { id: Price; label: string }[] = [
  { id: "image", label: "Image" }, { id: "video", label: "Vidéo d'un plan" }, { id: "writing", label: "Réécriture" },
  { id: "film_short", label: "Film court" }, { id: "film_normal", label: "Film normal" },
  { id: "upscale", label: "Agrandir, 1080p, par minute" }, { id: "upscale_1440", label: "Agrandir, 1440p, par minute" }, { id: "upscale_4k", label: "Agrandir, 4K, par minute" }];
const figure = (n: number) => n.toLocaleString("fr-FR");
export const credits = (n: number) => `${figure(n)} crédit${n > 1 ? "s" : ""}`;

/** Ce que coûte une action au compte connecté. L'administrateur et un compte illimité ne paient rien : aucun coût ne s'affiche. */
export function useCredits() {
  const { admin, canRender, studio, notify } = useStore();
  const { credits: mine, prices } = studio;
  const pays = !admin && canRender && !!mine && !mine.unlimited;
  const balance = mine?.balance ?? 0;
  const price = (key: Price, count = 1) => pays ? prices[key] * count : 0;
  /** Pourquoi une action est refusée d'avance, ou rien. La phrase est celle du serveur. */
  const lacks = (cost: number) => pays && cost > balance ? `Il te faut ${credits(cost)}, il t'en reste ${figure(balance)}. Demande une recharge à l'administrateur.` : "";
  return {
    pays, balance, price, lacks,
    /** Le coût affiché, à joindre à l'action : s'il a augmenté, le serveur refuse au lieu de prendre plus. Rien pour qui ne paie pas. */
    agree: (cost: number) => pays ? cost : undefined,
    /** Vrai si l'action peut partir. Sinon le dit, sans rien envoyer. */
    afford: (cost: number) => { const why = lacks(cost); if (why) notify(why, true); return !why; },
    /** Prises de plus pour un plan : celles déjà payées ne le sont pas deux fois. */
    takes: (p: Plan, kind: "image" | "video", count: number) => price(kind, Math.max(0, count - (p.free?.[`${kind}s`] ?? 0))),
  };
}

/** Le coût, dans le bouton qui lance ou à côté. `short` : le nombre seul à l'œil, le mot pour le lecteur d'écran. */
export function Cost({ value, short }: { value: number; short?: boolean }) {
  const { pays, lacks } = useCredits();
  if (!pays) return null;
  return <span className={cx("cost", !!lacks(value) && "lacking")} title={value ? credits(value) : "Gratuit"}><Coins size={13} aria-hidden />{!value ? "Gratuit" : short ? <>{figure(value)}<span className="sr-only"> crédit{value > 1 ? "s" : ""}</span></> : credits(value)}</span>;
}

/** Solde trop bas : la phrase, sous l'action. */
export function Lacking({ cost }: { cost: number }) {
  const why = useCredits().lacks(cost);
  return why ? <p className="lacks" role="status"><Coins size={13} aria-hidden /><span>{why}</span></p> : null;
}

/** Dans la barre latérale d'un utilisateur : son solde, les prix, et ses demandes en file. */
export function Balance() {
  const { studio } = useStore();
  const { pays, balance } = useCredits();
  const { queue } = useFilms();
  const [showing, setShowing] = useState(false);
  const { entries } = queue;
  return <><Popover side="right" className={cx("balance", pays && !balance && "empty")} label={pays ? `Mes crédits : ${figure(balance)}` : "Mes crédits : illimités"}
    button={<>{pays ? <Coins size={18} aria-hidden /> : <Endless size={18} aria-hidden />}<b>{pays ? balance < 10_000 ? figure(balance) : balance.toLocaleString("fr-FR", { notation: "compact" }) : "Illimité"}</b>{pays && <small>crédit{balance > 1 ? "s" : ""}</small>}</>}>
    {(close) => <div className="gpu-details"><h3>Mes crédits</h3>
      {pays ? <><p>Il t'en reste <b>{figure(balance)}</b>.</p>
        <dl className="price-list">{PRICES.map((p) => <div key={p.id}><dt>{p.label}</dt><dd>{credits(studio.prices[p.id])}</dd></div>)}</dl>
        <p className="muted">Pour en avoir plus, demande une recharge à l'administrateur.</p></>
        : <p className="muted">Illimités : tes créations ne coûtent rien.</p>}
      <h3>Mes demandes</h3>
      <p>{entries.length ? `${many(entries.length, "demande")} en file` : "Rien en attente"}</p>
      <button type="button" className="button small" onClick={() => { close(); setShowing(true); }}><ListOrdered size={14} aria-hidden />Voir mes demandes</button>
    </div>}
  </Popover>{showing && <QueueDialog onClose={() => setShowing(false)} />}</>;
}

/** Dans la page Compte : ce qu'il reste, suivi en direct. */
export function CreditsCard() {
  const { admin, canRender } = useStore();
  const { pays, balance } = useCredits();
  const [figureText, note] = admin ? ["Illimité", "Tu es l'administrateur : tes créations ne coûtent rien."]
    : !canRender ? ["Pas encore activé", "La création d'images et de films arrive bientôt pour ton compte. Tes images importées et tes personnages sont dans Ressources."]
    : !pays ? ["Illimité", "Tes créations ne coûtent rien."]
    : [credits(balance), balance ? "Le coût est écrit sur chaque bouton qui en dépense." : "Pour continuer à créer, demande une recharge à l'administrateur."];
  return <section className="card" aria-labelledby="credits-title"><h2 id="credits-title">Crédits restants</h2>
    <p className={cx("credits-left", pays && !balance && "empty")} role="status">{admin || canRender && !pays ? <Endless size={20} aria-hidden /> : <Coins size={20} aria-hidden />}<b>{figureText}</b></p>
    <p className="muted">{note}</p></section>;
}

/* Administrateur */

export const creditsOf = (a: Managed) => !a.credits ? "Pas encore activé" : a.credits.unlimited ? "Illimité" : credits(a.credits.balance);
const digits = (text: string) => text.replace(/\D/g, "").slice(0, 7);

/** Crédits d'un compte : fixer, recharger, illimité, limité. `changed` relit la liste. Seul l'illimité demande le mot de passe de l'administrateur. */
export function CreditsDialog({ account: a, admin, changed, gone, onClose }: { account: Managed; admin: string; changed: () => Promise<void>; gone: () => unknown; onClose: () => void }) {
  const { notify } = useBase();
  const now = a.credits;
  const [mode, setMode] = useState<"add" | "set">(now ? "add" : "set");
  const [text, setText] = useState("");
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const request = useRef(crypto.randomUUID()); // gardé d'un envoi à l'autre : une recharge renvoyée après une panne ne compte qu'une fois
  const amount = Number(text);
  const send = async (action: "set" | "add" | "limited") => {
    if (busy) return;
    setBusy(true); setError("");
    try {
      const after = await call<{ balance: number; unlimited: boolean }>("PUT", `accounts/${a.uid}/credits`, { action, ...((action === "add" || action === "set") && { amount }), ...(action === "add" && { request: request.current }) });
      await changed();
      notify(`${a.username} : ${credits(after.balance)}.${now ? "" : " Son compte peut maintenant créer."}`);
      return onClose();
    } catch (problem) {
      const { status, message } = problem as ApiError;
      if (status === 404) return gone();
      if (status === 409) { // la première est passée, avec un autre nombre
        request.current = crypto.randomUUID();
        await changed();
        setError("Ta recharge précédente a bien été faite, avec un autre nombre. Le solde affiché en tient compte : vérifie-le avant d'en refaire une.");
      } else if (status !== 401) setError(status === 0 && action === "add" ? `${message} Renvoyer la même recharge ne la comptera qu'une fois.` : message);
      if (status === 0) await changed();
    }
    setBusy(false);
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!text) return setError("Écris un nombre de crédits.");
    if (amount > MAX) return setError(`${figure(MAX)} crédits au plus.`);
    if (mode === "add" && !amount) return setError("Écris au moins 1.");
    send(mode);
  };
  const problem = <p className="form-error" role="alert">{error}</p>;
  // Réponse perdue mais demande passée : la relecture montre « Illimité », et la boîte aussi.
  if (asking && !now?.unlimited) return <Guarded key="ask" title={`Rendre ${a.username} illimité ?`} action="Rendre illimité" admin={admin} gone={gone} unsure={changed} onClose={onClose} back={() => setAsking(false)}
    text={<>Ses créations ne coûteront plus rien, films compris. {now ? "Son solde est gardé" : "Son compte pourra créer"}. Tu pourras remettre la limite à tout moment.</>}
    send={(password) => call("PUT", `accounts/${a.uid}/credits`, { action: "unlimited", password }, 30_000)}
    done={() => { onClose(); notify(`${a.username} : crédits illimités.${now ? "" : " Son compte peut maintenant créer."}`); return changed(); }} />;
  return <Dialog key="form" title={`Crédits de ${a.username}`} firm onClose={onClose}>
    {now?.unlimited ? <>
      <p><b>Illimité.</b> <span className="muted">Ses créations ne coûtent rien. Son solde est gardé : {credits(now.balance)}.</span></p>{problem}
      <footer><button type="button" className="button" data-autofocus onClick={onClose}>Fermer</button>
        <button type="button" className="button primary" disabled={busy} onClick={() => send("limited")}>{busy && <LoaderCircle size={16} className="spin" aria-hidden />}Remettre la limite</button></footer></>
      : <>
        <p>{now ? <>Solde : <b>{credits(now.balance)}</b></> : <><b>Pas encore activé.</b> <span className="muted">Ce compte date d'avant les crédits. Régler ses crédits une première fois, même à 0, lui ouvre Générer et Films.</span></>}</p>
        <form onSubmit={submit} noValidate>
          {now && <Segmented label="Action" value={mode} onChange={(m) => { setMode(m); setError(""); }} options={[{ id: "add", label: "Recharger" }, { id: "set", label: "Fixer le solde" }]} />}
          <label className="field">{mode === "add" ? "Crédits à ajouter" : "Nouveau solde"}
            <input inputMode="numeric" autoComplete="off" data-autofocus value={text} aria-invalid={!!error || undefined} onChange={(e) => { setText(digits(e.target.value)); setError(""); }} />
            {now && mode === "add" && text && amount <= MAX && !error && <small>Nouveau solde : {credits(now.balance + amount)}</small>}</label>
          {problem}
          <footer className="credits-actions"><button type="button" className="button" onClick={() => { setAsking(true); setError(""); }}><Endless size={16} aria-hidden />Rendre illimité</button>
            <button className="button primary" disabled={busy}>{busy && <LoaderCircle size={16} className="spin" aria-hidden />}{mode === "add" ? "Recharger" : now ? "Fixer le solde" : "Activer"}</button></footer>
        </form></>}
  </Dialog>;
}

/** Ce que reçoit un compte à sa création. Lu à l'ouverture : seul l'administrateur le change. */
function useBaseCredits() {
  const [amount, setAmount] = useState<number>();
  const [problem, setProblem] = useState("");
  const load = useCallback(async () => {
    setProblem("");
    try { setAmount((await call<{ amount: number }>("GET", "credits/base")).amount); } catch (error) { setProblem((error as Error).message); }
  }, []);
  useEffect(() => {
    load();
    events.addEventListener("reconnected", load);
    return () => events.removeEventListener("reconnected", load);
  }, [load]);
  return { amount, setAmount, problem, load };
}

/** Dans la boîte « Créer un compte ». Nombre inconnu : la phrase reste vraie sans lui. */
export function BaseNote() {
  const { amount } = useBaseCredits();
  return amount === 0 ? <>Le compte n'aura aucun crédit au départ : recharge-le pour qu'il puisse créer.</>
    : <>Le compte recevra {amount === undefined ? "les crédits de base" : <b>{credits(amount)}</b>}, et pourra créer dès que la personne aura choisi son mot de passe.</>;
}

export function BaseCard() {
  const { notify } = useBase();
  const { amount, setAmount, problem, load } = useBaseCredits();
  const [text, setText] = useState<string>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const changed = amount !== undefined && text !== undefined && text !== String(amount);
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (busy || !changed) return;
    if (!text) return setError("Écris un nombre de crédits. 0 : aucun.");
    if (Number(text) > MAX) return setError(`${figure(MAX)} crédits au plus.`);
    setBusy(true); setError("");
    try {
      const now = (await call<{ amount: number }>("PUT", "credits/base", { amount: Number(text) })).amount;
      setAmount(now); setText(undefined); notify(`Prochains comptes : ${credits(now)} au départ.`);
    } catch (wrong) { if ((wrong as ApiError).status !== 401) setError((wrong as Error).message); }
    setBusy(false);
  };
  return <section className="card base-credits" aria-labelledby="base-title"><h2 id="base-title">Crédits de base</h2>
    <p className="muted">Chaque compte que tu crées les reçoit. Les comptes déjà créés ne changent pas.</p>
    <form onSubmit={save} noValidate>
      <label className="field">Crédits d'un nouveau compte
        <input inputMode="numeric" autoComplete="off" disabled={amount === undefined} value={text ?? amount ?? ""} aria-invalid={!!error || undefined} onChange={(e) => { setText(digits(e.target.value)); setError(""); }} /></label>
      <p className="form-error" role="alert">{error || problem}</p>
      {problem && amount === undefined ? <button type="button" className="button" onClick={load}>Réessayer</button>
        : <button className="button primary" disabled={busy || !changed}>{busy && <LoaderCircle size={16} className="spin" aria-hidden />}Enregistrer</button>}
    </form></section>;
}

/** Les prix, communs à tous les comptes. Seuls ceux qui changent sont envoyés. */
export function PriceCard() {
  const { studio, notify } = useStore();
  const [draft, setDraft] = useState<Partial<Record<Price, string>>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const changed = PRICES.filter((p) => draft[p.id] !== undefined && draft[p.id] !== String(studio.prices[p.id]));
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (busy || !changed.length) return;
    if (changed.some((p) => !draft[p.id])) return setError("Écris un nombre pour chaque prix. 0 : gratuit.");
    if (changed.some((p) => Number(draft[p.id]) > MAX)) return setError(`${figure(MAX)} crédits au plus.`);
    setBusy(true); setError("");
    try {
      const prices = await call<Prices>("PUT", "credits/prices", Object.fromEntries(changed.map((p) => [p.id, Number(draft[p.id])])));
      emit("credits", { prices }); setDraft({}); notify("Prix enregistrés.");
    } catch (problem) { if ((problem as ApiError).status !== 401) setError((problem as Error).message); }
    setBusy(false);
  };
  return <section className="card prices" aria-labelledby="prices-title"><h2 id="prices-title">Prix, en crédits</h2>
    <p className="muted">Les mêmes pour tous les comptes. Un changement vaut pour les prochaines demandes. Toi, tu ne paies rien.</p>
    <form onSubmit={save} noValidate>
      <div className="price-fields">{PRICES.map((p) => <label key={p.id} className="field">{p.label}
        <input inputMode="numeric" autoComplete="off" value={draft[p.id] ?? String(studio.prices[p.id])} onChange={(e) => { setDraft({ ...draft, [p.id]: digits(e.target.value) }); setError(""); }} /></label>)}</div>
      <p className="muted small-text">Agrandir se paie par minute de vidéo commencée, quel que soit le modèle.</p>
      <p className="form-error" role="alert">{error}</p>
      <button className="button primary" disabled={busy || !changed.length}>{busy && <LoaderCircle size={16} className="spin" aria-hidden />}Enregistrer les prix</button>
    </form></section>;
}
