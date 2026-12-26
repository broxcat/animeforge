import { QueueNotice } from "../components/Queue";
import { useFilms } from "../films";
import {
  Clapperboard, Ellipsis, Pin, PinOff, Funnel, Images, LayoutGrid, LayoutList, PanelLeft, Pencil, Plus, Search, SlidersVertical, Trash2, Upload, X, Download, Quote,
} from "lucide-react";
import { useDeferredValue, useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { call, emit, fileUrl, received, thumbUrl, titleOf, type Media, type Project } from "../api";
import { useKeep } from "../components/Cleanup";
import { CreationBar, focusBar } from "../components/CreationBar";
import { Cover, Details, EditButtons, FavoriteButton, MoreMenu, Pending, Tile, useMediaActions, Viewer, type MediaActions } from "../components/media";
import { DisplayOptions } from "../components/Sidebar";
import { Confirm, cx, Empty, Failure, Loading, Menu, More, NameDialog, Picture, Popover, Segmented, smooth, Soon } from "../components/ui";
import { useBelow, useMedia, useStore } from "../store";

export interface Filters { status?: string; ratio?: string; favorite?: boolean }

/** Affiche le changement, puis place le focus, sans délai où une touche se perdrait. */
const changeAndFocus = (change: () => void, selector: string) => { flushSync(change); document.querySelector<HTMLElement>(selector)?.focus(); };

export function Generate() {
  const { project, display, setDisplay } = useStore();
  const [searching, setSearching] = useState(false);
  const [search, setSearch] = useState("");
  const [filters, setFilters] = useState<Filters>({});
  const [open, setOpen] = useState<string | null>(null);
  const q = useDeferredValue(search.trim());
  const list = useMedia({ project: project.id, q, sort: display.sort, ...filters });
  const { queue } = useFilms();
  const actions = useMediaActions({ reused: () => setOpen(null), redone: () => { if (!open) window.scrollTo({ top: 0, behavior: smooth() }); } });
  const filtered = !!q || Object.values(filters).some(Boolean);
  const isList = display.view === "list";
  const compact = useBelow(1240) || !isList; // en liste, la barre reste ouverte si la place le permet
  useEffect(() => { setOpen(null); window.scrollTo(0, 0); }, [project.id]);

  return <main className={cx("generate", display.panel && "with-panel", isList && "is-list", !compact && "bar-open")}>
    {display.panel && <ProjectPanel />}
    <div className="top-band">
      {!display.panel ? <button type="button" className="project-button" aria-expanded={false} title="Ouvrir les projets" onClick={() => changeAndFocus(() => setDisplay({ panel: true }), ".project-panel [aria-current]")}><span>{project.name}</span><PanelLeft size={16} aria-hidden /></button> : <span />}
      <Segmented label="Vue" className="view-switch" value={display.view} onChange={(view) => setDisplay({ view })}
        options={[{ id: "grid", label: "Grille", icon: LayoutGrid }, { id: "list", label: "Liste", icon: LayoutList }]} />
      <div className="band-tools">
        {searching ? <label className="search"><input type="search" autoFocus placeholder="Rechercher" aria-label="Rechercher dans le projet" value={search}
          onChange={(e) => setSearch(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") { setSearch(""); setSearching(false); } }} />
          <button type="button" aria-label="Fermer la recherche" onClick={() => { setSearch(""); setSearching(false); }}><X size={15} /></button></label>
          : <button type="button" className="icon-button framed" aria-label="Rechercher" title="Rechercher" onClick={() => setSearching(true)}><Search size={16} /></button>}
        <FilterButton filters={filters} setFilters={setFilters} />
        <ImportButton />
        <Popover className="icon-button framed" label="Réglages d'affichage" width="lg" button={<SlidersVertical size={16} aria-hidden />}>{() => <div className="settings"><DisplayOptions /></div>}</Popover>
        <button type="button" className="timeline-button" aria-disabled title={`Timeline, ${project.shots} plan${project.shots > 1 ? "s" : ""}. À venir.`}><Clapperboard size={16} aria-hidden /><span>Timeline ({project.shots})</span><Soon /></button>
      </div>
    </div>
    <div className="generate-body">
      {(queue.error || queue.entries.length > 0) && <QueueNotice resume />}
      {list.error && !list.items.length ? <Failure text={list.error} retry={list.reload} /> : list.loading ? <Loading list={isList} className={cx("grid", display.size)} />
        : !list.items.length ? filtered ? <Empty icon={Search} title="Aucun résultat" text="Aucune image de ce projet ne correspond.">
          <button type="button" className="button" onClick={() => { setSearch(""); setFilters({}); }}>Tout afficher</button></Empty>
          : <Empty icon={Images} title="Ce projet est vide" text="Décris une image dans la barre du bas, ou importe les tiennes."><button type="button" className="button" onClick={focusBar}>Créer une image</button></Empty>
          : isList ? <List items={list.items} actions={actions} open={setOpen} />
            : <div className={cx("grid", display.size, display.fit)}>{list.items.map((m) => <Tile key={m.id} m={m} actions={actions} onOpen={() => setOpen(m.id)} />)}</div>}
      <More next={list.next} more={list.more} />
    </div>
    <div className="bar-dock"><CreationBar compact={compact} onCreated={() => {
      setSearch(""); setSearching(false); setFilters({}); // sinon la création pourrait rester cachée
      if (display.sort === "new") window.scrollTo({ top: 0, behavior: smooth() }); }} /></div>
    {open && <Viewer list={list} id={open} setId={setOpen} actions={actions} />}
    {actions.dialogs}
  </main>;
}

function List({ items, actions, open }: { items: Media[]; actions: MediaActions; open: (id: string) => void }) {
  const [active, setActive] = useState(items[0]?.id);
  const blocks = useRef(new Map<string, HTMLElement>());
  const rail = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let frame = 0;
    const look = () => { // le bloc le plus proche du haut de la zone lisible
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        let best = "", distance = Infinity;
        for (const [id, node] of blocks.current) { const d = Math.abs(node.getBoundingClientRect().top - 76); if (d < distance) { distance = d; best = id; } }
        if (best) setActive(best);
      });
    };
    look();
    addEventListener("scroll", look, { passive: true });
    return () => { removeEventListener("scroll", look); cancelAnimationFrame(frame); };
  }, [items]);
  useEffect(() => { rail.current?.querySelector("[aria-current]")?.scrollIntoView({ block: "nearest" }); }, [active]);

  return <div className="list">
    <div className="blocks">{items.map((m) => <article key={m.id} className="block" ref={(node) => { if (node) blocks.current.set(m.id, node); return () => { blocks.current.delete(m.id); }; }}>
      <div className="block-media" style={{ aspectRatio: `${m.width} / ${m.height}` }}>
        {m.status !== "done" ? <Pending m={m} actions={actions} /> : <>
          <button type="button" className="tile-open" aria-label={`Agrandir : ${titleOf(m)}`} onClick={() => open(m.id)}>
            <Picture src={fileUrl(m)} alt={titleOf(m)} loading="lazy" width={m.width} height={m.height} /></button>
          <div className="block-actions"><FavoriteButton m={m} actions={actions} />
            <button type="button" className="icon-button" aria-label="Télécharger" title="Télécharger" onClick={() => actions.download([m.id])}><Download size={17} /></button>
            {m.origin === "creation" && <button type="button" className="icon-button" aria-label="Réutiliser le texte et les réglages" title="Réutiliser le texte et les réglages" onClick={() => actions.reuse(m)}><Quote size={16} /></button>}
            <MoreMenu m={m} actions={actions} /></div></>}
      </div>
      <Details m={m}><EditButtons m={m} actions={actions} /></Details>
    </article>)}</div>
    <div ref={rail} className="rail" role="navigation" aria-label="Aller à une création">{items.map((m) => <button key={m.id} type="button" aria-label={titleOf(m)} aria-current={m.id === active || undefined}
      onClick={() => blocks.current.get(m.id)?.scrollIntoView({ block: "start", behavior: smooth() })}>{m.status === "done" ? <img src={thumbUrl(m.id)} alt="" loading="lazy" /> : <i className={m.status} />}</button>)}</div>
  </div>;
}

