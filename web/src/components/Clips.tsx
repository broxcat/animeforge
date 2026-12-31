/** Vidéos d'un film, film monté, et détails d'une prise. */
import { Check, Clapperboard, Download, Info, LoaderCircle, Play, RefreshCw, RotateCcw, Video } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { many, seconds, takeFile, takeThumb, type FilmDetail, type Plan, type Take } from "../api";
import { awaited, chosen, Elapsed, stepOf, usable, type FilmActions } from "../films";
import { useStore } from "../store";
import { Cost, useCredits } from "./Credits";
import { cx, Dialog, Empty } from "./ui";

const SETTINGS: Record<string, string> = { steps: "Étapes", cfg: "Fidélité au texte (CFG)", shift: "Shift", motion_score: "Score de mouvement", fps: "Images par seconde", width: "Largeur", height: "Hauteur", sampler: "Échantillonneur", scheduler: "Calendrier", negative: "À éviter" };
export const secondsLong = (s: number) => `${s.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} s`;
export const chosenBy = (t: Take) => t.chosen === "user" ? "Choisie par toi" : t.chosen === "auto" ? "Retenue d'office : première réussie, sans contrôle de qualité" : "";

/** Tout ce qui a servi à faire une prise. */
export function TakeFacts({ take: t }: { take: Take }) {
  const { studio } = useStore();
  return <div className="details take-facts">
    {t.discarded && <p className="changed"><Info size={15} aria-hidden /><span>Écartée : {t.discarded}</span></p>}
    {t.kind !== "film" && chosenBy(t) && <p className="muted">{chosenBy(t)}.</p>}
    {t.prompt && <div className="details-text" tabIndex={0} role="group" aria-label="Texte envoyé au modèle">{t.prompt}</div>}
    <dl>
      {t.duration !== null && <><dt>Durée</dt><dd>{secondsLong(t.duration)}</dd></>}
      {t.seconds !== null && <><dt>Temps de calcul</dt><dd>{t.seconds < 60 ? secondsLong(t.seconds) : seconds(t.seconds)}</dd></>}
      {t.seed !== null && t.kind !== "film" && <><dt>Graine</dt><dd>{t.seed}</dd></>}
      <dt>Modèle</dt><dd>{studio.models.find((m) => m.id === t.model)?.name ?? t.model}</dd>
      {Object.entries(t.settings).filter(([key]) => key !== "sources").map(([key, value]) => <div key={key} className="pair"><dt>{SETTINGS[key] ?? key}</dt><dd>{typeof value === "object" ? JSON.stringify(value) : typeof value === "number" ? value.toLocaleString("fr-FR") : String(value)}</dd></div>)}
      <dt>Date</dt><dd>{new Date(t.created * 1000).toLocaleString("fr-FR", { dateStyle: "medium", timeStyle: "short" })}</dd>
    </dl>
  </div>;
}
const KIND = { image: "Image", video: "Vidéo", film: "Montage" };
export const TakeDialog = ({ take, place, onClose }: { take: Take; place?: string; onClose: () => void }) =>
  <Dialog title={`${KIND[take.kind]} ${take.number}${place ? `, ${place}` : ""}`} onClose={onClose}><TakeFacts take={take} />
    <footer><a className="button" href={`${takeFile(take.id)}?download=1`} download><Download size={15} aria-hidden />Télécharger</a></footer></Dialog>;

/** L'image et un seul bouton ; les commandes du navigateur arrivent à la lecture. */
function Player({ id, name, clip }: { id: number; name: string; clip?: boolean }) {
  const video = useRef<HTMLVideoElement>(null);
  const [started, setStarted] = useState(false);
  const [error, setError] = useState(false);
  const start = () => { flushSync(() => setStarted(true)); video.current!.focus({ preventScroll: true }); video.current!.play().catch(() => {}); };
  return <div className="player-box"><video ref={video} className="player" controls={started} muted={clip} loop={clip} playsInline preload={clip ? "none" : "metadata"} poster={takeThumb(id)} src={takeFile(id)} aria-label={name} onError={() => setError(true)} />
    {!started && <button type="button" className="play" aria-label={`Lire : ${name}`} onClick={start}><i aria-hidden><Play size={20} fill="currentColor" /></i></button>}
    {error && <p className="plan-error" role="alert">Lecture impossible. Recharge la page ; si cela continue, refais cette prise.</p>}</div>;
}

export function Clips({ film, actions }: { film: FilmDetail; actions: FilmActions }) {
  if (!film.plans.some((p) => p.images.length)) return <Empty icon={Video} title="Pas encore de vidéo" text="Les vidéos partent des images que tu auras choisies." />;
  return <><p className="muted view-note">Les vidéos n'ont pas de son : les voix et la musique viendront plus tard.</p>
    <div className="clips">{film.plans.map((p, i) => <Clip key={p.id} film={film} plan={p} number={i + 1} actions={actions} />)}</div></>;
}

