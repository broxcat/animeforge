import { Download, Ellipsis, FolderInput, Images, Pencil, Pin, Search, SquareCheckBig, Star, Trash2, Upload, UserPlus, Users, WandSparkles, X } from "lucide-react";
import { useDeferredValue, useEffect, useState } from "react";
import { call, type Character } from "../api";
import { CharacterDialog } from "../components/CharacterDialog";
import { Tile, useMediaActions, Viewer } from "../components/media";
import { Portrait } from "../components/PromptInput";
import { Confirm, cx, Empty, Failure, Loading, Menu, More, Popover, Segmented } from "../components/ui";
import { go } from "../router";
import { useMedia, useStore } from "../store";
import { FilterButton, ImportButton, type Filters } from "./Generate";

type Tab = "creations" | "imports" | "characters" | "favorites";
const TABS: { id: Tab; label: string }[] = [{ id: "creations", label: "Créations" }, { id: "imports", label: "Imports" }, { id: "characters", label: "Personnages" }, { id: "favorites", label: "Favoris" }];

export function Resources() {
  const [tab, setTab] = useState<Tab>(() => {
    const asked = sessionStorage.getItem("animeforge.tab") as Tab | null;
    return TABS.some((t) => t.id === asked) ? asked! : "creations";
  });
  useEffect(() => sessionStorage.setItem("animeforge.tab", tab), [tab]);
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());
  const [filters, setFilters] = useState<Filters>({});
  const [selection, setSelection] = useState<string[] | null>(null);
  const [adding, setAdding] = useState(false);
  const isMedia = tab !== "characters";
  return <main className="resources">
    <h1>Ressources</h1>
    <div className="feed-top">
      <Segmented<Tab> label="Ressources" value={tab} options={TABS} onChange={(t) => { setTab(t); setSelection(null); setFilters({}); }} />
      <label className="search"><input type="search" placeholder="Rechercher" aria-label="Rechercher" value={search} onChange={(e) => setSearch(e.target.value)} /><Search size={16} aria-hidden /></label>
      <div className="band-tools">{isMedia ? <>
        <FilterButton filters={filters} setFilters={setFilters} favorites={tab !== "favorites"} />
        <ImportButton />
        <button type="button" className={cx("button small", selection && "on")} aria-pressed={!!selection} onClick={() => setSelection(selection ? null : [])}><SquareCheckBig size={15} aria-hidden />Sélectionner</button></>
        : <button type="button" className="button small" onClick={() => setAdding(true)}><UserPlus size={15} aria-hidden />Nouveau personnage</button>}</div>
    </div>
    {isMedia ? <MediaGrid key={tab} tab={tab} q={q} filters={filters} selection={selection} setSelection={setSelection} /> : <Characters q={q} add={() => setAdding(true)} />}
    {adding && <CharacterDialog initial={{}} onClose={() => setAdding(false)} />}
  </main>;
}

function MediaGrid({ tab, q, filters, selection, setSelection }: {
  tab: Tab; q: string; filters: Filters; selection: string[] | null; setSelection: (s: string[] | null) => void;
}) {
  const { display } = useStore();
  const list = useMedia({ ...filters, q, sort: display.sort, ...(tab === "favorites" ? { favorite: true } : { origin: tab === "imports" ? "import" : "creation" }) });
  const [open, setOpen] = useState<string | null>(null);
  const actions = useMediaActions({ redone: () => go("/generer"), reused: () => { setOpen(null); go("/generer"); } });
  const filtered = !!q || Object.values(filters).some(Boolean);
  const chosen = selection?.filter((id) => list.items.some((m) => m.id === id)) ?? [];
  const usable = list.items.filter((m) => m.status === "done");
  if (list.error && !list.items.length) return <Failure text={list.error} retry={list.reload} />;
  if (list.loading) return <Loading className={cx("grid", display.size)} />;
  return <>
    {!list.items.length ? filtered ? <Empty icon={Search} title="Aucun résultat" text="Change la recherche ou les filtres." />
      : tab === "imports" ? <Empty icon={Upload} title="Aucun import" text="Importe des images PNG, JPEG ou WebP avec le bouton en haut à droite." />
        : tab === "favorites" ? <Empty icon={Star} title="Aucun favori" text="Clique sur l'étoile d'une image pour la retrouver ici." />
          : <Empty icon={WandSparkles} title="Aucune création" text="Tes images apparaîtront ici."><button type="button" className="button" onClick={() => go("/generer")}>Créer une image</button></Empty>
      : <div className={cx("grid", display.size, display.fit)}>{list.items.map((m) => <Tile key={m.id} m={m} actions={actions} onOpen={() => setOpen(m.id)} selected={chosen.includes(m.id)}
        onSelect={selection ? () => setSelection(selection.includes(m.id) ? selection.filter((i) => i !== m.id) : [...selection, m.id].slice(0, 200)) : undefined} />)}</div>}
    <More next={list.next} more={list.more} />
    {selection && <div className="selection" role="toolbar" aria-label="Sélection"><b>{chosen.length} sélectionnée{chosen.length > 1 ? "s" : ""}</b>
      <button type="button" className="button small" onClick={() => setSelection(chosen.length === usable.length ? [] : usable.map((m) => m.id).slice(0, 200))}>{chosen.length && chosen.length === usable.length ? "Aucune" : "Toutes"}</button>
      <button type="button" className="button small" aria-label="Déplacer" title="Déplacer" disabled={!chosen.length} onClick={() => actions.move(chosen)}><FolderInput size={15} aria-hidden /><span>Déplacer</span></button>
      {tab !== "imports" && <button type="button" className="button small" aria-label="Garder" title="Garder : jamais supprimées automatiquement" disabled={!chosen.length} onClick={() => actions.keep(true, chosen)}><Pin size={15} aria-hidden /><span>Garder</span></button>}
      <button type="button" className="button small" aria-label="Télécharger" title="Télécharger" disabled={!chosen.length} onClick={() => actions.download(chosen)}><Download size={15} aria-hidden /><span>Télécharger</span></button>
      <button type="button" className="button small danger" aria-label="Supprimer" title="Supprimer" disabled={!chosen.length} onClick={() => actions.remove(chosen)}><Trash2 size={15} aria-hidden /><span>Supprimer</span></button>
      <button type="button" className="icon-button" aria-label="Quitter la sélection" onClick={() => setSelection(null)}><X size={16} /></button></div>}
    {open && <Viewer list={list} id={open} setId={setOpen} actions={actions} />}{actions.dialogs}
  </>;
}

function Characters({ q, add }: { q: string; add: () => void }) {
  const { characters, attempt } = useStore();
  const [editing, setEditing] = useState<Character>();
  const [deleting, setDeleting] = useState<Character>();
  const found = characters.filter((c) => `${c.name} ${c.description}`.toLowerCase().includes(q.toLowerCase()));
  if (!characters.length) return <Empty icon={Users} title="Aucun personnage" text="Décris un personnage une fois, puis cite-le avec @ dans la barre de création."><button type="button" className="button" onClick={add}>Nouveau personnage</button></Empty>;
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
