import { ChevronLeft, ChevronRight, Images, Search, Star, WandSparkles } from "lucide-react";
import { useDeferredValue, useEffect, useLayoutEffect, useRef, useState } from "react";
import { thumbUrl } from "../api";
import { CreationBar, focusBar } from "../components/CreationBar";
import { Tile, useMediaActions, Viewer } from "../components/media";
import { cx, Empty, Failure, Loading, More, reveal, Segmented, smooth, Soon } from "../components/ui";
import { go } from "../router";
import { useMedia, useStore, type MediaList } from "../store";

const toCharacters = () => { sessionStorage.setItem("animeforge.tab", "characters"); go("/ressources"); };
const TOOLS: { id: string; title: string; text: string; run?: () => void }[] = [
  { id: "image", title: "Image", text: "Une scène à partir d'un texte", run: () => { window.scrollTo({ top: 0, behavior: smooth() }); focusBar(); } },
  { id: "personnages", title: "Personnages", text: "Les citer avec @, même description", run: toCharacters },
  { id: "storyboard", title: "Film", text: "Une idée, des plans, une scène", run: () => go("/films") },
  { id: "agrandissement", title: "Agrandir", text: "Affiner une vidéo, jusqu'en 4K", run: () => go("/agrandir") },
  { id: "video", title: "Vidéo", text: "Donner vie à une image clé" },
  { id: "mouvement", title: "Transfert de mouvement", text: "Un geste filmé, un héros animé" },
  { id: "dialogue", title: "Dialogue", text: "Des voix et des lèvres en accord" },
  { id: "bruitages", title: "Bruitages", text: "Des sons calés sur l'action" },
  { id: "style", title: "Changement de style", text: "Le même plan, un autre trait" },
];

export function Home() {
  return <main className="home">
    <div className="halo" aria-hidden />
    <section className="hero"><h1>AnimeForge</h1><p>De l'idée au plan, sans quitter ton atelier</p><CreationBar onCreated={() => go("/generer")} /></section>
    <Shelf />
    <Feed />
  </main>;
}

function Shelf() {
  const { projects, setProject } = useStore();
  const row = useRef<HTMLDivElement>(null);
  const [edge, setEdge] = useState({ start: true, end: false });
  const look = () => { const r = row.current!; setEdge({ start: r.scrollLeft < 8, end: r.scrollLeft + r.clientWidth > r.scrollWidth - 8 }); };
  useEffect(() => { look(); addEventListener("resize", look); return () => removeEventListener("resize", look); }, []);
  const slide = (way: number) => row.current!.scrollBy({ left: way * row.current!.clientWidth * 0.8, behavior: smooth() });
  const last = projects.filter((p) => p.count).sort((a, b) => b.updated - a.updated)[0];
  return <section className="shelf" aria-label="Outils">
    <div ref={row} className="shelf-row" onScroll={look} onFocus={reveal}>
      <button type="button" className="resume" onClick={() => { if (last) { setProject(last.id); go("/generer"); } else focusBar(); }}>
        <img src={last?.cover ? thumbUrl(last.cover) : "/vignettes/accueil.webp"} alt="" />
        <span><small>{last ? "Reprendre" : "Pour commencer"}</small><b className={last && "one-line"}>{last ? last.name : "Crée ta première image"}</b>
          <em>{last ? `${last.count} élément${last.count > 1 ? "s" : ""}` : "Décris-la dans la barre ci-dessus"}</em></span>
      </button>
      <div className="tools">{TOOLS.map((t) => <button key={t.id} type="button" className={cx("tool", !t.run && "off")} aria-disabled={!t.run || undefined} onClick={t.run}>
        <span><b>{t.title}</b><small>{t.text}</small>{!t.run && <Soon />}</span><i aria-hidden /><img src={`/vignettes/${t.id}.webp`} alt="" /></button>)}</div>
    </div>
    {!edge.start && <button type="button" className="icon-button glass slide left" aria-label="Outils précédents" onClick={() => slide(-1)}><ChevronLeft size={18} /></button>}
    {!edge.end && <button type="button" className="icon-button glass slide right" aria-label="Outils suivants" onClick={() => slide(1)}><ChevronRight size={18} /></button>}
  </section>;
}

