/** Agrandissements d'une vidéo : suivi, pause, reprise, annulation, résultat. */
import { Ban, CircleCheck, Clock, Download, HardDrive, LoaderCircle, Pause, Play, RefreshCw, Thermometer, Trash2, TriangleAlert, X } from "lucide-react";
import { useEffect, useState } from "react";
import { about, asked, call, day, many, seconds, weight, type QueueState, type UpscaleDetail, type UpscaleJob, type UpscaleModel } from "../api";
import { turn, useFilms } from "../films";
import { useStore } from "../store";
import { jobLabel, nameOfModel, options, percent, perSecond, SIZES } from "../upscales";
import { Cost, Lacking, useCredits } from "./Credits";
import { Confirm, cx, Dialog } from "./ui";

/** Ce que l'annulation rend : le serveur le dit (`refundable`), la page ne devine pas. */
function CancelJob({ job, onClose, done }: { job: UpscaleJob; onClose: () => void; done?: () => unknown }) {
  const { attempt } = useStore();
  const { pays } = useCredits();
  const refund = !pays || !job.cost ? "" : job.refundable ? " Tes crédits te sont rendus." : " Le calcul a déjà commencé : tes crédits ne sont pas rendus.";
  const pause = job.actions.includes("pause") ? " Pour t'arrêter sans rien perdre, mets-le plutôt en pause." : "";
  return <Confirm title="Annuler cet agrandissement ?" back="Revenir" action="Annuler l'agrandissement" onClose={onClose}
    text={`${job.frames_done ? "Ce qui est déjà calculé est effacé. " : ""}Ta vidéo d'origine reste là.${refund}${pause}`}
    onConfirm={async () => { await attempt(() => call("POST", `upscales/jobs/${job.id}/cancel`)); await done?.(); }} />;
}

/** Depuis la file : elle ne donne que l'identifiant, d'un calcul ou d'un essai. */
export function CancelUpscale({ video, job, onClose }: { video: string; job: string; onClose: () => void }) {
  const { attempt } = useStore();
  const [found, setFound] = useState<UpscaleDetail>();
  const [problem, setProblem] = useState("");
  useEffect(() => { call<UpscaleDetail>("GET", `upscales/${video}`).then(setFound, (e: Error) => setProblem(e.message)); }, [video]);
  const render = found?.renders.find((j) => j.id === job);
  if (render?.actions.includes("cancel")) return <CancelJob job={render} onClose={onClose} />;
  if (found?.sample?.id === job && found.sample.actions.includes("cancel")) return <Confirm title="Annuler cet essai ?" back="Revenir" action="Annuler l'essai" onClose={onClose}
    text="Les modèles déjà calculés restent à comparer. Les autres sont abandonnés." onConfirm={() => attempt(() => call("POST", `upscales/samples/${job}/cancel`))} />;
  return <Dialog title="Annuler cet agrandissement ?" onClose={onClose}>
    {found || problem ? <p>{problem || "Ce calcul vient de finir : il n'y a plus rien à annuler."}</p> : <LoaderCircle size={20} className="spin" role="status" aria-label="Chargement" />}
    <footer><button type="button" className="button" data-autofocus onClick={onClose}>Fermer</button></footer></Dialog>;
}

const ICONS = { queued: Clock, running: LoaderCircle, pausing: LoaderCircle, paused: Pause, done: CircleCheck, failed: TriangleAlert, cancelled: Ban };

