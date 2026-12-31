/** Un film, étape par étape : storyboard, images clés, vidéos, film. */
import { ArrowLeft, Check, Clapperboard, Ellipsis, FastForward, Hand, ListOrdered, LoaderCircle, Pencil, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { call, emit, type Stage } from "../api";
import { Clips, FinalFilm } from "../components/Clips";
import { credits, useCredits } from "../components/Credits";
import { FilmBar } from "../components/FilmBar";
import { Compare, Picks } from "../components/Picks";
import { QueueDialog } from "../components/Queue";
import { Storyboard } from "../components/Storyboard";
import { Confirm, cx, Empty, Failure, Loading, Menu, NameDialog, Popover } from "../components/ui";
import { nameOf, rank, STAGES, toChoose, useFilm, useFilmActions, useFilms } from "../films";
import { go } from "../router";
import { useStore } from "../store";

export function FilmPage({ id }: { id: string }) {
  const { film, error, gone, reload, warnings, clearWarnings } = useFilm(id);
  const { queue } = useFilms();
  const { attempt } = useStore();
  const actions = useFilmActions();
  const { pays, afford, agree } = useCredits();
  const [view, setView] = useState<Stage>();
  const [compare, setCompare] = useState<{ plan: string; take?: number }>();
  const [box, setBox] = useState<"queue" | "rename" | "delete" | "auto">();
  const stage = film?.stage, before = useRef(stage), made = useRef(false);
  useEffect(() => { // la page suit le film, sauf si une boîte est ouverte ou si une autre étape est relue
    const again = stage === "film" && made.current; // une vidéo refaite : rester avec elle, l'ancien film n'a pas changé
    if (stage && !before.current) setView(stage); // l'étape d'arrivée, retenue : la page ne bouge plus seule que par ce qui suit
    else if (stage && !again && before.current !== stage && (view ?? before.current) === before.current && !document.querySelector("dialog[open]")) { setView(stage); window.scrollTo(0, 0); }
    before.current = stage;
  }, [stage]); // eslint-disable-line
  useEffect(() => { made.current = !!film && film.film !== null; });

  if (gone) return <main className="film-page"><Empty icon={Clapperboard} title="Ce film n'existe plus" text="Il a été supprimé, ou l'adresse est fausse."><button type="button" className="button" onClick={() => go("/films")}>Voir les films</button></Empty></main>;
  if (error) return <main className="film-page"><Failure text={error} retry={reload} /></main>;
  if (!film) return <main className="film-page"><div className="top-band film-band" /><Loading className="film-grid" /></main>;

  const now = view ?? film.stage;
  const due = pays ? film.approval_cost ?? 0 : 0;
  const has: Record<Stage, boolean> = { storyboard: true, images: film.plans.some((p) => p.images.length > 0), videos: film.plans.some((p) => p.videos.length > 0), film: film.film !== null };
  const openCompare = () => { const p = toChoose(film.plans)[0] ?? film.plans[0]; if (p) setCompare({ plan: p.id }); };
  const closeCompare = () => {
    flushSync(() => { setCompare(undefined); if (film.stage === "videos" && film.state !== "waiting") setView("videos"); });
    if (document.activeElement === document.body) document.querySelector<HTMLElement>(".film-bar")?.focus(); // le bouton de départ a changé de rôle
  };
  const name = nameOf(film);
  return <main className="film-page">
    <div className="top-band film-band">
      <div className="film-title"><button type="button" className="icon-button" aria-label="Tous les films" title="Tous les films" onClick={() => go("/films")}><ArrowLeft size={18} /></button><h1 title={name}>{name}</h1></div>
      <nav className="steps" aria-label="Étapes du film">{STAGES.map((s) => {
        const current = s.id === film.stage, passed = rank(s.id) < rank(film.stage) || film.state === "done" && !film.stale;
        const off = !has[s.id] && rank(s.id) > rank(film.stage);
        return <button key={s.id} type="button" aria-current={now === s.id ? "step" : undefined} disabled={off} title={off ? "Pas encore là" : undefined} onClick={() => { setView(s.id); window.scrollTo(0, 0); }}>
          {passed ? <Check size={14} className="good" aria-label="Faite" /> : current && film.state === "running" ? <LoaderCircle size={14} className="spin" aria-label="En cours" /> : current && (film.state === "waiting" || film.stale) ? <i className="you-dot" role="img" aria-label="Attend ton accord" /> : null}{s.label}</button>; })}</nav>
      <div className="band-tools">
        <button type="button" className="icon-button framed" aria-label={`File d'attente, ${queue.entries.length}`} title="File d'attente" onClick={() => setBox("queue")}><ListOrdered size={16} />{queue.entries.length > 0 && <b className="badge" aria-hidden>{queue.entries.length}</b>}</button>
        <Popover className="icon-button framed" label="Actions du film" button={<Ellipsis size={17} aria-hidden />}>{(close) => <Menu label="Film" close={close} items={[
          { id: "rename", label: "Renommer", icon: Pencil, run: () => setBox("rename") },
          film.state !== "done" && (film.auto ? { id: "auto", label: "S'arrêter pour mon accord", note: "Après le storyboard et après les images", icon: Hand, run: () => actions.auto(film, false) }
            : { id: "auto", label: "Continuer sans arrêt", note: "Première image réussie, sans contrôle de qualité", icon: FastForward, run: () => film.state === "waiting" || due ? setBox("auto") : actions.auto(film, true, agree(due)) }),
          { id: "delete", label: "Supprimer le film", icon: Trash2, danger: true, run: () => setBox("delete") }]} />}</Popover>
      </div>
    </div>
    <div className={cx("film-body", `at-${now}`)}>
      {now === "storyboard" ? <Storyboard film={film} warnings={warnings} clearWarnings={clearWarnings} /> : now === "images" ? <Picks film={film} actions={actions} open={(plan, take) => setCompare({ plan, take })} />
        : now === "videos" ? <Clips film={film} actions={actions} /> : <FinalFilm film={film} />}
    </div>
    <FilmBar film={film} actions={actions} choose={openCompare} />
    {compare && <Compare film={film} start={compare} actions={actions} onClose={closeCompare} />}
    {box === "queue" && <QueueDialog onClose={() => setBox(undefined)} />}
    {box === "rename" && <NameDialog title="Renommer le film" action="Renommer" initial={film.name} onClose={() => setBox(undefined)} onSave={(value) => actions.rename(film, value)} />}
    {box === "auto" && <Confirm title="Continuer sans arrêt ?" back="Revenir" action="Continuer sans arrêt" onClose={() => setBox(undefined)} onConfirm={async () => afford(due) && actions.auto(film, true, agree(due))}
      text={`Le film avance tout de suite, jusqu'au bout. Pour chaque plan sans choix, la première image réussie est prise, sans contrôle de qualité.${due ? ` Les vidéos à refaire coûtent ${credits(due)}.` : ""}`} />}
    {box === "delete" && <Confirm title={`Supprimer « ${name} » ?`} action="Supprimer le film" onClose={() => setBox(undefined)} text={`Le storyboard, toutes les images, les vidéos et le film sont effacés du disque. Cette action est définitive.${pays ? " Ses crédits te sont rendus seulement si rien n'a encore été calculé." : ""}`}
      onConfirm={() => attempt(async () => { await call("DELETE", `projects/${film.id}`); emit("film_removed", { id: film.id }); go("/films"); })} />}
  </main>;
}