function ProjectPanel() {
  const { projects, project, setProject, reloadProjects, setDisplay, attempt } = useStore();
  const [dialog, setDialog] = useState<{ kind: "new" | "rename" | "delete"; target?: Project }>();
  const keep = useKeep();
  const narrow = useBelow(1000);
  const close = () => setDialog(undefined);
  useLayoutEffect(() => { // par-dessus la page : ce qui est sous le voile n'est plus atteignable
    if (!narrow) return;
    const behind = document.querySelectorAll<HTMLElement>(".sidebar, .notice, .top-band, .generate-body, .bar-dock");
    behind.forEach((node) => { node.inert = true; });
    return () => behind.forEach((node) => { node.inert = false; });
  }, [narrow]);
  const hide = () => changeAndFocus(() => setDisplay({ panel: false }), ".project-button");
  const pick = (id: string) => { setProject(id); if (narrow) hide(); };
  const row = (p: Project) => <div key={p.id} className={cx("project-line", p.id === project.id && "current")}>
    <button type="button" className="project-row" aria-current={p.id === project.id || undefined} onClick={() => pick(p.id)}><Cover project={p} /><span>{p.name}</span></button>
    {!p.default && <Popover className="icon-button small" label={`Actions du projet ${p.name}`} width="sm" button={<Ellipsis size={16} aria-hidden />}>
      {(done) => <Menu label="Projet" close={done} items={[{ id: "rename", label: "Renommer", icon: Pencil, run: () => setDialog({ kind: "rename", target: p }) },
        !!p.shots && { id: "keep", label: p.keep ? "Ne plus garder les prises" : "Garder les prises", note: "Calculées dans le terminal", icon: p.keep ? PinOff : Pin, run: () => keep(!p.keep, [], [p.id]) },
        { id: "delete", label: "Supprimer", icon: Trash2, danger: true, run: () => setDialog({ kind: "delete", target: p }) }]} />}</Popover>}
  </div>;
  const target = dialog?.target;
  return <>
    <div className="panel-shade" onClick={() => setDisplay({ panel: false })} />
    <aside className="project-panel" aria-label="Projets" onKeyDown={(e) => { if (e.key === "Escape") hide(); }}>
      <header><h2>{project.name}</h2><button type="button" className="icon-button" aria-label="Fermer les projets" title="Fermer les projets" onClick={hide}><PanelLeft size={17} /></button></header>
      <div className="project-line"><button type="button" className="project-row" onClick={() => setDialog({ kind: "new" })}><i className="project-cover" aria-hidden><Plus size={18} /></i><span>Nouveau projet</span></button></div>
      {projects.filter((p) => p.default).map(row)}
      {projects.length > 1 && <h3>Projets récents</h3>}
      {projects.filter((p) => !p.default).map(row)}
    </aside>
    {dialog?.kind === "new" && <NameDialog title="Nouveau projet" action="Créer" onClose={close} onSave={async (name) => {
      const made = await call<Project>("POST", "projects", { name }); await reloadProjects(); pick(made.id); return made; }} />}
    {dialog?.kind === "rename" && target && <NameDialog title="Renommer le projet" action="Renommer" initial={target.name} onClose={close} onSave={async (name) => {
      const made = await call("PATCH", `projects/${target.id}`, { name }); await reloadProjects(); return made; }} />}
    {dialog?.kind === "delete" && target && <Confirm title={`Supprimer « ${target.name} » ?`} action="Supprimer le projet" onClose={close}
      text={`${target.count ? `Ses ${target.count} éléments sont effacés du disque` : "Le projet est effacé"}${target.film ? ", ainsi que son film et toutes ses prises" : target.shots ? ", ainsi que son film rendu dans le terminal" : ""}. Cette action est définitive.`}
      onConfirm={() => attempt(async () => { await call("DELETE", `projects/${target.id}`); if (target.id === project.id) setProject("defaut"); await reloadProjects(); })} />}
  </>;
}

