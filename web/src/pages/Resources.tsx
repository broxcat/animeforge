import { ChevronLeft, Clapperboard, Download, Ellipsis, FolderInput, FolderPlus, Images, Pencil, Pin, Search, SquareCheckBig, Star, Trash2, Upload, UserPlus, Users, WandSparkles, X } from "lucide-react";
import { useDeferredValue, useEffect, useRef, useState } from "react";
import { call, weight, type Character, type Project } from "../api";
import { CharacterDialog } from "../components/CharacterDialog";
import { Tile, useMediaActions, Viewer } from "../components/media";
import { ProjectCards, useProjectDialogs } from "../components/Projects";
import { Portrait } from "../components/PromptInput";
import { Confirm, cx, Empty, Failure, Loading, Menu, More, Popover, Segmented, Soon } from "../components/ui";
import { go } from "../router";
import { useMedia, useStore } from "../store";
import { FilterButton, ImportButton, type Filters } from "./Generate";

type Tab = "creations" | "imports" | "characters" | "favorites" | "projects";
const TABS: { id: Tab; label: string }[] = [{ id: "creations", label: "Créations" }, { id: "imports", label: "Imports" }, { id: "characters", label: "Personnages" }, { id: "favorites", label: "Favoris" }];
/** Les projets de l'administrateur sont dans Générer. Un utilisateur garde les siens ici aussi. */
const USER_TABS: typeof TABS = [...TABS, { id: "projects", label: "Projets" }];

export function Resources() {
  const { admin, canRender, projects, characters, studio, setProject, project } = useStore();
  const tabs = admin ? TABS : USER_TABS;
  const [tab, setTab] = useState<Tab>(() => {
    const asked = sessionStorage.getItem("animeforge.tab") as Tab | null;
    return tabs.some((t) => t.id === asked) ? asked! : canRender ? "creations" : "imports";
  });
  useEffect(() => sessionStorage.setItem("animeforge.tab", tab), [tab]);
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());
  const [filters, setFilters] = useState<Filters>({});
  const [selection, setSelection] = useState<string[] | null>(null);
  const [adding, setAdding] = useState(false);
  const [inside, setInside] = useState<string>(); // projet ouvert, dans l'onglet Projets
  const folder = tab === "projects" ? projects.find((p) => p.id === inside) : undefined;
  const isMedia = tab !== "characters" && (tab !== "projects" || !!folder);
  const show = (t: Tab, project?: string) => { setTab(t); setInside(project); setSelection(null); setFilters({}); };
  const { create, rename, remove, dialogs } = useProjectDialogs({ made: (p) => show("projects", p.id), gone: (id) => { if (id === inside) setInside(undefined); if (id === project.id) setProject(""); } });
  const menu = (p: Project) => !p.default && <Popover className="icon-button small" label={`Actions du projet ${p.name}`} width="sm" button={<Ellipsis size={16} aria-hidden />}>{(close) => <Menu label="Projet" close={close} items={[
    { id: "rename", label: "Renommer", icon: Pencil, run: () => rename(p) }, { id: "delete", label: "Supprimer", icon: Trash2, danger: true, run: () => remove(p) }]} />}</Popover>;
  const fresh = !canRender && !studio.space.used_bytes && !characters.length && projects.every((p) => p.default && !p.count);
  const title = useRef<HTMLHeadingElement>(null);
  const was = useRef(fresh);
  useEffect(() => { // le bouton de l'accueil a disparu : le focus passe au titre
    if (was.current && !fresh && document.activeElement === document.body) title.current?.focus({ preventScroll: true });
    was.current = fresh;
  }, [fresh]);
  const found = projects.filter((p) => p.name.toLowerCase().includes(q.toLowerCase()));
  return <main className="resources">
    <header><h1 ref={title} tabIndex={-1}>{fresh ? "Bienvenue" : "Ressources"}</h1><Gauge /></header>
    {fresh ? <Welcome addCharacter={() => { setTab("characters"); setAdding(true); }} addProject={create} /> : <>
    <div className="feed-top">
      <Segmented<Tab> label="Ressources" value={tab} options={tabs} onChange={(t) => show(t)} />
      <label className="search"><input type="search" placeholder="Rechercher" aria-label="Rechercher" value={search} onChange={(e) => setSearch(e.target.value)} /><Search size={16} aria-hidden /></label>
      <div className="band-tools">{isMedia ? <>
        <FilterButton filters={filters} setFilters={setFilters} favorites={tab !== "favorites"} />
        <ImportButton target={folder} />
        <button type="button" className={cx("button small", selection && "on")} aria-pressed={!!selection} onClick={() => setSelection(selection ? null : [])}><SquareCheckBig size={15} aria-hidden />Sélectionner</button></>
        : tab === "projects" ? <button type="button" className="button small" onClick={create}><FolderPlus size={15} aria-hidden />Nouveau projet</button>
        : <button type="button" className="button small" onClick={() => setAdding(true)}><UserPlus size={15} aria-hidden />Nouveau personnage</button>}</div>
    </div>
    {folder && <div className="folder"><button type="button" className="icon-button" aria-label="Tous les projets" title="Tous les projets" onClick={() => show("projects")}><ChevronLeft size={18} /></button><h2>{folder.name}</h2>{menu(folder)}</div>}
    {isMedia ? <MediaGrid key={tab + inside} tab={tab} project={folder?.id} q={q} filters={filters} selection={selection} setSelection={setSelection} />
      : tab === "projects" ? found.length ? <ProjectCards projects={found} open={(id) => show("projects", id)} menu={menu} /> : <Empty icon={Search} title="Aucun projet à ce nom" text="Essaie un autre mot." />
        : <Characters q={q} add={() => setAdding(true)} />}</>}
    {adding && <CharacterDialog initial={{}} onClose={() => setAdding(false)} />}
    {dialogs}
  </main>;
}

