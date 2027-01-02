/** Réserve disque du serveur (AF-44) : ce que la page en dit, et l'arrêt avant un lancement. Le serveur reste seul juge. */
import { HardDrive, X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { call, decimal1, weight, type Disk } from "./api";
import { listen } from "./films";
import { usePath } from "./router";
import { useStore } from "./store";
import { cx } from "./components/ui";

interface Shelf { disk?: Disk; refresh: () => Promise<Disk | undefined>; clear: () => Promise<boolean> }
const Context = createContext<Shelf>({ refresh: async () => undefined, clear: async () => true });
export const useDisk = () => useContext(Context);

export function DiskProvider({ children }: { children: ReactNode }) {
  const { canRender, notify } = useStore();
  const [disk, setDisk] = useState<Disk>();
  const serial = useRef(0);
  const refresh = useCallback(async () => {
    const mine = ++serial.current;
    try { const now = await call<Disk>("GET", "disk", undefined, 10_000); if (mine === serial.current) setDisk(now); return now; }
    catch { return undefined; } // injoignable : l'écran le dit déjà, et le serveur vérifie au lancement
  }, []);
  useEffect(() => {
    if (!canRender) return;
    refresh();
    const timer = setInterval(() => { if (!document.hidden) refresh(); }, 60_000);
    const back = () => { if (!document.hidden) refresh(); };
    document.addEventListener("visibilitychange", back);
    const stop = listen({ reconnected: refresh, disk: refresh }); // « disk » : un lancement vient d'être refusé
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange", back); stop(); };
  }, [canRender, refresh]);
  const level = disk?.level;
  /** Avant de lancer. Pleine : on redemande, de la place a pu se libérer depuis. Faux : c'est dit, rien n'est envoyé. */
  const clear = useCallback(async () => {
    if (level !== "full") return true;
    const now = await refresh();
    if (now?.level !== "full") return true;
    notify("Rien n'est lancé : plus assez de place sur le serveur.", true); // le bandeau dit quoi faire
    return false;
  }, [level, refresh, notify]);
  const value = useMemo(() => ({ disk, refresh, clear }), [disk, refresh, clear]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

/** L'âge du relevé, pour l'administrateur. */
const aged = (s: number | null | undefined) => s == null ? "Aucun relevé lisible." : `Relevé il y a ${s < 90 ? "une minute" : s < 5400 ? `${Math.round(s / 60)} min` : s < 129_600 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86_400)} jours`}.`;

/** Pour l'administrateur, à 88 % : sans cela, on supprime et le chiffre ne semble pas bouger. */
const LATER = "La place supprimée ne revient qu'après le nettoyage de l'hôte, chaque heure.";

/** Bandeau court, sur les écrans qui lancent des calculs. Un avertissement se ferme ; un refus reste. */
export function DiskNotice() {
  const { admin } = useStore();
  const { disk } = useDisk();
  const path = usePath();
  const [hidden, setHidden] = useState("");
  const kind = disk ? `${disk.level} ${disk.reliable}` : "";
  useEffect(() => { setHidden((h) => h === kind ? h : ""); }, [kind]); // l'état a changé : à redire
  if (!disk?.message || disk.level !== "full" && hidden === kind || !["/generer", "/films", "/agrandir", "/voix"].some((p) => path === p || path.startsWith(`${p}/`))) return null;
  const full = disk.level === "full";
  return <div className={cx("notice disk-notice", full && "full")} role={full ? "alert" : "status"}><HardDrive size={16} aria-hidden />
    <span>{disk.message}{admin && <small>{disk.percent != null && ` ${decimal1(disk.percent)}\u00a0% remplis.`} {aged(disk.age_s)}{full && ` ${LATER}`}</small>}</span>
    {!full && <button type="button" className="icon-button small" aria-label="Fermer l'alerte" onClick={() => setHidden(kind)}><X size={14} /></button>}</div>;
}

/** Près du bouton qui lance, quand plus rien n'est accepté. */
export function DiskFull() {
  return useDisk().disk?.level === "full" ? <p className="lacks" role="status"><HardDrive size={13} aria-hidden /><span>Plus assez de place sur le serveur : rien de nouveau ne peut partir pour l'instant.</span></p> : null;
}

/** Administration : le détail, en chiffres. */
export function DiskCard() {
  const { disk, refresh } = useDisk();
  useEffect(() => { refresh(); }, [refresh]);
  const size = disk?.size_bytes, used = disk?.percent ?? 0;
  return <section className="card" aria-labelledby="disk-title"><h2 id="disk-title">Réserve disque du serveur</h2>
    {!disk ? <p className="muted">Lecture en cours…</p> : <div className={cx("gauge disk-gauge", disk.level !== "ok" && "near", disk.level === "full" && "full")}>
      {disk.reliable && disk.percent != null ? <><p><b>{decimal1(used)} %</b> remplis{size ? ` sur ${weight(size)}` : ""}</p>
        <div className="progress" role="meter" aria-label="Réserve disque du serveur" aria-valuemin={0} aria-valuemax={100} aria-valuenow={used} aria-valuetext={`${decimal1(used)} %`}><i style={{ width: `${Math.min(100, used)}%` }} /></div></>
        : <p><b>Remplissage inconnu</b></p>}
      <small>{[disk.reliable && disk.data_percent != null && `Données ${decimal1(disk.data_percent)} %, index ${decimal1(disk.meta_percent ?? 0)} %.`, disk.pending_bytes ? `Encore ${weight(disk.pending_bytes)} à écrire pour ce qui est déjà accepté.` : "", aged(disk.age_s)].filter(Boolean).join(" ")}</small>
      {disk.message && <small role="status">{disk.message}{disk.level === "full" && ` ${LATER}`}</small>}</div>}
    <p className="muted">Avertissement à 80 %. À 88 %, plus aucun calcul ni dépôt n'est accepté.</p></section>;
}