function Clip({ film, plan: p, number, actions }: { film: FilmDetail; plan: Plan; number: number; actions: FilmActions }) {
  const [shown, setShown] = useState<number>();
  const [info, setInfo] = useState(false);
  const [discarded, setDiscarded] = useState(false);
  const good = usable(p, "videos"), out = p.videos.filter((t) => t.discarded), kept = chosen(p, "videos");
  const listed = discarded ? [...good, ...out] : good;
  const take = listed.find((t) => t.id === shown) ?? kept ?? good.at(-1);
  const waiting = awaited(film, p, "videos", 1);
  const live = film.live?.kind === "video" && film.live.shot === p.id ? film.live : null;
  const image = chosen(p, "images");
  const { takes, lacks, afford, agree } = useCredits(), cost = takes(p, "video", 1);
  const card = useRef<HTMLElement>(null), last = good.at(-1)?.id, known = useRef(last);
  useEffect(() => { // une vidéo refaite s'affiche dès qu'elle arrive, sauf pendant une lecture
    const player = card.current?.querySelector("video");
    if (last !== known.current && last && kept && last !== kept.id && !(player && !player.paused)) setShown(last);
    known.current = last;
  }, [last]); // eslint-disable-line
  return <article ref={card} className="clip" aria-label={`Plan ${number}`}>
    <div className="clip-stage">{take ? <Player key={take.id} id={take.id} clip name={`Plan ${number}, vidéo ${take.number}`} /> : <>
      {image && <img src={takeThumb(image.id)} alt="" />}
      <div className="clip-empty">{p.error ? <span className="bad">En échec</span> : live ? <Working film={film} /> : <span>{waiting ? film.paused ? "En pause" : "En file" : image ? "Pas encore de vidéo" : film.auto ? "Attend ses images" : "Choisis d'abord une image"}</span>}</div></>}</div>
    <header><h2>Plan {number}</h2><span className="muted">{take?.duration ? secondsLong(take.duration) : `${secondsLong(p.duration)} prévues`}</span>
      {take && (take === kept ? <span className="tag ok" title={chosenBy(take)}><Check size={13} aria-hidden />{take.chosen === "auto" ? "Retenue d'office" : "Choisie"}</span>
        : take.discarded ? <span className="tag">Écartée</span> : <span className="tag">Non retenue</span>)}</header>
    <p className="clip-text" title={p.summary}>{p.summary}</p>
    {p.error && <p className="plan-error" role="alert">{p.error}</p>}
    {(good.length > 1 || out.length > 0) && <div className="take-strip" role="group" aria-label={`Vidéos du plan ${number}`}>
      {listed.map((t) => <button key={t.id} type="button" aria-pressed={t === take} className={cx("take", t.discarded && "out")} onClick={() => setShown(t.id)}>
        {t === kept && <Check size={13} aria-hidden />}Vidéo {t.number}{t === kept && <span className="sr-only">, retenue</span>}{t.discarded && <span className="sr-only">, écartée</span>}</button>)}
      {out.length > 0 && <button type="button" className="take quiet" aria-expanded={discarded} onClick={() => setDiscarded(!discarded)}>{discarded ? "Cacher les écartées" : many(out.length, "écartée")}</button>}</div>}
    {waiting > 0 && take && <p className="muted clip-wait">{live ? <Working film={film} /> : "Une nouvelle vidéo est en file."}</p>}
    <footer>
      {take && take !== kept && !take.discarded && <button type="button" className="button small on" onClick={() => actions.choose(film, take.id)}><Check size={14} aria-hidden />Choisir cette vidéo</button>}
      <button type="button" className="button small" disabled={!image || waiting > 0} aria-disabled={!!lacks(cost) || undefined} title={image ? "Nouvelle graine, plusieurs minutes de calcul. La vidéo actuelle est gardée." : "Choisis d'abord une image pour ce plan"} onClick={() => afford(cost) && actions.more(film, p.id, "video", 1, agree(cost))}>
        {p.error ? <RotateCcw size={14} aria-hidden /> : <RefreshCw size={14} aria-hidden />}{p.error ? "Réessayer" : take ? "Refaire la vidéo" : "Faire la vidéo"}<Cost value={cost} short /></button>
      {take && <button type="button" className="icon-button small" aria-label={`Détails de la vidéo ${take.number}, plan ${number}`} title="Détails" onClick={() => setInfo(true)}><Info size={16} /></button>}
    </footer>
    {info && take && <TakeDialog take={take} place={`plan ${number}`} onClose={() => setInfo(false)} />}
  </article>;
}

export const Working = ({ film }: { film: FilmDetail }) => film.live && <span className="working"><LoaderCircle size={15} className="spin" aria-hidden />{stepOf(film.live)} · <Elapsed live={film.live} /></span>;

export function FinalFilm({ film }: { film: FilmDetail }) {
  const [shown, setShown] = useState<number>();
  const montages = film.montages ?? [];
  const id = shown ?? film.film;
  const take = montages.find((t) => t.id === id);
  if (id === null) return <Empty icon={Clapperboard} title="Pas encore de film" text="Les vidéos retenues seront mises bout à bout dès que tous les plans en auront une." />;
  const total = film.plans.reduce((sum, p) => sum + (chosen(p, "videos")?.duration ?? p.duration), 0);
  return <div className="final">
    <Player key={id} id={id} name={`Film : ${film.name}`} />
    <aside><h2>{film.title || film.name}</h2>
      <p className="facts">{[secondsLong(take?.duration ?? total), many(film.plans.length, "plan"), "832×480", "Muet"].map((x) => <span key={x}>{x}</span>)}</p>
      <p className="muted">Le film est muet pour l'instant. Les voix, la musique et le 1080p viendront plus tard.</p>
      {film.stale && id === film.film && <p className="changed"><Info size={15} aria-hidden /><span>Tes choix ont changé depuis ce montage. Refais le film pour les voir.</span></p>}
      {montages.length > 1 && <div className="take-strip" role="group" aria-label="Montages">{montages.map((t) => <button key={t.id} type="button" className="take" aria-pressed={t.id === id} onClick={() => setShown(t.id)}>
        {t.id === film.film && <Check size={13} aria-hidden />}Montage {t.number}</button>)}</div>}
      {take && <TakeFacts take={take} />}
      {id !== film.film && <a className="button" href={`${takeFile(id)}?download=1`} download><Download size={15} aria-hidden />Télécharger ce montage</a>}
    </aside></div>;
}