/** La ligne sous le titre : pourquoi on attend, où on en est, ou ce qu'on a obtenu. */
function news(j: UpscaleJob, queue: QueueState) {
  const left = !j.remaining_s ? "" /* inconnu ou dépassé */ : `encore ${about(j.remaining_s)}`;
  const frames = `${j.frames_done.toLocaleString("fr-FR")} images sur ${j.frames_total.toLocaleString("fr-FR")}`;
  switch (j.state) {
    case "queued": return j.phase === "disk" && queue.waiting ? ["Reprend tout seul ensuite, rien n'est perdu"] /* la raison est juste au-dessus */ : j.phase === "card" || j.phase === "disk" ? [`${j.waiting ?? j.step ?? ""} Rien n'est perdu.`] : j.phase === "yielding" ? [queue.error || queue.paused ? turn(queue) : "Reprend tout seul ensuite", frames]
      : [j.ahead ? `${many(j.ahead, "demande")} devant` : turn(queue), left && `${about(j.remaining_s!)} de calcul`];
    case "running": return [j.phase === "thermal" ? "Le calcul reprend tout seul dès qu'elle a refroidi" : j.phase === "assembling" ? "Toutes les images sont faites" : !j.frames_done ? "Avant la première image, plus long la première fois pour cette taille" : "", j.phase !== "assembling" && j.frames_done > 0 && frames, left];
    case "pausing": return ["Le morceau en cours finit d'abord, une minute au plus", frames];
    case "paused": return [`${frames}, gardées`, left && `${left} après la reprise`];
    case "done": return [];
    case "failed": return [j.error ?? "Ce calcul a échoué"];
    case "cancelled": return ["Ce qui était calculé est effacé", j.refunded && "crédits rendus"];
  }
}

