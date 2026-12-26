import { Bell, CircleCheck, CircleUserRound, Cpu, Ellipsis, Folder, House, LogOut, Settings, TriangleAlert, WandSparkles, Workflow } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { go as size, seconds, thumbUrl, titleOf, type Media } from "../api";
import { go, usePath, type Path } from "../router";
import { events } from "../api";
import { CleanupSettings } from "./Cleanup";
import { useMedia, useSaved, useStore } from "../store";
import { cx, Dialog, Menu, Popover, Segmented } from "./ui";

const PAGES: { path: Path; label: string; icon: typeof House }[] = [
  { path: "/", label: "Accueil", icon: House }, { path: "/generer", label: "Générer", icon: WandSparkles },
  { path: "/canvas", label: "Canvas", icon: Workflow }, { path: "/ressources", label: "Ressources", icon: Folder },
];

export function Sidebar() {
  const path = usePath();
  const { signOut, certificate, cleanup } = useStore();
  const [settings, setSettings] = useState(false);
  useEffect(() => { // « Voir », depuis l'alerte du nettoyage
    const open = () => setSettings(true);
    events.addEventListener("settings", open);
    return () => events.removeEventListener("settings", open);
  }, []);
  return <nav className="sidebar" aria-label="Navigation">
    <a href="/" className="logo" aria-label="AnimeForge, accueil" onClick={(e) => { e.preventDefault(); go("/"); }}><img src="/logo.svg" alt="" width={30} height={30} /></a>
    <div className="nav">{PAGES.map((p) => <a key={p.path} href={p.path} className="nav-item" aria-current={path === p.path ? "page" : undefined}
      onClick={(e) => { if (e.ctrlKey || e.metaKey) return; e.preventDefault(); go(p.path); }}>
      <p.icon size={21} strokeWidth={1.8} aria-hidden /><span>{p.label}</span></a>)}</div>
    <div className="nav-bottom">
      <Notifications />
      <GpuState />
      <Popover side="right" className={cx("nav-icon", path === "/compte" && "current")} label={certificate?.error ? "Compte, réglages et déconnexion. Certificat à vérifier" : "Compte, réglages et déconnexion"} width="sm"
        button={<><Ellipsis size={20} aria-hidden />{certificate?.error && <i className="dot" />}</>}>
        {(close) => <Menu label="Compte, réglages et déconnexion" close={close} items={[
          { id: "account", label: "Compte", icon: CircleUserRound, note: certificate?.error ? "Certificat à vérifier" : undefined, run: () => go("/compte") },
          { id: "settings", label: "Réglages", icon: Settings, note: cleanup?.suspended ? "Nettoyage arrêté par prudence" : undefined, run: () => setSettings(true) },
          { id: "out", label: "Se déconnecter", icon: LogOut, run: signOut }]} />}
      </Popover>
    </div>
    {settings && <SettingsDialog onClose={() => setSettings(false)} />}
  </nav>;
}

function Notifications() {
  const { setProject } = useStore();
  const { items } = useMedia({ origin: "creation", limit: 40 });
  const [seen, setSeen] = useSaved("seen", 0);
  // Une notification par demande entièrement terminée.
  const groups = useMemo(() => {
    const all = new Map<string, Media[]>();
    for (const m of items) all.set(m.batch, [...(all.get(m.batch) ?? []), m]);
    return [...all.values()].filter((g) => g.every((m) => m.finished && (m.status === "done" || m.status === "failed")))
      .map((g) => ({ first: g.find((m) => m.status === "done") ?? g[0], count: g.length, failed: g.filter((m) => m.status === "failed"), at: Math.max(...g.map((m) => m.finished!)) }))
      .sort((a, b) => b.at - a.at).slice(0, 12);
  }, [items]);
  const fresh = groups.filter((g) => g.at > seen).length;
  return <Popover side="right" className="nav-icon" label={fresh ? `Notifications, ${fresh} nouvelles` : "Notifications"} width="lg"
    button={<><Bell size={20} aria-hidden />{fresh > 0 && <b className="badge">{fresh}</b>}</>}>
    {(close) => <Seen mark={() => setSeen(groups[0]?.at ?? seen)}>
      <h3>Notifications</h3>
      {!groups.length && <p className="muted">Rien pour l'instant. Tes créations terminées s'afficheront ici.</p>}
      {groups.map((g) => <button key={g.first.batch} type="button" className="menu-item" onClick={() => { close(); setProject(g.first.project); go("/generer"); }}>
        {g.first.status === "done" ? <img className="portrait" src={thumbUrl(g.first.id)} alt="" /> : <TriangleAlert size={18} className="bad" aria-hidden />}
        <span className="menu-text">{g.failed.length ? `${g.failed.length} création${g.failed.length > 1 ? "s" : ""} en échec` : g.count > 1 ? `${g.count} images prêtes` : "Image prête"}
          <small>{g.failed[0]?.error ?? titleOf(g.first)}</small></span>
        {!g.failed.length && <CircleCheck size={15} className="good" aria-hidden />}</button>)}
    </Seen>}
  </Popover>;
}
/** Ouvrir le panneau marque tout comme lu. */
function Seen({ mark, children }: { mark: () => void; children: React.ReactNode }) {
  useEffect(mark, []); // eslint-disable-line
  return <div className="notifications">{children}</div>;
}

