/** File commune aux films, aux images, aux voix et aux agrandissements : ordre, pause, annulation. Un utilisateur n'y voit que ses demandes. */
import { ArrowDown, ArrowUp, AudioLines, Clapperboard, Clock, ImageIcon, LoaderCircle, Pause, Play, ImageUpscale, TriangleAlert, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { about, call, many, type Media, type QueueEntry } from "../api";
import { entryName, heldBy, label, nameOf, stepOf, useFilmActions, useFilms, turn } from "../films";
import { go, type Path } from "../router";
import { useStore } from "../store";
import { useCredits } from "./Credits";
import { CancelUpscale } from "./UpscaleJobs";
import { Confirm, cx, Dialog } from "./ui";

/** Ce qui retient toute la file : panne, pause, ou carte prise. `resume` : avec le bouton de reprise, hors de la file elle-même. */
export function QueueNotice({ resume }: { resume?: boolean }) {
  const { admin } = useStore();
  const { queue } = useFilms();
  const actions = useFilmActions();
  if (!admin) { // il ne peut ni relancer ni reprendre : les phrases du serveur disent de prévenir l'administrateur
    const text = queue.error ?? (queue.paused ? "La file est en pause. L'administrateur la reprendra." : queue.waiting);
    return text ? <div className={cx("queue-notice", queue.error && "bad")} role={queue.error ? "alert" : "status"}>{queue.error ? <TriangleAlert size={16} aria-hidden /> : queue.paused ? <Pause size={16} aria-hidden /> : <Clock size={16} aria-hidden />}<p>{text} Rien n'est perdu.</p></div> : null;
  }
  if (queue.error) return <div className="queue-notice bad" role="alert"><TriangleAlert size={16} aria-hidden /><p><b>La file est arrêtée.</b> {queue.error} Rien n'est perdu.</p>
    <button type="button" className="button small" onClick={() => actions.queue(false)}><Play size={14} aria-hidden />Relancer la file</button></div>;
  if (queue.paused) return <div className="queue-notice"><Pause size={16} aria-hidden /><p><b>La file est en pause.</b> {queue.entries.some((e) => e.running) ? "Le calcul en cours finit, puis plus rien ne démarre." : "Rien ne démarre tant que tu ne la reprends pas."}</p>
    {resume && <button type="button" className="button small" onClick={() => actions.queue(false)}><Play size={14} aria-hidden />Reprendre la file</button>}</div>;
  if (queue.waiting) return <div className="queue-notice" role="status"><Clock size={16} aria-hidden /><p>{queue.waiting}</p></div>;
  return null;
}

/** Annuler une demande, après confirmation. */
function useCancel() {
  const { attempt } = useStore();
  const actions = useFilmActions();
  const [cancelling, setCancelling] = useState<QueueEntry>();
  const cancelImages = (batch: string) => attempt(async () => {
    const { items } = await call<{ items: Media[] }>("GET", "media?status=active&limit=200");
    for (const m of items.filter((m) => m.batch === batch)) await call("POST", `media/${m.id}/cancel`);
  });
  return { ask: setCancelling, dialog: cancelling && (cancelling.upscale && cancelling.job ? <CancelUpscale video={cancelling.upscale} job={cancelling.job} onClose={() => setCancelling(undefined)} /> : <CancelDialog entry={{ kind: cancelling.kind, page: hasPage(cancelling), name: entryName(cancelling) }} onClose={() => setCancelling(undefined)} onConfirm={() => cancelling.voice ? attempt(() => call("POST", `voices/${cancelling.voice}/cancel`)) : cancelling.film ? actions.cancel(cancelling.film) : cancelImages(cancelling.batch!)} />) };
}
const ICONS = { film: Clapperboard, images: ImageIcon, voice: AudioLines, upscale: ImageUpscale };
/** Une voix créée au terminal est dans la file, mais n'a pas de page : son identifiant n'a pas cette forme. */
const hasPage = (e: QueueEntry) => /^v[0-9a-f]{12}$/.test(e.voice ?? "");
/** Le film ou la voix d'une demande. La boîte de la file se ferme en y allant. */
const FilmLink = ({ to, name }: { to: Path; name: string }) => <a href={to} onClick={(ev) => { if (ev.ctrlKey || ev.metaKey) return; ev.preventDefault(); document.querySelector<HTMLDialogElement>("dialog.dialog[open]")?.dispatchEvent(new Event("cancel", { cancelable: true })); go(to); }}>{name}</a>;

/** `owners` : écrire aussi que les demandes de l'administrateur sont à lui, là où la file se lit compte par compte. */
export const Queue = (props: { heading?: boolean; owners?: boolean }) => useStore().admin ? <WholeQueue {...props} /> : <MyQueue heading={props.heading} />;

/** Les demandes d'un utilisateur : combien passent avant, dans combien de temps, et annuler. Rien sur les autres. */
function MyQueue({ heading = true }: { heading?: boolean }) {
  const { queue, films } = useFilms();
  const { ask, dialog } = useCancel();
  const { entries } = queue;
  const held = queue.error || queue.paused || queue.waiting; // plus rien ne démarre : un temps d'attente serait faux
  return <section className="queue mine" aria-label="Mes demandes">
    <header>{heading && <h2>Mes demandes</h2>}<span className="muted">{entries.length ? `${many(entries.length, "demande")} en file` : "Rien en attente"}</span></header>
    {entries.length > 0 && <QueueNotice />}
    {!entries.length ? <p className="muted">Tes films validés, les images demandées dans Générer et les vidéos à agrandir attendent ici leur tour.</p> : <>
      <ol>{entries.map((e) => {
        const film = films.find((f) => f.id === e.film), name = film ? nameOf(film) : entryName(e), before = e.ahead ?? 0;
        const Icon = ICONS[e.kind];
        const place = e.running ? [film ? label(film).text : "En cours", film?.live && stepOf(film.live), e.estimate > 0 && `encore ${about(e.estimate)}`]
          : e.paused ? ["En pause"] : [before ? `${many(before, "demande")} devant toi` : turn(queue), before > 0 && !held && e.starts_in > 0 && `début dans ${about(e.starts_in)}`, e.estimate > 0 && `${about(e.estimate)} de calcul`];
        return <li key={e.id} data-entry={e.id} className={cx(e.running && "running", e.paused && "paused")}>
          <i className="queue-icon" aria-hidden>{e.running ? <LoaderCircle size={17} className="spin" /> : e.paused ? <Pause size={17} /> : <Icon size={17} />}</i>
          <div>{film ? <FilmLink to={`/films/${film.id}`} name={name} /> : e.upscale ? <FilmLink to={`/agrandir/${e.upscale}`} name={name} /> : <b>{e.kind === "images" ? `Images : ${name}` : name}</b>}<small>{place.filter(Boolean).join(" · ")}</small></div>
          <span className="queue-actions"><button type="button" className="icon-button" aria-label={`Annuler : ${name}`} title="Annuler" onClick={() => ask(e)}><X size={16} /></button></span></li>;
      })}</ol>
      <p className="queue-help">Un calcul à la fois, pour tous les comptes. Les temps sont des estimations.</p></>}
    {dialog}
  </section>;
}

function WholeQueue({ heading = true, owners }: { heading?: boolean; owners?: boolean }) {
  const { queue, films } = useFilms();
  const actions = useFilmActions();
  const [busy, setBusy] = useState(false);
  const { ask, dialog } = useCancel();
  const root = useRef<HTMLElement>(null);
  const { entries } = queue;
  const moved = useRef<{ id: string; step: number }>(null);
  useEffect(() => { // le focus suit l'entrée déplacée ; au bout de la liste, il passe à l'autre flèche
    if (busy || !moved.current) return;
    const { id, step } = moved.current, line = root.current?.querySelector(`[data-entry="${CSS.escape(id)}"]`);
    moved.current = null;
    (line?.querySelector<HTMLElement>(`[data-step="${step}"]:not(:disabled)`) ?? line?.querySelector<HTMLElement>("[data-step]:not(:disabled)"))?.focus();
  }, [busy, entries]);
  const total = entries.reduce((sum, e) => sum + (e.paused ? 0 : e.estimate), 0);
  const move = async (at: number, step: number) => {
    const ids = entries.map((e) => e.id), to = at + step;
    ids.splice(to, 0, ...ids.splice(at, 1));
    moved.current = { id: entries[at].id, step };
    setBusy(true); await actions.order(ids); setBusy(false);
  };

  return <section ref={root} className="queue" aria-label="File d'attente">
    <header>{heading && <h2>File d'attente</h2>}
      <span className="muted">{entries.length ? `${many(entries.length, "demande")}${total ? `, ${about(total)} de calcul` : ""}` : "Rien en attente"}</span>
      {!queue.error && (entries.length > 0 || queue.paused) && <button type="button" className="button small" onClick={() => actions.queue(!queue.paused)}>
        {queue.paused ? <><Play size={14} aria-hidden />Reprendre la file</> : <><Pause size={14} aria-hidden />Mettre en pause</>}</button>}</header>
    <QueueNotice />
    {!entries.length ? <p className="muted">Les films validés, les images demandées dans Générer, les voix et les vidéos à agrandir attendent ici leur tour.</p> : <>
      <ol>{entries.map((e, i) => {
        const film = films.find((f) => f.id === e.film);
        const name = film ? nameOf(film) : entryName(e);
        const live = film?.live;
        const held = !e.paused && !queue.paused && heldBy(queue, i);
        const Icon = ICONS[e.kind];
        return <li key={e.id} data-entry={e.id} className={cx(e.running && "running", e.paused && "paused")}>
          <i className="queue-icon" aria-hidden>{e.running ? <LoaderCircle size={17} className="spin" /> : e.paused ? <Pause size={17} /> : <Icon size={17} />}</i>
          <div>{film ? <FilmLink to={`/films/${film.id}`} name={name} /> : hasPage(e) ? <FilmLink to={`/voix/${e.voice}`} name={name} /> : e.upscale ? <FilmLink to={`/agrandir/${e.upscale}`} name={name} /> : <b>{e.kind === "images" && e.mine !== false ? `Images : ${name}` : name}</b>}
            <small>{[owners && (e.mine !== false ? `${e.owner ?? "Toi"} (toi)` : !e.owner && "Compte supprimé"), film ? label({ ...film, paused: e.paused }).text : e.running ? "En cours" : "En file", live && stepOf(live), e.estimate > 0 && about(e.estimate)].filter(Boolean).join(" · ")}</small>
            {held && <small className="queue-held">Commence quand l'étape en cours de « {entryName(held.entry)} » finit, dans {about(held.seconds)}</small>}</div>
          <span className="queue-actions">
            <button type="button" className="icon-button" data-step={-1} aria-label={`Monter : ${name}`} title="Monter" disabled={busy || i === 0} onClick={() => move(i, -1)}><ArrowUp size={16} /></button>
            <button type="button" className="icon-button" data-step={1} aria-label={`Descendre : ${name}`} title="Descendre" disabled={busy || i === entries.length - 1} onClick={() => move(i, 1)}><ArrowDown size={16} /></button>
            {film ? <button type="button" className="icon-button" aria-label={`${e.paused ? "Reprendre" : "Mettre en pause"} : ${name}`} title={e.paused ? "Reprendre" : "Mettre en pause"} onClick={() => actions.pause(film, !e.paused)}>{e.paused ? <Play size={16} /> : <Pause size={16} />}</button> : <i aria-hidden />}
            {e.mine === false ? <i aria-hidden /> : <button type="button" className="icon-button" aria-label={`Annuler : ${name}`} title="Annuler" onClick={() => ask(e)}><X size={16} /></button>}
          </span></li>;
      })}</ol>
      <p className="queue-help">Un nouvel ordre vaut à la fin de l'étape en cours. Une pause laisse finir le calcul en cours : plusieurs minutes pour une vidéo. Les temps sont des estimations.</p></>}
    {dialog}
  </section>;
}

export function CancelDialog({ entry, onConfirm, onClose }: { entry: { kind: QueueEntry["kind"]; name: string; page?: boolean }; onConfirm: () => Promise<unknown>; onClose: () => void }) {
  const { pays } = useCredits();
  const confirm = async () => { await onConfirm(); };
  if (entry.kind === "voice") return <Confirm title={`Annuler les calculs de « ${entry.name.replace(/^Voix /, "")} » ?`} back="Revenir" action="Annuler les calculs" onClose={onClose} onConfirm={confirm}
    text={`Le calcul en cours s'arrête tout de suite, et les clips qui ne sont pas finis passent en « Annulé ». Ce qui est fini est gardé.${entry.page ? " Tu pourras relancer chaque clip depuis la page de la voix, et tes réponses sur les passages restent enregistrées." : ""}`} />;
  return entry.kind === "film"
    ? <Confirm title="Annuler ce film ?" back="Revenir" action="Annuler le film" onClose={onClose} onConfirm={confirm} text={`Le calcul en cours s'arrête tout de suite. Ce qui est fini est gardé : tu pourras reprendre le film là où il en est${pays ? ", sans repayer. Annuler ne rend pas ses crédits" : ""}.`} />
    : <Confirm title="Annuler ces images ?" back="Revenir" action="Annuler les images" onClose={onClose} onConfirm={confirm} text={`Les images de cette demande qui ne sont pas finies sont retirées de la file.${pays ? " Leurs crédits te sont rendus, sauf pour celle qui se calcule déjà." : ""}`} />;
}

export const QueueDialog = ({ onClose }: { onClose: () => void }) => <Dialog title={useStore().admin ? "File d'attente" : "Mes demandes"} wide onClose={onClose}><Queue heading={false} /></Dialog>;