/** Place prise, pour un compte qui a une limite. L'état se lit : la couleur ne fait que l'appuyer. */
function Gauge() {
  const { studio, canRender } = useStore(), { used_bytes: used, quota_bytes: quota } = studio.space;
  if (!quota) return null;
  const part = used / quota, note = part >= 1 ? `Espace plein : supprime des images pour en ${canRender ? "créer ou en " : ""}importer.` : part >= .9 ? "Espace presque plein." : "";
  return <div className={cx("gauge", note && "near")}><p><b>{weight(used)}</b> sur {weight(quota)}</p>
    <div className="progress" role="meter" aria-label="Espace utilisé" aria-valuemin={0} aria-valuemax={quota} aria-valuenow={Math.min(used, quota)} aria-valuetext={`${weight(used)} sur ${weight(quota)}`}><i style={{ width: `${Math.min(100, part * 100)}%` }} /></div>
    {note && <small role="status">{note}</small>}</div>;
}

/** Espace encore vide : ce qu'on peut y mettre aujourd'hui, et ce qui arrive. */
function Welcome({ addCharacter, addProject }: { addCharacter: () => void; addProject: () => void }) {
  return <section className="welcome">
    <p>Voici ton espace. Les autres utilisateurs ne voient pas ce que tu y mets. L'administrateur peut l'ouvrir, en lecture seule.</p>
    <div className="welcome-cards">
      <article><Upload size={22} aria-hidden /><h2>Tes images</h2><p>Garde tes références : PNG, JPEG ou WebP.</p><ImportButton wide /></article>
      <article><Users size={22} aria-hidden /><h2>Tes personnages</h2><p>Décris-les une fois, avec un portrait.</p><button type="button" className="button" onClick={addCharacter}><UserPlus size={16} aria-hidden />Nouveau personnage</button></article>
      <article><FolderPlus size={22} aria-hidden /><h2>Tes projets</h2><p>Range tes images par histoire.</p><button type="button" className="button" onClick={addProject}><FolderPlus size={16} aria-hidden />Nouveau projet</button></article>
    </div>
    <ul className="welcome-soon" aria-label="Bientôt"><li><WandSparkles size={16} aria-hidden />Générer des images<Soon text="Bientôt" /></li><li><Clapperboard size={16} aria-hidden />Créer des films<Soon text="Bientôt" /></li></ul>
  </section>;
}

