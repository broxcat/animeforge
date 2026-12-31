/** Barre du film : où on en est, ce qui est attendu, et la seule action principale de l'écran. */
import { ArrowRight, Check, CircleCheck, CircleSlash, Clock, Download, Eye, LoaderCircle, Pause, Play, RefreshCw, RotateCcw, TriangleAlert, X, type LucideIcon } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import { about, many, takeFile, type FilmDetail } from "../api";
import { useStore } from "../store";
import { ahead, Elapsed, entryName, heldBy, stepOf, toChoose, useFilms, type FilmActions, type Tone } from "../films";
import { Cost, useCredits } from "./Credits";
import { CancelDialog } from "./Queue";
import { cx } from "./ui";

interface Guide { tone: Tone; icon: LucideIcon; title: string; text: React.ReactNode; action?: { label: string; icon: LucideIcon; run: () => unknown; href?: string; cost?: number } }

export function FilmBar({ film: f, actions, choose }: { film: FilmDetail; actions: FilmActions; choose: () => void }) {
  const { queue } = useFilms();
  const { admin } = useStore(), { pays, lacks, afford, agree } = useCredits();
  const [busy, setBusy] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const at = ahead(queue, (e) => e.film === f.id);
  const due = pays && f.stage === "images" ? f.approval_cost ?? 0 : 0; // des vidéos à refaire après un changement d'image
  const active = f.state === "queued" || f.state === "running";
  const left = toChoose(f.plans).length;
  const plan = f.live?.shot ? f.plans.findIndex((p) => p.id === f.live!.shot) + 1 : 0;
  const e = f.estimate;
  const next = e ? about(e.next_stop) : "";

  const guide = ((): Guide => {
    if (f.state === "done") return f.stale ? { tone: "you", icon: RefreshCw, title: "Le film ne suit plus tes choix", text: "Des vidéos ont changé depuis le montage. Le refaire prend quelques secondes.", action: { label: "Refaire le film", icon: RefreshCw, run: () => actions.assemble(f) } }
      : { tone: "ok", icon: CircleCheck, title: "Ton film est prêt", text: "Muet pour l'instant. Tu peux encore refaire ou choisir un plan.", action: { label: "Télécharger", icon: Download, run: () => {}, href: `${takeFile(f.film!)}?download=1` } };
    if (f.state === "cancelled") return { tone: "off", icon: CircleSlash, title: "Film annulé", text: "Ce qui était fini est gardé. Reprendre ne calcule que ce qui manque.", action: { label: "Reprendre", icon: Play, run: () => actions.resume(f) } };
    if (f.state === "blocked") return { tone: "bad", icon: TriangleAlert, title: "Le film ne peut pas continuer", text: `${f.error ?? "Un calcul a échoué."}${pays ? " Réessayer est gratuit." : ""}`, action: { label: "Réessayer", icon: RotateCcw, run: () => actions.resume(f) } };
    if (f.state === "waiting" && f.stage === "storyboard") return { tone: "you", icon: Eye, title: "Relis le storyboard", text: `Corrige ce qui ne va pas, puis valide. Ensuite : 3 images par plan${next && `, ${next}`}.`, action: { label: "Valider et lancer les images", icon: Check, run: () => actions.approve(f) } };
    if (f.state === "waiting") return left ? { tone: "you", icon: Eye, title: `${many(left, "image")} à choisir`, text: `Encore ${many(left, "plan")} sur ${f.plans.length} sans image choisie.`, action: { label: "Choisir les images", icon: ArrowRight, run: choose } }
      : { tone: "you", icon: Check, title: "Toutes les images sont choisies", text: lacks(due) || `${due ? "Tu as changé d'image : les vidéos à refaire se paient à la validation." : "Ensuite : une vidéo par plan, puis le film"}${due ? "" : next && `, ${next}`}${due ? "" : "."}`, action: { label: "Valider et lancer les vidéos", icon: Check, cost: due, run: () => afford(due) && actions.approve(f, agree(due)) } };
    if (queue.error && !admin) return { tone: "bad", icon: TriangleAlert, title: "Calcul arrêté", text: `${queue.error} Rien n'est perdu.` };
    if (queue.error) return { tone: "bad", icon: TriangleAlert, title: "La file est arrêtée", text: `${queue.error} Rien n'est perdu.`, action: { label: "Relancer la file", icon: Play, run: () => actions.queue(false) } };
    if (f.paused) return { tone: "off", icon: Pause, title: f.live ? "En pause après ce calcul" : "Film en pause", text: f.live ? `${stepOf(f.live)}${plan ? `, plan ${plan}` : ""} : ce calcul finit, puis le film attend.` : "Rien ne se calcule pour ce film tant que tu ne le reprends pas.", action: { label: "Reprendre", icon: Play, run: () => actions.pause(f, false) } };
    if (queue.paused && !admin) return { tone: "off", icon: Pause, title: "La file est en pause", text: f.live ? "Le calcul en cours finit. L'administrateur reprendra la file ensuite." : "L'administrateur la reprendra. Rien n'est perdu." };
    if (queue.paused) return { tone: "off", icon: Pause, title: "La file est en pause", text: f.live ? "Le calcul en cours finit, puis plus rien ne démarre." : "Aucun film ni aucune image ne démarre.", action: { label: "Reprendre la file", icon: Play, run: () => actions.queue(false) } };
    if (queue.waiting && at === 0) return { tone: "wait", icon: Clock, title: admin ? "La carte graphique est occupée" : "Calcul retardé", text: `${queue.waiting} Rien n'est perdu.` };
    const pick = f.stage === "images" && left > 0 ? { label: "Choisir les images", icon: ArrowRight, run: choose } : undefined;
    const held = heldBy(queue, at);
    if (f.state === "queued" && held) return { tone: "wait", icon: Clock, title: "En file, juste après l'étape en cours", text: `« ${entryName(held.entry)} » finit d'abord ce qui est commencé, dans ${about(held.seconds)}. Pour passer dès la fin du calcul en cours, mets « ${entryName(held.entry)} » en pause dans la file.`, action: pick };
    if (f.state === "queued") return { tone: "wait", icon: Clock, title: at > 0 ? `En file, ${many(at, "demande")} ${admin ? "avant" : "devant toi"}` : "En file, son tour arrive", text: [e && e.starts_in > 0 && `Début dans ${about(e.starts_in)}`, next && `${next} de calcul${f.auto || f.stage === "videos" || f.stage === "film" ? " jusqu'au film" : " jusqu'à ton accord"}`].filter(Boolean).join(", ") || "Tu peux fermer la page.", action: pick };
    const title = { storyboard: f.live?.kind === "shot" ? "Qwen4 réécrit un plan" : "Qwen4 écrit le storyboard", images: `Images clés, ${f.progress.done} sur ${f.progress.total}`, videos: `Vidéos, ${f.progress.done} sur ${f.progress.total}`, film: "Montage du film" }[f.stage];
    return { tone: "run", icon: LoaderCircle, title, action: pick, text: <>{f.live && <>{[plan ? `Plan ${plan}` : "", stepOf(f.live)].filter(Boolean).join(" · ")} · <Elapsed live={f.live} /></>}
      {next && <>{f.live && " · "}encore {next} {f.auto || f.stage === "videos" || f.stage === "film" ? "avant la fin du film" : "avant ton accord"}</>}</> };
  })();
  const { action } = guide;
  const run = async () => { setBusy(true); await action!.run(); setBusy(false); };
  const parts = f.progress.total;
  const within = f.live && f.live.max > 0 ? f.live.value / f.live.max : 0;
  const percent = parts > 0 ? Math.min(100, Math.round(100 * (f.progress.done + within) / parts)) : 0;

  const bar = useRef<HTMLElement>(null);
  useLayoutEffect(() => { // sa hauteur change avec le texte : la place réservée au défilement la suit
    const root = document.documentElement, watcher = new ResizeObserver(() => root.style.setProperty("--film-bar", `${bar.current!.offsetHeight}px`));
    watcher.observe(bar.current!);
    return () => { watcher.disconnect(); root.style.removeProperty("--film-bar"); };
  }, []);

  return <div className="bar-dock"><section ref={bar} className={cx("film-bar", guide.tone)} aria-label="État du film" tabIndex={-1}>
    <guide.icon size={20} className={cx("film-bar-icon", guide.tone === "run" && "spin")} aria-hidden />
    <div className="film-bar-text"><b role="status">{guide.title}{f.auto && active && <span className="tag">Sans arrêt</span>}</b><p title="Les temps sont des estimations, d'après les calculs déjà mesurés.">{guide.text}</p></div>
    <div className="film-bar-actions">
      {active && !f.paused && !queue.paused && !queue.error && <button type="button" className="icon-button" aria-label="Mettre ce film en pause" title="Mettre en pause : le calcul en cours finit" onClick={() => actions.pause(f, true)}><Pause size={17} /></button>}
      {active && <button type="button" className="icon-button" aria-label="Annuler ce film" title="Annuler" onClick={() => setCancelling(true)}><X size={18} /></button>}
      {action && (action.href ? <a className="button primary" href={action.href} download><action.icon size={16} aria-hidden />{action.label}</a>
        : <button key={action.label} type="button" className="button primary" disabled={busy} aria-disabled={!!lacks(action.cost ?? 0) || undefined} onClick={run}><action.icon size={16} aria-hidden />{action.label}{!!action.cost && <Cost value={action.cost} />}</button>)}
    </div>
    {guide.tone === "run" && f.stage !== "storyboard" && <div className="progress" role="progressbar" aria-label="Avancement de l'étape" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${percent}%` }} /></div>}
  </section>
    {cancelling && <CancelDialog entry={{ kind: "film", name: f.name }} onClose={() => setCancelling(false)} onConfirm={() => actions.cancel(f.id)} />}
  </div>;
}