export function JobRow({ job: j, models, reload, settle }: { job: UpscaleJob; models: UpscaleModel[]; reload: () => Promise<void>; settle: () => void }) {
  const { attempt, online } = useStore();
  const { queue } = useFilms();
  const { pays, lacks, afford, agree } = useCredits();
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState<"cancel" | "delete">();
  const [watching, setWatching] = useState(false); // ouvert, ou à ouvrir dès que la lecture est prête
  const [unread, setUnread] = useState(false);
  const name = nameOfModel(models, j.model), title = `${name}, ${SIZES[j.resolution]}`, state = jobLabel(j), can = (a: UpscaleJob["actions"][number]) => j.actions.includes(a);
  const act = async (route: string) => { setBusy(true); await attempt(() => call("POST", `upscales/jobs/${j.id}/${route}`)); await reload(); setBusy(false); settle(); };
  const Icon = j.phase === "thermal" && j.state === "running" ? Thermometer : j.phase === "disk" && j.state === "queued" ? HardDrive : ICONS[j.state];
  const again = j.retry_cost ?? 0, file = `/api/upscales/jobs/${j.id}/file`, r = j.result;
  const spinning = Icon === LoaderCircle;
  // Un .mkv ne se lit pas dans un navigateur : le serveur en prépare une copie, gardée quelques heures.
  const play = j.play?.state, preparing = play === "preparing", source = j.playable ? file : play === "ready" ? `/api/upscales/jobs/${j.id}/play` : undefined;
  const watch = () => { setUnread(false); if (source) setWatching(!watching); else { setWatching(true); act("play"); } };
  const lost = () => { setWatching(false); setUnread(true); reload(); };
  return <li className={cx("clip-row upscale-row", state.tone === "run" ? "running" : j.state)} data-job={j.id}>
    <i className="queue-icon" aria-hidden><Icon size={17} className={cx(spinning && "spin")} /></i>
    <div className="clip-main"><h3 tabIndex={-1}>{title}</h3>
      <small>{[j.state === "done" && "Terminé", `${j.width}×${j.height}`, ...options(j), r && weight(r.bytes), r && perSecond(r.fps), r && `calculé en ${seconds(r.seconds)}`, j.finished && day(j.finished, true)].filter(Boolean).join(" · ")}</small>
      {j.state !== "done" && <p className={cx("clip-state", j.state === "failed" && "bad-text")}><b>{state.text}.</b> {news(j, queue).filter(Boolean).join(" · ")}</p>}
      {["running", "pausing", "paused", "queued"].includes(j.state) && j.frames_done > 0 && <div className="progress" role="progressbar" aria-label={`Agrandissement ${title}`} aria-valuenow={percent(j.frames_done, j.frames_total)} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${percent(j.frames_done, j.frames_total)}%` }} /></div>}
      {j.state === "failed" && <small>{[j.chunks_done ? "Ce qui est déjà calculé est gardé : réessayer repart de là" : "", pays && j.refunded && "tes crédits t'ont été rendus"].filter(Boolean).join(" · ")}</small>}
      {[...j.warnings.filter((w) => w.code !== "slow").map((w) => w.text), /* « lent » ne sert qu'avant de lancer */ ...r?.dropped ?? []].map((w) => <p key={w} className="clip-warning"><TriangleAlert size={13} aria-hidden /><span>{w}</span></p>)}
      {r && !r.checked && <p className="clip-warning"><TriangleAlert size={13} aria-hidden /><span>Le contrôle final n'a pas été fait : compare avec l'original avant de l'effacer.</span></p>}
      {j.state === "done" && <div role="status">{preparing ? <small>Préparation de la lecture. {watching ? "La vidéo s'ouvrira ici." : ""} Tu peux déjà télécharger le fichier.</small>
        : play === "failed" ? <p className="clip-warning"><TriangleAlert size={13} aria-hidden /><span>{j.play!.error ?? "La lecture n'a pas pu être préparée."} Le téléchargement marche toujours.</span></p>
        : unread ? <p className="clip-warning"><TriangleAlert size={13} aria-hidden /><span>La lecture s'est arrêtée. Réessaie, ou télécharge le fichier pour l'ouvrir avec ton lecteur habituel.</span></p> : null}</div>}
      {watching && source && !j.playable && j.container === "mkv" && <small>Copie pour la lecture, sans sous-titres. Le fichier à télécharger les garde.</small>}
      {can("retry") && <Lacking cost={again} />}
      {watching && source && <video className="upscale-player" src={source} controls autoPlay playsInline aria-label={title} onError={lost} />}
    </div>
    <span className="clip-actions">
      {can("pause") && <button type="button" className="button small" disabled={busy} onClick={() => act("pause")}><Pause size={14} aria-hidden />Pause</button>}
      {can("resume") && <button type="button" className="button small" disabled={busy} onClick={() => act("resume")}><Play size={14} aria-hidden />Reprendre</button>}
      {can("retry") && <button type="button" className="button small" disabled={busy || !online} aria-disabled={!!lacks(again) || undefined} onClick={() => { if (afford(again)) act(`retry${asked(agree(again))}`); }}><RefreshCw size={14} aria-hidden />Réessayer<Cost value={again} /></button>}
      {j.state === "done" && (j.playable || j.play) && <button type="button" className="button small" aria-expanded={watching && !!source} disabled={busy || preparing || !source && !online} onClick={watch}>{preparing ? <LoaderCircle size={14} className="spin" aria-hidden /> : watching && source ? <X size={14} aria-hidden /> : <Play size={14} aria-hidden />}{preparing ? "Préparation…" : watching && source ? "Fermer" : "Regarder"}</button>}
      {j.state === "done" && <a className="button small" href={`${file}?download=1`} download><Download size={14} aria-hidden />Télécharger</a>}
      {can("cancel") && <button type="button" className="icon-button" aria-label={`Annuler : ${title}`} title="Annuler" disabled={busy} onClick={() => setAsking("cancel")}><X size={16} /></button>}
      {can("delete") && <button type="button" className="icon-button" aria-label={`Supprimer : ${title}`} title="Supprimer" disabled={busy} onClick={() => setAsking("delete")}><Trash2 size={16} /></button>}
    </span>
    {asking === "cancel" && <CancelJob job={j} onClose={() => setAsking(undefined)} done={async () => { await reload(); settle(); }} />}
    {asking === "delete" && <Confirm title={j.state === "done" ? "Supprimer ce résultat ?" : "Retirer cette ligne ?"} action="Supprimer" onClose={() => setAsking(undefined)}
      text={j.state === "done" ? `La vidéo agrandie (${weight(r?.bytes ?? 0)}) est effacée du serveur. C'est définitif. Ta vidéo d'origine reste là.` : j.state === "failed" && j.chunks_done ? "Ce qui était déjà calculé est effacé avec elle. Ta vidéo d'origine reste là." : "Ta vidéo d'origine reste là."}
      onConfirm={async () => { await attempt(() => call("DELETE", `upscales/jobs/${j.id}`)); await reload(); settle(); }} />}
  </li>;
}