function MediaGrid({ tab, project, q, filters, selection, setSelection }: {
  tab: Tab; project?: string; q: string; filters: Filters; selection: string[] | null; setSelection: (s: string[] | null) => void;
}) {
  const { display, canRender, admin } = useStore();
  const list = useMedia({ ...filters, q, sort: display.sort, ...(project ? { project } : tab === "favorites" ? { favorite: true } : { origin: tab === "imports" ? "import" : "creation" }) });
  const [open, setOpen] = useState<string | null>(null);
  const actions = useMediaActions({ redone: () => go("/generer"), reused: () => { setOpen(null); go("/generer"); } });
  const filtered = !!q || Object.values(filters).some(Boolean);
  const chosen = selection?.filter((id) => list.items.some((m) => m.id === id)) ?? [];
  const usable = list.items.filter((m) => m.status === "done");
  if (list.error && !list.items.length) return <Failure text={list.error} retry={list.reload} />;
  if (list.loading) return <Loading className={cx("grid", display.size)} />;
  return <>
    {!list.items.length ? filtered ? <Empty icon={Search} title="Aucun résultat" text="Change la recherche ou les filtres." />
      : project ? <Empty icon={Images} title="Ce projet est vide" text="Importe des images ici, ou déplace-les depuis un autre onglet." />
      : tab === "imports" ? <Empty icon={Upload} title="Aucun import" text="Importe des images PNG, JPEG ou WebP avec le bouton en haut à droite." />
        : tab === "favorites" ? <Empty icon={Star} title="Aucun favori" text="Clique sur l'étoile d'une image pour la retrouver ici." />
          : !canRender ? <Empty icon={WandSparkles} title="Aucune création" text="La création d'images arrive bientôt pour ton compte. En attendant, tu peux importer les tiennes." />
          : <Empty icon={WandSparkles} title="Aucune création" text="Tes images apparaîtront ici."><button type="button" className="button" onClick={() => go("/generer")}>Créer une image</button></Empty>
      : <div className={cx("grid", display.size, display.fit)}>{list.items.map((m) => <Tile key={m.id} m={m} actions={actions} onOpen={() => setOpen(m.id)} selected={chosen.includes(m.id)}
        onSelect={selection ? () => setSelection(selection.includes(m.id) ? selection.filter((i) => i !== m.id) : [...selection, m.id].slice(0, 200)) : undefined} />)}</div>}
    <More next={list.next} more={list.more} />
    {selection && <div className="selection" role="toolbar" aria-label="Sélection"><b>{chosen.length} sélectionnée{chosen.length > 1 ? "s" : ""}</b>
      <button type="button" className="button small" onClick={() => setSelection(chosen.length === usable.length ? [] : usable.map((m) => m.id).slice(0, 200))}>{chosen.length && chosen.length === usable.length ? "Aucune" : "Toutes"}</button>
      <button type="button" className="button small" aria-label="Déplacer" title="Déplacer" disabled={!chosen.length} onClick={() => actions.move(chosen)}><FolderInput size={15} aria-hidden /><span>Déplacer</span></button>
      {admin && tab !== "imports" && <button type="button" className="button small" aria-label="Garder" title="Garder : jamais supprimées automatiquement" disabled={!chosen.length} onClick={() => actions.keep(true, chosen)}><Pin size={15} aria-hidden /><span>Garder</span></button>}
      <button type="button" className="button small" aria-label="Télécharger" title="Télécharger" disabled={!chosen.length} onClick={() => actions.download(chosen)}><Download size={15} aria-hidden /><span>Télécharger</span></button>
      <button type="button" className="button small danger" aria-label="Supprimer" title="Supprimer" disabled={!chosen.length} onClick={() => actions.remove(chosen)}><Trash2 size={15} aria-hidden /><span>Supprimer</span></button>
      <button type="button" className="icon-button" aria-label="Quitter la sélection" onClick={() => setSelection(null)}><X size={16} /></button></div>}
    {open && <Viewer list={list} id={open} setId={setOpen} actions={actions} />}{actions.dialogs}
  </>;
}

function Characters({ q, add }: { q: string; add: () => void }) {
  const { characters, attempt, canRender } = useStore();
  const [editing, setEditing] = useState<Character>();
  const [deleting, setDeleting] = useState<Character>();
  const found = characters.filter((c) => `${c.name} ${c.description}`.toLowerCase().includes(q.toLowerCase()));
  if (!characters.length) return <Empty icon={Users} title="Aucun personnage" text={canRender ? "Décris un personnage une fois, puis cite-le avec @ dans la barre de création." : "Décris un personnage une fois. Tu pourras le citer dès que la création arrivera."}><button type="button" className="button" onClick={add}>Nouveau personnage</button></Empty>;
  return <>
    {!found.length && <Empty icon={Images} title="Aucun personnage à ce nom" />}
    <div className="characters">{found.map((c) => <article key={c.id}>
      <button type="button" className="character" onClick={() => setEditing(c)}><Portrait character={c} /><span><b>{c.name}</b><small>{c.description}</small></span></button>
      <Popover className="icon-button small" label={`Actions pour ${c.name}`} width="sm" button={<Ellipsis size={16} aria-hidden />}>{(close) => <Menu label="Personnage" close={close} items={[
        { id: "edit", label: "Modifier", icon: Pencil, run: () => setEditing(c) }, { id: "delete", label: "Supprimer", icon: Trash2, danger: true, run: () => setDeleting(c) }]} />}</Popover>
    </article>)}</div>
    {editing && <CharacterDialog initial={editing} onClose={() => setEditing(undefined)} />}
    {deleting && <Confirm title={`Supprimer ${deleting.name} ?`} text="Les images déjà créées restent. Le personnage ne pourra plus être cité." action="Supprimer"
      onConfirm={() => attempt(() => call("DELETE", `characters/${deleting.id}`))} onClose={() => setDeleting(undefined)} />}
  </>;
}
