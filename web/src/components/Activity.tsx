/** L'activité des comptes, pour l'administrateur : une phrase par action, la plus récente d'abord. Jamais un titre ni un texte de quelqu'un. */
import { Coins, Eye, History, Infinity as Endless, KeyRound, LoaderCircle, Tag, Trash2, Undo2, UserRoundCheck, UserRoundPlus, UserRoundX, type LucideIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { call, events, many, type Activity, type Price, type Who } from "../api";
import { credits, PRICES } from "./Credits";
import { Failure } from "./ui";

const PAGE = 20;
type Page = { items: Activity[]; next: string | null };
const ITEMS: Record<Price, [one: string, more: string]> = {
  image: ["image", "images"], video: ["vidéo de plan", "vidéos de plan"], writing: ["réécriture", "réécritures"], upscale: ["agrandissement en 1080p", "agrandissements en 1080p"],
  upscale_1440: ["agrandissement en 1440p", "agrandissements en 1440p"], upscale_4k: ["agrandissement en 4K", "agrandissements en 4K"],
  film_short: ["film court", "films courts"], film_normal: ["film normal", "films normaux"] };
const works = (item: Price | null, count: number) => item && ITEMS[item] ? many(count, ...ITEMS[item]) : many(count, "calcul");
const when = (at: number) => {
  const date = new Date(at * 1000);
  return date.toLocaleString("fr-FR", { day: "numeric", month: "short", year: date.getFullYear() === new Date().getFullYear() ? undefined : "numeric", hour: "2-digit", minute: "2-digit" });
};

/** Un lot paye image par image : ses lignes, voisines et de la même minute, n'en font qu'une. */
interface Line extends Activity { count: number }
function lines(items: Activity[]) {
  const all: Line[] = [];
  for (const a of items) {
    const last = all.at(-1);
    if (last && (a.type === "debit" || a.type === "refund") && last.type === a.type && last.item === a.item && last.account?.uid === a.account?.uid && last.at - a.at < 60) {
      last.count++; last.amount = (last.amount ?? 0) + (a.amount ?? 0);
    } else all.push({ ...a, count: 1 });
  }
  return all;
}

function told(a: Line): { icon: LucideIcon; text: ReactNode; more?: string } {
  const who = <Name who={a.account} plain={a.type === "account_deleted"} />, amount = Math.abs(a.amount ?? 0), balance = a.balance === null ? "" : `solde : ${credits(a.balance)}`;
  switch (a.type) {
    case "account_created": return { icon: UserRoundPlus, text: <>Compte {who} créé</> };
    case "password_reset": return { icon: KeyRound, text: <>Nouveau mot de passe provisoire pour {who}</> };
    case "account_disabled": return { icon: UserRoundX, text: <>Compte {who} désactivé</> };
    case "account_enabled": return { icon: UserRoundCheck, text: <>Compte {who} réactivé</> };
    case "account_deleted": return { icon: Trash2, text: <>Compte {who} supprimé</> };
    case "space_opened": return { icon: Eye, text: <>Espace de {who} ouvert en lecture seule</> };
    case "credits_base": return { icon: Coins, text: <>{who} a reçu {credits(amount)} de base</> };
    case "credits_set": return { icon: Coins, text: <>Solde de {who} fixé à {credits(a.balance ?? 0)}</> };
    case "credits_added": return { icon: Coins, text: <>Recharge de {credits(amount)} pour {who}</>, more: balance };
    case "credits_unlimited": return { icon: Endless, text: <>Crédits illimités pour {who}</> };
    case "credits_limited": return { icon: Coins, text: <>Limite remise pour {who}</>, more: balance };
    case "price_changed": return { icon: Tag, text: <>Nouveau prix « {PRICES.find((p) => p.id === a.item)?.label ?? "Autre"} » : {a.value ? credits(a.value) : "gratuit"}</> };
    case "base_changed": return { icon: Tag, text: <>Nouveaux comptes : {credits(a.value ?? 0)} au départ</> };
    case "debit": return { icon: Coins, text: <>{who} a demandé {works(a.item, a.count)}</>, more: amount ? `${credits(amount)} en moins, ${balance}` : "sans rien payer" };
    case "refund": return { icon: Undo2, text: <>Remboursement pour {who} : {works(a.item, a.count)}</>, more: `${credits(amount)} en plus, ${balance}` };
    default: return { icon: History, text: a.account ? <>Autre action sur le compte {who}</> : <>Autre action</> };
  }
}
const Name = ({ who, plain }: { who: Who | null; plain?: boolean }) => !who?.username ? <>un compte supprimé</> : <><b>{who.username}</b>{who.deleted && !plain && " (supprimé)"}</>;

export function ActivityCard() {
  const [page, setPage] = useState<Page>();
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const list = useRef<HTMLUListElement>(null);
  const known = useRef<Page>(undefined), serial = useRef(0), going = useRef(false);
  const keep = (now: Page) => { known.current = now; setPage(now); setProblem(""); };
  /** Relit le début et garde la suite déjà affichée, sauf s'il manque des lignes entre les deux. */
  const load = useCallback(async () => {
    const mine = ++serial.current;
    try {
      const first = await call<Page>("GET", `activity?limit=${PAGE}`);
      if (mine !== serial.current) return;
      const before = known.current, ids = new Set(first.items.map((a) => a.id));
      if (!before || !before.items.some((a) => ids.has(a.id))) return keep(first);
      const now = new Map(first.items.flatMap((a) => a.account ? [[a.account.uid, a.account] as const] : [])); // un compte vient d'être supprimé : ses anciennes lignes aussi le disent
      const rest = before.items.filter((a) => !ids.has(a.id)).map((a) => ({ ...a, account: a.account && (now.get(a.account.uid) ?? a.account) }));
      keep(rest.length ? { items: [...first.items, ...rest], next: before.next } : first);
    } catch (error) { if (mine === serial.current) setProblem((error as Error).message); }
  }, []);
  useEffect(() => {
    load();
    let timer = 0; // la file bouge : quelqu'un a pu payer
    const later = () => { clearTimeout(timer); timer = window.setTimeout(load, 1000); };
    const back = () => { if (document.visibilityState === "visible") load(); };
    events.addEventListener("queue", later); events.addEventListener("acted", load); events.addEventListener("reconnected", load);
    document.addEventListener("visibilitychange", back);
    return () => { serial.current++; clearTimeout(timer); events.removeEventListener("queue", later); events.removeEventListener("acted", load); events.removeEventListener("reconnected", load); document.removeEventListener("visibilitychange", back); };
  }, [load]);
  const more = async () => {
    const from = known.current?.next;
    if (going.current || !from) return;
    going.current = true; setBusy(true);
    try {
      const next = await call<Page>("GET", `activity?limit=${PAGE}&after=${encodeURIComponent(from)}`);
      const now = known.current!;
      if (now.next === from) { // sinon la liste est repartie du début entre-temps
        const at = lines(now.items).length;
        flushSync(() => keep({ items: [...now.items, ...next.items], next: next.next }));
        (list.current?.children[at] as HTMLElement | undefined ?? list.current?.lastElementChild as HTMLElement | null)?.focus({ preventScroll: true });
      }
    } catch (error) { setProblem((error as Error).message); }
    going.current = false; setBusy(false);
  };

  return <section className="card activity" aria-labelledby="activity-title"><h2 id="activity-title">Activité</h2>
    {!page ? problem ? <Failure text={problem} retry={() => { setProblem(""); load(); }} />
      : <LoaderCircle size={20} className="spin" role="status" aria-label="Chargement de l'activité" />
      : <>
        <p className="form-error" role="alert">{problem && `L'activité n'est peut-être plus à jour. ${problem}`}</p>
        {!page.items.length ? <p className="muted">Rien pour l'instant. Les comptes créés, les crédits donnés et dépensés s'afficheront ici.</p>
          : <ul ref={list} className="sessions">{lines(page.items).map((a) => {
            const { icon: Icon, text, more: extra } = told(a);
            return <li key={a.id} tabIndex={-1}><Icon size={18} aria-hidden /><div><span>{text}</span>
              <small><time dateTime={new Date(a.at * 1000).toISOString()}>{when(a.at)}</time>{[extra, a.by?.username && `par ${a.by.username}`].filter(Boolean).map((t) => ` · ${t}`)}</small></div></li>;
          })}</ul>}
        {page.next && <button type="button" className="button" aria-busy={busy} onClick={more}>{busy && <LoaderCircle size={16} className="spin" aria-hidden />}Afficher la suite</button>}
      </>}
  </section>;
}
