/** File commune aux films et aux images : ordre, pause, annulation. */
import { ArrowDown, ArrowUp, Clapperboard, Clock, ImageIcon, LoaderCircle, Pause, Play, TriangleAlert, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { about, call, many, type Media, type QueueEntry } from "../api";
import { entryName, heldBy, label, nameOf, stepOf, useFilmActions, useFilms } from "../films";
import { go } from "../router";
import { useStore } from "../store";
import { Confirm, cx, Dialog } from "./ui";

/** Ce qui retient toute la file : panne, pause, ou carte prise. `resume` : avec le bouton de reprise, hors de la file elle-même. */
export function QueueNotice({ resume }: { resume?: boolean }) {
  const { queue } = useFilms();
  const actions = useFilmActions();
  if (queue.error) return <div className="queue-notice bad" role="alert"><TriangleAlert size={16} aria-hidden /><p><b>La file est arrêtée.</b> {queue.error} Rien n'est perdu.</p>
    <button type="button" className="button small" onClick={() => actions.queue(false)}><Play size={14} aria-hidden />Relancer la file</button></div>;
  if (queue.paused) return <div className="queue-notice"><Pause size={16} aria-hidden /><p><b>La file est en pause.</b> {queue.entries.some((e) => e.running) ? "Le calcul en cours finit, puis plus rien ne démarre." : "Rien ne démarre tant que tu ne la reprends pas."}</p>
    {resume && <button type="button" className="button small" onClick={() => actions.queue(false)}><Play size={14} aria-hidden />Reprendre la file</button>}</div>;
  if (queue.waiting) return <div className="queue-notice" role="status"><Clock size={16} aria-hidden /><p>{queue.waiting}</p></div>;
  return null;
}

export function Queue({ heading = true }: { heading?: boolean }) {
  const { queue, films } = useFilms();
  const { attempt } = useStore();
  const actions = useFilmActions();
  const [busy, setBusy] = useState(false);
  const [cancelling, setCancelling] = useState<QueueEntry>();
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
  const cancelImages = (batch: string) => attempt(async () => {
    const { items } = await call<{ items: Media[] }>("GET", "media?status=active&limit=200");
    for (const m of items.filter((m) => m.batch === batch)) await call("POST", `media/${m.id}/cancel`);
  });

  return <section ref={root} className="queue" aria-label="File d'attente">
    <header>{heading && <h2>File d'attente</h2>}
      <span className="muted">{entries.length ? `${many(entries.length, "demande")}${total ? `, ${about(total)} de calcul` : ""}` : "Rien en attente"}</span>
      {!queue.error && (entries.length > 0 || queue.paused) && <button type="button" className="button small" onClick={() => actions.queue(!queue.paused)}>
        {queue.paused ? <><Play size={14} aria-hidden />Reprendre la file</> : <><Pause size={14} aria-hidden />Mettre en pause</>}</button>}</header>
    <QueueNotice />
    {!entries.length ? <p className="muted">Les films validés et les images demandées dans Générer attendent ici leur tour.</p> : <>
      <ol>{entries.map((e, i) => {
        const film = films.find((f) => f.id === e.film);
        const name = film ? nameOf(film) : entryName(e);
        const live = film?.live;
        const held = !e.paused && !queue.paused && heldBy(queue, i);
        const Icon = e.kind === "film" ? Clapperboard : ImageIcon;
        return <li key={e.id} data-entry={e.id} className={cx(e.running && "running", e.paused && "paused")}>
          <i className="queue-icon" aria-hidden>{e.running ? <LoaderCircle size={17} className="spin" /> : e.paused ? <Pause size={17} /> : <Icon size={17} />}</i>
          <div>{film ? <a href={`/films/${film.id}`} onClick={(ev) => { if (ev.ctrlKey || ev.metaKey) return; ev.preventDefault(); document.querySelector<HTMLDialogElement>("dialog.dialog[open]")?.dispatchEvent(new Event("cancel", { cancelable: true })); go(`/films/${film.id}`); }}>{name}</a> : <b>{e.kind === "images" && e.mine !== false ? `Images : ${name}` : name}</b>}
            <small>{[film ? label({ ...film, paused: e.paused }).text : e.running ? "En cours" : "En file", live && stepOf(live), e.estimate > 0 && about(e.estimate)].filter(Boolean).join(" · ")}</small>
            {held && <small className="queue-held">Commence quand l'étape en cours de « {entryName(held.entry)} » finit, dans {about(held.seconds)}</small>}</div>
          <span className="queue-actions">
            <button type="button" className="icon-button" data-step={-1} aria-label={`Monter : ${name}`} title="Monter" disabled={busy || i === 0} onClick={() => move(i, -1)}><ArrowUp size={16} /></button>
            <button type="button" className="icon-button" data-step={1} aria-label={`Descendre : ${name}`} title="Descendre" disabled={busy || i === entries.length - 1} onClick={() => move(i, 1)}><ArrowDown size={16} /></button>
            {film ? <button type="button" className="icon-button" aria-label={`${e.paused ? "Reprendre" : "Mettre en pause"} : ${name}`} title={e.paused ? "Reprendre" : "Mettre en pause"} onClick={() => actions.pause(film, !e.paused)}>{e.paused ? <Play size={16} /> : <Pause size={16} />}</button> : <i aria-hidden />}
            {e.mine === false ? <i aria-hidden /> : <button type="button" className="icon-button" aria-label={`Annuler : ${name}`} title="Annuler" onClick={() => setCancelling(e)}><X size={16} /></button>}
          </span></li>;
      })}</ol>
      <p className="queue-help">Un nouvel ordre vaut à la fin de l'étape en cours. Une pause laisse finir le calcul en cours : plusieurs minutes pour une vidéo. Les temps sont des estimations.</p></>}
    {cancelling && <CancelDialog entry={{ kind: cancelling.kind, name: entryName(cancelling) }} onClose={() => setCancelling(undefined)} onConfirm={() => cancelling.film ? actions.cancel(cancelling.film) : cancelImages(cancelling.batch!)} />}
  </section>;
}

export const CancelDialog = ({ entry, onConfirm, onClose }: { entry: { kind: "film" | "images"; name: string }; onConfirm: () => Promise<unknown>; onClose: () => void }) => entry.kind === "film"
  ? <Confirm title="Annuler ce film ?" back="Revenir" action="Annuler le film" onClose={onClose} onConfirm={onConfirm} text="Le calcul en cours s'arrête tout de suite. Ce qui est fini est gardé : tu pourras reprendre le film là où il en est." />
  : <Confirm title="Annuler ces images ?" back="Revenir" action="Annuler les images" onClose={onClose} onConfirm={onConfirm} text="Les images de cette demande qui ne sont pas finies sont retirées de la file." />;

export const QueueDialog = ({ onClose }: { onClose: () => void }) => <Dialog title="File d'attente" wide onClose={onClose}><Queue heading={false} /></Dialog>;