export function gpuLabel(gpu: { working: boolean; external: boolean; short: boolean }) {
  if (gpu.working) return "Calcul";
  return gpu.external || gpu.short ? "Occupée" : "Libre";
}

function GpuState() {
  const { gpu, studio } = useStore();
  const label = gpu.used === null ? "Absente" : gpuLabel(gpu);
  const part = gpu.used !== null && gpu.total ? Math.min(1, gpu.used / gpu.total) : 0;
  const model = studio.models.find((m) => m.available)!;
  return <Popover side="right" className={cx("gpu", gpu.working && "busy")}
    label={`Carte graphique : ${label}${gpu.used === null ? "" : `, ${size(gpu.used)} utilisés`}`}
    button={<><svg viewBox="0 0 36 36" aria-hidden><circle cx="18" cy="18" r="15.5" /><circle cx="18" cy="18" r="15.5" pathLength={100} strokeDasharray={`${part * 100} 100`} /></svg>
      <Cpu size={15} aria-hidden /><span>{gpu.used === null ? "–" : size(gpu.used)}</span><small>{label}</small></>}>
    {() => <div className="gpu-details"><h3>Carte graphique</h3>
      {gpu.used === null ? <p className="muted">La carte ne répond pas. Redémarre le container.</p> : <>
        <div className="progress"><i style={{ width: `${part * 100}%` }} /></div>
        <p><b>{size(gpu.used)}</b> utilisés sur {size(gpu.total!)}</p>
        <p className="muted">{gpu.working ? "Une création est en cours." : gpu.external ? "Un rendu lancé dans le terminal utilise la carte."
          : gpu.short ? "Un autre programme occupe la carte. Éteins le container Ollama avant de lancer une création."
          : gpu.loaded ? `${model.name} est prêt. Il est déchargé après 5 minutes sans demande.` : `Aucun modèle chargé. La prochaine création prendra environ ${seconds(model.load_seconds ?? 0)} de plus.`}</p></>}
    </div>}
  </Popover>;
}

function SettingsDialog({ onClose }: { onClose: () => void }) {
  const { display, setDisplay } = useStore();
  return <Dialog title="Réglages" onClose={onClose}>
    <h3>Vue de la page Générer</h3>
    <Segmented label="Vue" value={display.view} options={[{ id: "grid", label: "Grille" }, { id: "list", label: "Liste" }]} onChange={(view) => setDisplay({ view })} />
    <DisplayOptions />
    <CleanupSettings />
  </Dialog>;
}

export function DisplayOptions() {
  const { display, setDisplay } = useStore();
  return <>
    <h3>Taille des images</h3>
    <Segmented label="Taille des images" value={display.size} options={[{ id: "small", label: "Petites" }, { id: "medium", label: "Moyennes" }, { id: "large", label: "Grandes" }]} onChange={(s) => setDisplay({ size: s })} />
    <h3>Cadrage</h3>
    <Segmented label="Cadrage" value={display.fit} options={[{ id: "cover", label: "Rempli" }, { id: "contain", label: "Image entière" }]} onChange={(fit) => setDisplay({ fit })} />
    <h3>Ordre</h3>
    <Segmented label="Ordre" value={display.sort} options={[{ id: "new", label: "Récentes d'abord" }, { id: "old", label: "Anciennes d'abord" }]} onChange={(sort) => setDisplay({ sort })} />
  </>;
}
