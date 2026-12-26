/** Nettoyage automatique : réglage, liste avant confirmation, avertissement, « À garder », journal. */
import { CalendarClock, ChevronRight, CircleCheck, CircleSlash, Clapperboard, LoaderCircle, Pin, ShieldAlert, Star, Trash2, TriangleAlert, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, call, day, emit, events, plain, received, thumbUrl, weight, type Cleanup, type CleanupItem, type CleanupLog, type CleanupPreview, type Media, type Project } from "../api";
import { useStore } from "../store";
import { cx, Dialog, Failure, Segmented } from "./ui";

export const isOn = (c: Cleanup | null) => !!c && c.active && c.days !== null && !c.suspended;
const DAY = 86_400;
const several = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString("fr-FR")} ${n > 1 ? many : one}`;
/** Le serveur coupe les textes longs, parfois au milieu d'un personnage cité. */
const nameOf = (i: { title: string }) => plain(i.title).replace(/@\[([^\]]*)(\](\([^)]*)?)?$/, "$1");
/** Temps restant, en mots courts. */
export function left(at: number) {
  const days = Math.ceil((at - Date.now() / 1000) / DAY);
  return days < 1 ? "bientôt" : days === 1 ? "demain" : `dans ${days} j`;
}

/** Part dans les 7 jours : le signe et les mots changent. L'heure de marge couvre une annonce toute neuve. */
const isSoon = (m: Media, c: Cleanup | null) => !!m.delete_at && m.delete_at - Date.now() / 1000 < (c?.warning_days ?? 7) * DAY + 3600;

/** Garde ou libère des créations et des prises, par lots : le serveur en accepte 200. */
export function useKeep() {
  const { attempt, reloadProjects } = useStore();
  return (keep: boolean, ids: string[], projects: string[] = []) => attempt(async () => {
    for (let at = 0; at < Math.max(ids.length, projects.length); at += 200) {
      const done = await call<{ items: Media[]; projects: Project[] }>("POST", "cleanup/keep", { keep, ids: ids.slice(at, at + 200), projects: projects.slice(at, at + 200) });
      emit("media", received(done.items));
    }
    if (projects.length) await reloadProjects();
    return true;
  });
}

/** Sur une tuile : gardée, ou date de suppression. Un signe et des mots, jamais la couleur seule. */
export function KeepBadge({ m }: { m: Media }) {
  const { cleanup } = useStore();
  if (m.keep) return <span className="keep-badge" title="Gardée : jamais supprimée automatiquement"><Pin size={13} aria-hidden /><span>Gardée</span></span>;
  if (!m.delete_at) return null;
  const soon = isSoon(m, cleanup);
  return <span className={cx("keep-badge", soon && "soon-gone")} title={`Suppression automatique le ${day(m.delete_at)}`}>{soon ? <TriangleAlert size={13} aria-hidden /> : <CalendarClock size={13} aria-hidden />}
    <span><span className="sr-only">Suppression </span>{soon ? left(m.delete_at) : day(m.delete_at, true)}</span></span>;
}

/** Dans la liste et la vue agrandie : la date en toutes lettres, et « Garder » en un clic. */
export function KeepLine({ m }: { m: Media }) {
  const keep = useKeep();
  const { cleanup } = useStore();
  if (m.origin !== "creation" || m.status !== "done" && m.status !== "failed" || !m.keep && !isOn(cleanup)) return null;
  const soon = isSoon(m, cleanup);
  return <div className={cx("keep-line", soon && "soon-gone")}>{m.keep ? <Pin size={15} aria-hidden /> : !m.delete_at ? m.favorite ? <Star size={15} aria-hidden /> : <CircleCheck size={15} aria-hidden /> : soon ? <TriangleAlert size={15} aria-hidden /> : <CalendarClock size={15} aria-hidden />}
    <span>{m.keep ? "Gardée : jamais supprimée automatiquement" : m.delete_at ? `Suppression le ${day(m.delete_at)}` : m.favorite ? "Favori : pas de suppression automatique" : "Protégée : pas de suppression automatique"}</span>
    <button type="button" className="button small" onClick={() => keep(!m.keep, [m.id])}>{m.keep ? "Ne plus garder" : "Garder"}</button></div>;
}

/** Bloc des Réglages. */
export function CleanupSettings() {
  const { cleanup, attempt, notify } = useStore();
  const [list, setList] = useState<{ days: number; confirm: boolean }>();
  const [log, setLog] = useState(false);
  if (!cleanup) return null;
  const { days, active, suspended, error, choices } = cleanup;
  const on = isOn(cleanup);
  const put = (value: number | null, done: string) => attempt(async () => {
    try { emit("cleanup", await call<Cleanup>("PUT", "cleanup", { days: value })); notify(done); } catch (problem) {
      if (value !== null && (problem as ApiError).status === 409) setList({ days: value, confirm: true }); else throw problem; // plus court : la liste d'abord
    }
  });
  const choose = (value: number | null) => {
    if (value === days) return;
    if (value === null) return put(null, active ? "Nettoyage désactivé. Rien ne sera supprimé." : "Rien ne sera supprimé.");
    if (active && (days === null || suspended || value < days)) return setList({ days: value, confirm: true });
    return put(value, active ? `Les créations sont maintenant supprimées après ${value} jours.` : `${value} jours, choix retenu. Le nettoyage reste désactivé.`);
  };
  return <section className="cleanup" aria-labelledby="cleanup-title">
    <h3 id="cleanup-title">Nettoyage automatique</h3>
    <p className="cleanup-state" role="status">{suspended ? <ShieldAlert size={17} className="warn" aria-hidden /> : error ? <TriangleAlert size={17} className="warn" aria-hidden /> : on ? <CircleCheck size={17} className="good" aria-hidden /> : <CircleSlash size={17} aria-hidden />}
      <span><b>{suspended ? "Arrêté par prudence" : on ? `Activé : suppression après ${days} jours` : "Désactivé"}</b>
        <small>{suspended ?? (on ? cleanup.next_at ? `Prochaine suppression prévue le ${day(cleanup.next_at)}.` : "Aucune suppression dans les 7 prochains jours." : "Rien n'est supprimé sans ton accord.")}</small></span></p>
    {error && <p className="form-error" role="alert">{error}</p>}
    <Segmented label="Supprimer les créations après" value={String(days ?? "never")} onChange={(v) => { choose(v === "never" ? null : Number(v)); }}
      options={[...choices.filter((c) => c !== null).map((c) => ({ id: String(c), label: `${c} jours` })), { id: "never", label: "Jamais" }]} />
    <dl className="sizes"><dt>Place utilisée</dt><dd>{weight(cleanup.used_bytes)}</dd>
      {days !== null && <><dt>{on ? "Bientôt libéré" : "Serait libéré en premier"}</dt><dd>{weight(cleanup.freed_bytes)}</dd></>}</dl>
    <p className="muted small-text">« Favori » sert à retrouver une image, et la protège aussi. « Garder » la protège seulement, sans l'ajouter aux favoris. Tes images importées ne sont jamais supprimées.</p>
    <div className="cleanup-actions">
      {days !== null && <button type="button" className="button small" onClick={() => setList({ days, confirm: !on })}>{on ? "Voir la liste" : suspended ? "Vérifier et réactiver" : "Voir la liste et activer"}</button>}
      {active && days !== null && <button type="button" className="button small" onClick={() => choose(null)}>Désactiver</button>}
      <button type="button" className="button small" onClick={() => setLog(true)}>Journal</button></div>
    {list && <CleanupDialog {...list} onClose={() => setList(undefined)} />}
    {log && <LogDialog onClose={() => setLog(false)} />}
  </section>;
}

function Row({ item, children }: { item: CleanupItem; children: ReactNode }) {
  const { projects } = useStore();
  const [broken, setBroken] = useState(false);
  const project = projects.find((p) => p.id === item.project)?.name;
  return <li>{item.kind === "media" && !broken ? <img src={thumbUrl(item.id)} alt="" loading="lazy" onError={() => setBroken(true)} /> : <i aria-hidden>{item.kind === "takes" ? <Clapperboard size={18} /> : <Trash2 size={18} />}</i>}
    <div><b>{item.kind === "takes" ? `Prises du terminal : ${nameOf(item) || project || "sans titre"}` : nameOf(item) || "Sans titre"}</b>
      <small>{[project ?? "Projet supprimé", item.created ? `créée le ${day(item.created)}` : "date inconnue", weight(item.size)].join(" · ")}</small>{children}</div></li>;
}

/** Ce qui partirait. `confirm` : avant d'activer ou de raccourcir ; sinon, simple lecture. */
export function CleanupDialog({ days, confirm, onClose }: { days: number; confirm: boolean; onClose: () => void }) {
  const { attempt, notify, cleanup } = useStore();
  const keep = useKeep();
  const [data, setData] = useState<CleanupPreview>();
  const [problem, setProblem] = useState("");
  const [changed, setChanged] = useState(false);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState(100);
  const top = useRef<HTMLParagraphElement>(null);
  const load = useCallback(async () => {
    setProblem("");
    try { setData(await call<CleanupPreview>("GET", `cleanup/preview?days=${days}`)); } catch (error) { setProblem((error as Error).message); }
  }, [days]);
  useEffect(() => { load(); }, [load]);
  const hold = async (value: boolean, items: CleanupItem[]) => {
    setBusy(true);
    if (await keep(value, items.filter((i) => i.kind === "media").map((i) => i.id), items.filter((i) => i.kind === "takes").map((i) => i.id))) {
      if (items.length > 1) notify(`${several(items.length, "élément gardé", "éléments gardés")}.`);
      await load();
      top.current?.focus({ preventScroll: true }); // le bouton cliqué a quitté la liste
    }
    setBusy(false);
  };
  const activate = () => attempt(async () => {
    setBusy(true); setChanged(false);
    try {
      emit("cleanup", await call<Cleanup>("POST", "cleanup/confirm", { days, token: data!.token }));
      notify(`Nettoyage activé : suppression après ${days} jours.`);
      onClose();
    } catch (error) {
      const next = (error as ApiError).data?.preview as CleanupPreview | undefined;
      if ((error as ApiError).status !== 409 || !next) throw error;
      setData(next); setChanged(true); setShown(100);
      top.current?.focus();
    } finally { setBusy(false); }
  });
  const gone = data?.delete ?? [];
  return <Dialog wide title={confirm ? `Supprimer après ${days} jours ?` : "Bientôt supprimé"} onClose={onClose}>
    {problem && !data ? <Failure text={problem} retry={load} /> : !data ? <div className="cleanup-wait"><LoaderCircle size={22} className="spin" role="status" aria-label="Chargement de la liste" /></div> : <>
      {changed && <p className="changed" role="alert"><TriangleAlert size={16} aria-hidden /><span>La liste a changé entre-temps. Voici la nouvelle : relis-la, puis confirme.</span></p>}
      <p ref={top} tabIndex={-1} className="cleanup-total">{gone.length ? <><b>{several(gone.length, "élément", "éléments")}, {weight(data.freed_bytes)}</b> {confirm ? "à supprimer en premier." : "à supprimer bientôt."}</>
        : <b>{confirm ? "Rien à supprimer pour l'instant." : "Aucune suppression prévue bientôt."}</b>}
        {data.later.count > 0 && <> {several(data.later.count, `${gone.length ? "autre " : ""}création est plus récente`, `${gone.length ? "autres " : ""}créations sont plus récentes`)} et {data.later.count > 1 ? "attendront" : "attendra"} {data.later.count > 1 ? "leur" : "son"} tour.</>}</p>
      {gone.length > 0 && <><div className="list-head"><h3>À supprimer</h3><button type="button" className="button small" disabled={busy} onClick={() => hold(true, gone)}><Pin size={14} aria-hidden />Tout garder</button></div>
        <ul className="cleanup-list" tabIndex={0} aria-label="À supprimer">{gone.slice(0, shown).map((i) => <Row key={i.kind + i.id} item={i}>
          <small className="when"><CalendarClock size={12} aria-hidden /> {i.delete_at ? `Suppression le ${day(i.delete_at)}` : "Suppression sans date"}</small>
          <button type="button" className="button small" disabled={busy} aria-label={`Garder : ${nameOf(i) || "sans titre"}`} onClick={() => hold(true, [i])}>Garder</button></Row>)}
          {gone.length > shown && <li><button type="button" className="button small" onClick={() => setShown(shown + 200)}>Afficher la suite ({several(gone.length - shown, "élément")})</button></li>}</ul></>}
      <div><button type="button" className="fold" aria-expanded={open} onClick={() => setOpen(!open)}><ChevronRight size={15} aria-hidden />Ce qui est gardé ({data.kept.length.toLocaleString("fr-FR")})</button>
        {open && (data.kept.length ? <ul className="cleanup-list" tabIndex={0} aria-label="Ce qui est gardé">{data.kept.slice(0, 200).map((i) => <Row key={i.kind + i.id} item={i}><small className="when"><Pin size={12} aria-hidden /> Gardé : {i.reason}</small></Row>)}
          {data.kept.length > 200 && <li className="muted">Et {several(data.kept.length - 200, "autre")}.</li>}</ul> : <p className="muted">Aucune création n'est gardée pour l'instant.</p>)}
        <p className="muted small-text">Tes images importées restent toujours.</p></div>
      {confirm && <p className="small-text">Une création supprimée ne peut pas être récupérée. Rien ne part avant {cleanup?.warning_days ?? 7} jours : un avertissement s'affichera d'ici là, et tu peux désactiver à tout moment.</p>}
      <footer><button type="button" className="button" data-autofocus onClick={onClose}>{confirm ? "Annuler" : "Fermer"}</button>
        {confirm && <button type="button" className="button danger-solid" disabled={busy} onClick={activate}>Activer la suppression</button>}</footer></>}
  </Dialog>;
}

const STATES: Record<CleanupLog["state"], string> = { deleted: "Supprimé", refused: "Non supprimé", pending: "Suppression à finir", error: "Erreur" };
function LogDialog({ onClose }: { onClose: () => void }) {
  const [items, setItems] = useState<CleanupLog[]>();
  const [next, setNext] = useState<number | null>(null);
  const [problem, setProblem] = useState("");
  const load = useCallback(async (after?: number) => {
    setProblem("");
    try {
      const page = await call<{ items: CleanupLog[]; next: number | null }>("GET", `cleanup/log${after ? `?after=${after}` : ""}`);
      setItems((old) => after ? [...old ?? [], ...page.items] : page.items); setNext(page.next);
    } catch (error) { setProblem((error as Error).message); }
  }, []);
  useEffect(() => { load(); }, [load]);
  return <Dialog wide title="Journal des suppressions" onClose={onClose}>
    {problem && !items ? <Failure text={problem} retry={() => load()} /> : !items ? <div className="cleanup-wait"><LoaderCircle size={22} className="spin" role="status" aria-label="Chargement du journal" /></div>
      : !items.length ? <p className="muted">Aucune suppression automatique pour l'instant.</p>
        : <ul className="cleanup-list log" tabIndex={0} aria-label="Suppressions">{items.map((i) => <li key={i.seq}>
          <i aria-hidden>{i.state === "deleted" ? <Trash2 size={17} /> : <TriangleAlert size={17} className="warn" />}</i>
          <div><b>{i.kind === "takes" ? `Prises du terminal : ${nameOf(i) || "sans titre"}` : nameOf(i) || "Sans titre"}</b><small>{STATES[i.state]} le {day(i.at)} · {weight(i.size)}</small>{i.reason && <small>{i.reason}</small>}</div></li>)}
          {next && <li><button type="button" className="button small" onClick={() => load(next)}>Afficher la suite</button></li>}</ul>}
    {problem && items && <p className="form-error" role="alert">{problem}</p>}
    <footer><button type="button" className="button" data-autofocus onClick={onClose}>Fermer</button></footer>
  </Dialog>;
}

/** En tête de page : ce qui part dans les 7 jours, ou l'arrêt par prudence. Fermée, elle revient au prochain chargement. */
export function CleanupNotice() {
  const { cleanup } = useStore();
  const keep = useKeep();
  const { notify } = useStore();
  const [items, setItems] = useState<CleanupItem[]>([]);
  const [hidden, setHidden] = useState("");
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const on = isOn(cleanup), days = cleanup?.days;
  const near = on && !!cleanup!.next_at;
  useEffect(() => {
    if (!near) return setItems([]);
    let late = false, timer = 0;
    const look = () => call<CleanupPreview>("GET", `cleanup/preview?days=${days}`).then((p) => { if (!late) setItems(p.delete); }).catch(() => {});
    const later = () => { clearTimeout(timer); timer = window.setTimeout(look, 500); };
    look();
    events.addEventListener("media", later); events.addEventListener("removed", later);
    return () => { late = true; clearTimeout(timer); events.removeEventListener("media", later); events.removeEventListener("removed", later); };
  }, [near, days, cleanup]);
  if (cleanup?.suspended) return hidden === cleanup.suspended ? null : <div className="notice" role="alert"><ShieldAlert size={16} aria-hidden /><span><b>Nettoyage automatique arrêté par prudence.</b> {cleanup.suspended}</span>
    <button type="button" className="button small" onClick={() => emit("settings")}>Voir</button>
    <button type="button" className="icon-button small" aria-label="Fermer l'alerte" onClick={() => setHidden(cleanup.suspended!)}><X size={14} /></button></div>;
  const all = async () => {
    setBusy(true);
    if (await keep(true, items.filter((i) => i.kind === "media").map((i) => i.id), items.filter((i) => i.kind === "takes").map((i) => i.id))) { notify(`${several(items.length, "élément gardé", "éléments gardés")}.`); setItems([]); }
    setBusy(false);
  };
  return <>{items.length > 0 && cleanup?.next_at && hidden !== "soon" && <div className="notice" role="status"><TriangleAlert size={16} aria-hidden />
    <span>{items.length > 1 ? `${items.length.toLocaleString("fr-FR")} éléments seront supprimés automatiquement à partir du ${day(cleanup.next_at)}.` : `Un élément sera supprimé automatiquement le ${day(cleanup.next_at)}.`}</span>
    <button type="button" className="button small" onClick={() => setOpen(true)}>Voir la liste</button>
    <button type="button" className="button small" disabled={busy} onClick={all}>Tout garder</button>
    <button type="button" className="icon-button small" aria-label="Fermer l'avertissement" onClick={() => setHidden("soon")}><X size={14} /></button></div>}
    {open && <CleanupDialog days={days!} confirm={false} onClose={() => setOpen(false)} />}</>;
}
