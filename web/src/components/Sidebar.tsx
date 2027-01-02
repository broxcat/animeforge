import { AudioLines, Bell, CircleCheck, Clapperboard, Eye, ListOrdered, CircleUserRound, Cpu, Ellipsis, Folder, House, LogOut, ImageUpscale, UserRound, Settings, ShieldUser, TriangleAlert, WandSparkles, Workflow } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { go as size, many, seconds, takeThumb, thumbUrl, titleOf, type Media } from "../api";
import { go, usePath, type Path } from "../router";
import { events } from "../api";
import { CleanupSettings } from "./Cleanup";
import { Balance } from "./Credits";
import { label as filmLabel, nameOf, useFilms } from "../films";
import { useBelow, useMedia, useSaved, useStore } from "../store";
import { QueueDialog } from "./Queue";
import { pending, useUploads } from "../uploads";
import { useUpscales } from "../upscales";
import { Confirm, cx, Dialog, Menu, Popover, Segmented, Soon } from "./ui";

const PAGES: { path: Path; label: string; icon: typeof House }[] = [
  { path: "/", label: "Accueil", icon: House }, { path: "/generer", label: "Générer", icon: WandSparkles },
  { path: "/films", label: "Films", icon: Clapperboard },
  { path: "/agrandir", label: "Agrandir", icon: ImageUpscale },
  { path: "/voix", label: "Voix", icon: AudioLines },
  { path: "/canvas", label: "Canvas", icon: Workflow }, { path: "/ressources", label: "Ressources", icon: Folder },
];
/** Un utilisateur qui peut créer a les mêmes, sans Canvas. Avant : ce qui marche, puis ce qui arrive. */
const USER_PAGES: typeof PAGES = [{ path: "/ressources", label: "Ressources", icon: Folder }, { path: "/compte", label: "Compte", icon: UserRound }];
const USER_SOON = [{ label: "Générer", icon: WandSparkles }, { label: "Films", icon: Clapperboard }];