type Tab = "recent" | "favorites" | "projects";
function Feed() {
  const [tab, setTab] = useState<Tab>("recent");
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());
  return <section className="feed" aria-label="Mes créations">
    <div className="feed-top">
      <Segmented<Tab> label="Afficher" value={tab} onChange={setTab} options={[{ id: "recent", label: "Récentes" }, { id: "favorites", label: "Favoris" }, { id: "projects", label: "Projets" }]} />
      <label className="search"><input type="search" placeholder="Rechercher" aria-label="Rechercher" value={search} onChange={(e) => setSearch(e.target.value)} /><Search size={16} aria-hidden /></label>
    </div>
    {tab === "projects" ? <ProjectWall q={q} /> : <MediaWall q={q} favorite={tab === "favorites"} />}
  </section>;
}

function MediaWall({ q, favorite }: { q: string; favorite: boolean }) {
  const list = useMedia({ q, favorite });
  if (list.error && !list.items.length) return <Failure text={list.error} retry={list.reload} />;
  if (list.loading) return <Loading />;
  if (!list.items.length) return q ? <Empty icon={Search} title="Aucun résultat" text={`Rien ne correspond à « ${q} ». Essaie un autre mot.`} />
    : favorite ? <Empty icon={Star} title="Aucun favori" text="Clique sur l'étoile d'une image pour la retrouver ici." />
      : <Empty icon={WandSparkles} title="Rien pour l'instant" text="Tes créations apparaîtront ici."><button type="button" className="button" onClick={() => { scrollTo({ top: 0, behavior: smooth() }); focusBar(); }}>Créer une image</button></Empty>;
  return <Wall list={list} />;
}

/** Mur d'images : chacune va dans la colonne la moins haute, l'ordre reste lisible de gauche à droite. */
function Wall({ list }: { list: MediaList }) {
  const ref = useRef<HTMLDivElement>(null);
  const [fitting, setColumns] = useState(5);
  const columns = Math.min(fitting, Math.max(3, list.items.length));
  const [open, setOpen] = useState<string | null>(null);
  const actions = useMediaActions({ redone: () => go("/generer"), reused: () => { setOpen(null); scrollTo({ top: 0, behavior: smooth() }); } });
  useLayoutEffect(() => {
    const watcher = new ResizeObserver(([e]) => setColumns(Math.max(2, Math.min(6, Math.round(e.contentRect.width / 270)))));
    watcher.observe(ref.current!);
    return () => watcher.disconnect();
  }, []);
  const heights = Array<number>(columns).fill(0);
  const stacks = heights.map(() => [] as typeof list.items);
  for (const m of list.items) {
    const at = heights.indexOf(Math.min(...heights));
    stacks[at].push(m);
    heights[at] += m.height / m.width;
  }
  return <><div ref={ref} className="wall">{stacks.map((stack, i) => <div key={i}>{stack.map((m) =>
    <Tile key={m.id} m={m} actions={actions} onOpen={() => setOpen(m.id)} style={{ aspectRatio: `${m.width} / ${m.height}` }} />)}</div>)}</div>
    <More next={list.next} more={list.more} />
    {open && <Viewer list={list} id={open} setId={setOpen} actions={actions} />}{actions.dialogs}</>;
}

function ProjectWall({ q }: { q: string }) {
  const { projects, setProject } = useStore();
  const found = projects.filter((p) => p.name.toLowerCase().includes(q.toLowerCase()));
  if (!found.length) return <Empty icon={Search} title="Aucun projet à ce nom" text="Essaie un autre mot." />;
  return <div className="project-wall">{found.map((p) => <button key={p.id} type="button" onClick={() => { setProject(p.id); go("/generer"); }}>
    {p.cover ? <img src={thumbUrl(p.cover)} alt="" /> : <i aria-hidden><Images size={24} /></i>}<b>{p.name}</b><small>{p.count} élément{p.count > 1 ? "s" : ""}</small></button>)}</div>;
}
