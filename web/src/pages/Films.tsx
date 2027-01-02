/** Films : en commencer un, suivre la file, retrouver les autres. */
import { ArrowUp, Clapperboard, FastForward, Hand, Info, Search } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { call, emit, many, takeThumb, type Film, type Length } from "../api";
import { Cost, Lacking, useCredits } from "../components/Credits";
import { Queue } from "../components/Queue";
import { LengthChoice } from "../components/Storyboard";
import { cx, Empty, Failure, Loading, Picture, Segmented } from "../components/ui";
import { label, nameOf, useFilms } from "../films";
import { DiskFull, useDisk } from "../disk";
import { go } from "../router";
import { useSaved, useStore } from "../store";

const MAX = 1000;
const NEW: { idea: string; length: Length; auto: boolean } = { idea: "", length: "normal", auto: false };

function NewFilm() {
  const { attempt, online } = useStore();
  const [draft, setDraft] = useSaved("film-draft", NEW);
  const [busy, setBusy] = useState(false);
  const idea = draft.idea.trim();
  const { disk, clear } = useDisk();
  const { price, lacks, afford, agree } = useCredits(), cost = price(draft.length === "short" ? "film_short" : "film_normal");
  const create = async () => {
    if (!idea || busy || !online || !afford(cost)) return;
    setBusy(true);
    if (!await clear()) { setBusy(false); return; }
    const film = await attempt(() => call<Film>("POST", "films", { idea, length: draft.length, auto: draft.auto, cost: agree(cost) }));
    setBusy(false);
    if (film) { emit("film", film); setDraft({ ...draft, idea: "" }); setTimeout(() => go(`/films/${film.id}`)); } // le brouillon vidé s'enregistre d'abord
  };
  return <form className="creation-bar new-film" aria-label="Nouveau film" onSubmit={(e) => { e.preventDefault(); create(); }}>
    <textarea value={draft.idea} maxLength={MAX} rows={3} aria-label="Ton idée, en français" placeholder="Raconte ton idée en quelques phrases, en français : qui, où, ce qui arrive, comment ça finit."
      onChange={(e) => setDraft({ ...draft, idea: e.target.value })} onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); create(); } }} />
    {draft.idea.length > MAX - 150 && <small className="muted" role="status">{MAX - draft.idea.length} caractères restants</small>}
    <div className="new-film-options">
      <LengthChoice value={draft.length} onChange={(length) => setDraft({ ...draft, length })} />
      <Segmented label="Arrêts" value={draft.auto ? "auto" : "stops"} onChange={(v) => setDraft({ ...draft, auto: v === "auto" })} options={[{ id: "stops", label: "Avec mon accord", icon: Hand }, { id: "auto", label: "Sans arrêt", icon: FastForward }]} />
      <button className="button primary" disabled={!idea || busy || !online} aria-disabled={!!lacks(cost) || disk?.level === "full" || undefined} title="Ctrl+Entrée"><ArrowUp size={16} aria-hidden />Créer le film<Cost value={cost} /></button>
    </div>
    <DiskFull /><Lacking cost={cost} />
    <p className="new-film-note"><Info size={13} aria-hidden /><span>{draft.auto ? "Pour la nuit : la première image réussie de chaque plan est prise, sans contrôle de qualité. Tu pourras refaire un plan ensuite."
      : "Le film s'arrête deux fois pour toi : après le storyboard, puis pour choisir une image par plan."} Il sera muet : les voix et la musique viendront plus tard.</span></p>
  </form>;
}

type Shown = "all" | "you" | "done";
export function Films() {
  const { admin } = useStore();
  const { films, queue, loading, error, reload } = useFilms();
  const [shown, setShown] = useState<Shown>("all");
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim().toLowerCase());
  const mine = films.filter((f) => ["you", "bad"].includes(label(f).tone));
  const found = (shown === "you" ? mine : shown === "done" ? films.filter((f) => f.state === "done") : films).filter((f) => `${f.name} ${f.idea}`.toLowerCase().includes(q));
  return <main className="films">
    <header className="films-head"><h1>Films</h1><p className="muted">D'une idée à une scène de quelques plans.</p></header>
    <NewFilm />
    {(queue.entries.length > 0 || admin && (queue.paused || queue.error)) && <Queue />}
    {films.length > 0 && <div className="feed-top">
      <Segmented<Shown> label="Afficher" value={shown} onChange={setShown} options={[{ id: "all", label: "Tous" }, { id: "you", label: mine.length ? `À toi (${mine.length})` : "À toi" }, { id: "done", label: "Terminés" }]} />
      <label className="search"><input type="search" placeholder="Rechercher" aria-label="Rechercher un film" value={search} onChange={(e) => setSearch(e.target.value)} /><Search size={16} aria-hidden /></label></div>}
    {error ? <Failure text={error} retry={reload} /> : loading ? <Loading className="film-grid" />
      : !films.length ? <Empty icon={Clapperboard} title="Aucun film pour l'instant" text="Écris une idée ci-dessus : tu reliras le storyboard avant que la moindre image soit dessinée." />
        : !found.length ? <Empty icon={Search} title={q ? "Aucun résultat" : shown === "you" ? "Rien ne t'attend" : "Aucun film terminé"} text={q ? "Aucun film ne contient ces mots." : shown === "you" ? "Les films à valider s'afficheront ici." : "Ils s'afficheront ici une fois montés."} />
          : <div className="film-grid">{found.map((f) => <Card key={f.id} film={f} />)}</div>}
  </main>;
}

function Card({ film: f }: { film: Film }) {
  const state = label(f), cover = f.cover ?? f.film;
  return <a className="film-card" href={`/films/${f.id}`} onClick={(e) => { if (e.ctrlKey || e.metaKey) return; e.preventDefault(); go(`/films/${f.id}`); }}>
    <div className="film-cover">{cover ? <Picture src={takeThumb(cover)} alt="" loading="lazy" /> : <Clapperboard size={26} aria-hidden />}<State tone={state.tone} text={state.text} /></div>
    <b title={nameOf(f)}>{nameOf(f)}</b>
    <small>{[f.shots ? many(f.shots, "plan") : f.length === "short" ? "Court" : "Normal", f.auto && "Sans arrêt", new Date(f.created * 1000).toLocaleDateString("fr-FR", { day: "numeric", month: "short" })].filter(Boolean).join(" · ")}</small></a>;
}
export const State = ({ tone, text }: { tone: string; text: string }) => <span className={cx("film-state", tone)}><i aria-hidden />{text}</span>;