export function Sidebar() {
  const path = usePath();
  const { admin, canRender, signOut, certificate, cleanup } = useStore();
  const [settings, setSettings] = useState(false);
  const [leaving, setLeaving] = useState(false); // se déconnecter pendant un envoi
  const sending = useUploads().filter(pending).length;
  const phone = useBelow(760); // quatre entrées au plus sur téléphone : Agrandir, Voix et Canvas sont dans le menu
  useEffect(() => { // « Voir », depuis l'alerte du nettoyage
    const open = () => setSettings(true);
    events.addEventListener("settings", open);
    return () => events.removeEventListener("settings", open);
  }, []);
  const home = canRender ? "/" : "/ressources", menu = canRender ? "Compte, réglages et déconnexion" : "Réglages et déconnexion";
  return <nav className="sidebar" aria-label="Navigation">
    <a href={home} className="logo" aria-label="AnimeForge, accueil" onClick={(e) => { e.preventDefault(); go(home); }}><img src="/logo.svg" alt="" width={30} height={30} /></a>
    <div className="nav">{(canRender ? PAGES : USER_PAGES).filter((p) => p.path === "/agrandir" ? !phone : p.path !== "/canvas" && p.path !== "/voix" || admin && !phone).map((p) => <a key={p.path} href={p.path} className="nav-item" aria-current={path === p.path || ["/films", "/voix", "/agrandir"].includes(p.path) && path.startsWith(`${p.path}/`) ? "page" : undefined}
      onClick={(e) => { if (e.ctrlKey || e.metaKey) return; e.preventDefault(); go(p.path); }}>
      <p.icon size={21} strokeWidth={1.8} aria-hidden /><span>{p.label}</span></a>)}
      {!canRender && USER_SOON.map((p) => <div key={p.label} className="nav-item off"><p.icon size={21} strokeWidth={1.8} aria-hidden /><span>{p.label}</span><Soon text="Bientôt" /></div>)}</div>
    <div className="nav-bottom">
      {canRender && <><Notifications />{admin ? <GpuState /> : <Balance />}</>}
      <Popover side="right" className={cx("nav-icon", (canRender && path === "/compte" || path === "/administration" || phone && (path.startsWith("/voix") || path.startsWith("/agrandir"))) && "current")} label={certificate?.error ? `${menu}. Certificat à vérifier` : menu} width="sm"
        button={<><Ellipsis size={20} aria-hidden />{certificate?.error && <i className="dot" />}</>}>
        {(close) => <Menu label={menu} close={close} items={[
          canRender && phone && { id: "upscale", label: "Agrandir", icon: ImageUpscale, run: () => go("/agrandir") },
          admin && phone && { id: "voices", label: "Voix", icon: AudioLines, run: () => go("/voix") },
          canRender && { id: "account", label: "Compte", icon: CircleUserRound, run: () => go("/compte") },
          admin && { id: "admin", label: "Administration", icon: ShieldUser, note: certificate?.error ? "Certificat à vérifier" : undefined, run: () => go("/administration") },
          { id: "settings", label: "Réglages", icon: Settings, note: cleanup?.suspended ? "Nettoyage arrêté par prudence" : undefined, run: () => setSettings(true) },
          admin && phone && { id: "canvas", label: "Canvas", icon: Workflow, note: "À venir", run: () => go("/canvas") },
          { id: "out", label: "Se déconnecter", icon: LogOut, run: () => sending ? setLeaving(true) : signOut() }]} />}
      </Popover>
    </div>
    {leaving && <Confirm title="Se déconnecter pendant un envoi ?" action="Arrêter et se déconnecter" back="Rester" onClose={() => setLeaving(false)} onConfirm={signOut}
      text={`${sending > 1 ? `${sending} vidéos ne sont pas encore entièrement envoyées` : "Une vidéo n'est pas encore entièrement envoyée"}. Ce qui est déjà reçu reste sur le serveur : au retour, choisis à nouveau ${sending > 1 ? "les mêmes fichiers" : "le même fichier"} pour continuer.`} />}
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
  const { films } = useFilms();
  const { shelf } = useUpscales();
  const news = useMemo(() => [
    ...groups.map((g) => ({ id: g.first.batch, at: g.at, group: g, film: undefined, video: undefined })),
    ...films.filter((f) => ["waiting", "done", "blocked"].includes(f.state)).map((f) => ({ id: f.id, at: f.since ?? f.updated, group: undefined, film: f, video: undefined })),
    ...(shelf?.videos ?? []).filter((v) => v.current?.finished && (v.current.state === "done" || v.current.state === "failed")).map((v) => ({ id: v.current!.id, at: v.current!.finished!, group: undefined, film: undefined, video: v })),
  ].sort((a, b) => b.at - a.at).slice(0, 12), [groups, films, shelf]);
  const fresh = news.filter((n) => n.at > seen).length;
  return <Popover side="right" className="nav-icon" label={fresh ? `Notifications, ${fresh} nouvelles` : "Notifications"} width="lg"
    button={<><Bell size={20} aria-hidden />{fresh > 0 && <b className="badge">{fresh}</b>}</>}>
    {(close) => <Seen mark={() => setSeen(news[0]?.at ?? seen)}>
      <h3>Notifications</h3>
      {!news.length && <p className="muted">Rien pour l'instant. Tes créations et agrandissements terminés, et tes films à valider, s'afficheront ici.</p>}
      {news.map(({ id, film: f, group: g, video: v }) => v ? <button key={id} type="button" className="menu-item" onClick={() => { close(); go(`/agrandir/${v.id}`); }}>
        {v.current!.state === "failed" ? <TriangleAlert size={18} className="bad" aria-hidden /> : <i className="portrait" aria-hidden><ImageUpscale size={15} /></i>}
        <span className="menu-text">{v.current!.state === "failed" ? "Agrandissement en échec" : "Agrandissement terminé"}<small>{v.current!.state === "failed" ? v.current!.error ?? v.name : v.name}</small></span>
        {v.current!.state === "done" && <CircleCheck size={15} className="good" aria-hidden />}</button> : f ? <button key={id} type="button" className="menu-item" onClick={() => { close(); go(`/films/${f.id}`); }}>
        {f.state === "blocked" ? <TriangleAlert size={18} className="bad" aria-hidden /> : f.cover ?? f.film ? <img className="portrait" src={takeThumb((f.cover ?? f.film)!)} alt="" /> : <i className="portrait" aria-hidden><Clapperboard size={15} /></i>}
        <span className="menu-text">{f.state === "done" ? f.stale ? "Film à refaire" : "Film terminé" : f.state === "blocked" ? "Film arrêté" : filmLabel(f).text}<small>{f.state === "blocked" ? f.error ?? nameOf(f) : nameOf(f)}</small></span>
        {f.state === "done" && !f.stale ? <CircleCheck size={15} className="good" aria-hidden /> : f.state !== "blocked" && <Eye size={15} className="you" aria-hidden />}</button> : g && <button key={id} type="button" className="menu-item" onClick={() => { close(); setProject(g.first.project); go("/generer"); }}>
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
  const { queue, films } = useFilms();
  const [showing, setShowing] = useState(false);
  const film = films.find((f) => f.state === "running"), voice = queue.entries.find((e) => e.kind === "voice" && e.running), upscale = queue.entries.some((e) => e.kind === "upscale" && e.running);
  return <><Popover side="right" className={cx("gpu", gpu.working && "busy")}
    label={`Carte graphique : ${label}${gpu.used === null ? "" : `, ${size(gpu.used)} utilisés`}`}
    button={<><svg viewBox="0 0 36 36" aria-hidden><circle cx="18" cy="18" r="15.5" /><circle cx="18" cy="18" r="15.5" pathLength={100} strokeDasharray={`${part * 100} 100`} /></svg>
      <Cpu size={15} aria-hidden /><span>{gpu.used === null ? "–" : size(gpu.used)}</span><small>{label}</small></>}>
    {(close) => <div className="gpu-details"><h3>Carte graphique</h3>
      {gpu.used === null ? <p className="muted">La carte ne répond pas. Redémarre le container.</p> : <>
        <div className="progress"><i style={{ width: `${part * 100}%` }} /></div>
        <p><b>{size(gpu.used)}</b> utilisés sur {size(gpu.total!)}</p>
        <p className="muted">{gpu.working ? voice ? `${voice.name} : calcul en cours.` : film ? `Film « ${nameOf(film)} » : ${filmLabel(film).text}.` : upscale ? "Une vidéo est en cours d'agrandissement." : "Une création est en cours." : gpu.external ? "Un rendu lancé dans le terminal utilise la carte."
          : gpu.short ? "Un autre programme occupe la carte. La file attend et réessaie seule. Pour aller plus vite, éteins le container Ollama."
          : gpu.loaded ? `${model.name} est prêt. Il est déchargé après 5 minutes sans demande.` : `Aucun modèle chargé. La prochaine création prendra environ ${seconds(model.load_seconds ?? 0)} de plus.`}</p></>}
      <h3>File d'attente</h3>
      <p>{queue.error ? "Arrêtée par une panne" : queue.paused ? "En pause" : queue.entries.length ? "" : "Rien en attente"}{queue.entries.length > 0 && `${queue.error || queue.paused ? ", " : ""}${many(queue.entries.length, "demande")}`}</p>
      <button type="button" className="button small" onClick={() => { close(); setShowing(true); }}><ListOrdered size={14} aria-hidden />Voir la file</button>
    </div>}
  </Popover>{showing && <QueueDialog onClose={() => setShowing(false)} />}</>;
}

function SettingsDialog({ onClose }: { onClose: () => void }) {
  const { admin, canRender, display, setDisplay } = useStore();
  return <Dialog title="Réglages" onClose={onClose}>
    {canRender && <><h3>Vue de la page Générer</h3>
    <Segmented label="Vue" value={display.view} options={[{ id: "grid", label: "Grille" }, { id: "list", label: "Liste" }]} onChange={(view) => setDisplay({ view })} /></>}
    <DisplayOptions />
    {admin && <CleanupSettings />}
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