export function ImportButton() {
  const { project, studio, attempt, notify } = useStore();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const send = async (files: File[]) => {
    setBusy(true);
    let count = 0;
    for (const file of files) {
      if (file.size > studio.import_bytes) { notify(`« ${file.name} » est trop lourd : ${studio.import_bytes / 1e6} Mo au plus.`, true); continue; }
      const made = await attempt(() => call<Media>("POST", `imports?${new URLSearchParams({ project: project.id, name: file.name.slice(0, 200) })}`, file));
      if (made) { count++; emit("media", received([made])); }
    }
    setBusy(false);
    if (count) notify(count > 1 ? `${count} images importées dans « ${project.name} ».` : `Image importée dans « ${project.name} ».`);
  };
  return <><button type="button" className="icon-button framed" aria-label="Importer des images" title="Importer des images (PNG, JPEG, WebP)" disabled={busy} onClick={() => input.current!.click()}><Upload size={16} /></button>
    <input ref={input} type="file" hidden multiple accept="image/png,image/jpeg,image/webp" onChange={(e) => { const files = [...e.target.files!]; e.target.value = ""; send(files); }} /></>;
}

export function FilterButton({ filters, setFilters, favorites = true }: { filters: Filters; setFilters: (f: Filters) => void; favorites?: boolean }) {
  const { studio } = useStore();
  const count = Object.values(filters).filter(Boolean).length;
  const chips = (key: "status" | "ratio", options: [string, string][]) => <div className="chips">{options.map(([id, label]) =>
    <button key={id} type="button" aria-pressed={filters[key] === id} onClick={() => setFilters({ ...filters, [key]: filters[key] === id ? undefined : id })}>{label}</button>)}</div>;
  return <Popover className={cx("icon-button framed", count > 0 && "on")} label={count ? `Filtres, ${count} actifs` : "Filtres"} width="lg" button={<Funnel size={16} aria-hidden />}>
    {() => <div className="settings"><h3>État</h3>{chips("status", [["active", "En cours"], ["done", "Terminées"], ["failed", "En échec"]])}
      <h3>Format</h3>{chips("ratio", Object.keys(studio.sizes["720p"]).map((r) => [r, r]))}
      {favorites && <label className="toggle"><input type="checkbox" checked={!!filters.favorite} onChange={(e) => setFilters({ ...filters, favorite: e.target.checked || undefined })} />Favoris seulement</label>}
      {count > 0 && <button type="button" className="button small" onClick={() => setFilters({})}>Effacer les filtres</button>}</div>}
  </Popover>;
}
