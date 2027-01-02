/** Essayer de 1 à 4 modèles sur un extrait : choisir le moment, suivre, puis comparer. */
import { CircleCheck, Clock, FlaskConical, LoaderCircle, Thermometer, TriangleAlert, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { about, call, many, type Estimate, type Sample, type SampleItem, type Size, type UpscaleDetail, type UpscaleShelf } from "../api";
import { go } from "../router";
import { DiskFull, useDisk } from "../disk";
import { useStore } from "../store";
import { clock, nameOfModel, percent, PREPARING, SIZES } from "../upscales";
import { Cost, Lacking, useCredits } from "./Credits";
import { UpscaleCompare } from "./UpscaleCompare";
import { cx } from "./ui";

export function UpscaleSample({ video: v, shelf, estimate, model, resolution, denoise, keep, onChoose, reload, refresh }: {
  video: UpscaleDetail; shelf: UpscaleShelf; estimate?: Estimate; model: string; resolution?: Size; denoise: number | null; keep: boolean; onChoose: (model: string) => void; reload: () => Promise<void>; refresh: () => Promise<void>;
}) {
  const s = v.sample, running = !!s?.actions.includes("cancel"), some = !!s?.items.some((i) => i.state === "done") && s.original.state === "done";
  const [again, setAgain] = useState(false);
  const title = useRef<HTMLHeadingElement>(null);
  const known = useRef(s?.id);
  useEffect(() => { if (known.current !== s?.id) setAgain(false); known.current = s?.id; }, [s?.id]);
  const setup = !s || again && !running;
  const turn = (on: boolean) => { flushSync(() => setAgain(on)); title.current?.focus({ preventScroll: true }); };
  return <section className="card upscale-sample" aria-labelledby="sample-title">
    <header><h2 ref={title} tabIndex={-1} id="sample-title">{setup ? "Essayer avant de lancer" : running ? "Essai en cours" : "Comparer"}</h2>
      {s && !running && <button type="button" className="button small" onClick={() => turn(!again)}>{again ? "Revenir à la comparaison" : <><FlaskConical size={14} aria-hidden />Nouvel essai</>}</button>}</header>
    {setup ? <Setup key={v.id} video={v} shelf={shelf} estimate={estimate} model={model} resolution={resolution} denoise={denoise} keep={keep} replaces={!!s} done={async () => { await Promise.all([reload(), refresh()]); turn(false); }} />
      : <>{some && <UpscaleCompare sample={s} models={shelf.models} chosen={model} onChoose={onChoose} />}
        <Items sample={s} shelf={shelf} running={running} reload={async () => { await Promise.all([reload(), refresh()]); title.current?.focus({ preventScroll: true }); }} />
        <p className="muted small-text">Extrait de {Math.round(s.seconds)} s, à partir de {clock(s.start_s)}, en {SIZES[s.resolution]} ({s.width}×{s.height}), sans le son. {running ? "" : "Il reste ici jusqu'au prochain essai."}</p></>}
  </section>;
}

/** Choisir où commence l'extrait, et les modèles. */
function Setup({ video: v, shelf, estimate, model, resolution, denoise, keep, replaces, done }: {
  video: UpscaleDetail; shelf: UpscaleShelf; estimate?: Estimate; model: string; resolution?: Size; denoise: number | null; keep: boolean; replaces: boolean; done: () => Promise<void>;
}) {
  const { attempt, online } = useStore();
  const { lacks, afford, agree } = useCredits();
  const { disk, clear } = useDisk();
  const { limits, active_sample: other } = shelf, total = v.info!.duration_s, length = Math.min(limits.sample_seconds, total), latest = Math.max(0, total - length);
  const [start, setStart] = useState(() => Math.floor(Math.min(latest, total / 3)));
  const [shown, setShown] = useState(start); // l'image suit le curseur une fois posé
  const [picked, setPicked] = useState<string[]>(() => [model]);
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const chosen = touched ? picked : [model]; // tant qu'on n'a rien touché, l'essai suit le modèle choisi
  useEffect(() => { const t = setTimeout(() => setShown(start), 250); return () => clearTimeout(t); }, [start]);
  const usable = shelf.models.filter((m) => !m.unavailable), full = chosen.length >= limits.sample_models;
  const flip = (id: string) => { setTouched(true); setPicked(chosen.includes(id) ? chosen.filter((c) => c !== id) : [...chosen, id]); };
  const time = estimate ? chosen.reduce((sum, id) => sum + (estimate.models[id]?.sample_seconds ?? 0), 0) : 0, cost = limits.sample_cost;
  const send = async () => {
    if (!afford(cost)) return;
    setBusy(true);
    if (!await clear()) { setBusy(false); return; }
    const made = await attempt(() => call<Sample>("POST", `upscales/${v.id}/samples`, { models: usable.filter((m) => chosen.includes(m.id)).map((m) => m.id), resolution, start_s: start, denoise: denoise ?? undefined, keep_colors: keep, cost: agree(cost) }));
    setBusy(false);
    if (made) await done();
  };
  const blocked = !resolution || !chosen.length || busy || !online || !!other;
  return <form className="sample-setup" onSubmit={(e) => { e.preventDefault(); if (!blocked) send(); }}>
    <div className="sample-frame" style={{ "--ratio": v.info!.display_width / v.info!.display_height } as React.CSSProperties}><img src={`/api/upscales/${v.id}/frame?at=${shown}`} alt={`Image de la vidéo à ${clock(shown)}`} /></div>
    {latest > 0 ? <label className="sample-start"><span>Début de l'extrait</span><input type="range" className="range" min={0} max={Math.floor(latest)} step={1} value={start} aria-valuetext={clock(start)} onChange={(e) => setStart(Number(e.target.value))} /><b>{clock(start)}</b></label>
      : <p className="muted small-text">La vidéo dure moins de {limits.sample_seconds} s : elle est essayée en entier.</p>}
    <fieldset className="sample-models"><legend>Modèles à comparer, {limits.sample_models} au plus</legend>
      <div>{usable.map((m) => { const on = chosen.includes(m.id); return <label key={m.id} className={cx("sample-model", on && "on", !on && full && "off")}>
        <input type="checkbox" checked={on} disabled={!on && full} onChange={() => flip(m.id)} /><span>{m.name}<small>{estimate?.models[m.id] ? about(estimate.models[m.id].sample_seconds) : " "}</small></span></label>; })}</div></fieldset>
    {other && <p className="warn-line" role="status"><Clock size={14} aria-hidden /><span>Un essai est déjà en cours{other.video === v.id ? "." : <> sur une autre vidéo. <a href={`/agrandir/${other.video}`} onClick={(e) => { e.preventDefault(); go(`/agrandir/${other.video}`); }}>Le voir</a></>}</span></p>}
    <DiskFull /><Lacking cost={cost} />
    <div className="sample-go"><small>{[time > 0 && `${about(time)} de calcul`, replaces && "remplace l'essai précédent"].filter(Boolean).join(" · ")}</small>
      <button className="button" disabled={blocked} aria-disabled={!!lacks(cost) || disk?.level === "full" || undefined}>{busy ? <LoaderCircle size={15} className="spin" aria-hidden /> : <FlaskConical size={15} aria-hidden />}Essayer {Math.round(length)} s{chosen.length > 1 && `, ${many(chosen.length, "modèle")}`}<Cost value={cost} /></button></div>
  </form>;
}

const TEXT = { queued: "En file", running: "En cours", pausing: "En cours", paused: "En pause", done: "Prêt", failed: "En échec", cancelled: "Annulé" };
function Items({ sample: s, shelf, running, reload }: { sample: Sample; shelf: UpscaleShelf; running: boolean; reload: () => Promise<void> }) {
  const { attempt } = useStore();
  const [busy, setBusy] = useState(false);
  const rows: (Pick<SampleItem, "state" | "error"> & Partial<SampleItem> & { name: string })[] = [
    ...(s.original.state === "done" ? [] : [{ ...s.original, name: "Original" }]), ...s.items.filter((i) => running || i.state !== "done").map((i) => ({ ...i, name: nameOfModel(shelf.models, i.model) }))];
  if (!rows.length) return null;
  return <div className="sample-items"><ul>{rows.map((i) => {
    const hot = i.phase === "thermal", Icon = i.state === "done" ? CircleCheck : i.state === "failed" ? TriangleAlert : hot ? Thermometer : i.state === "running" ? LoaderCircle : Clock;
    const part = i.state === "running" && i.phase === "upscaling" && i.done && i.total ? `, ${percent(i.done, i.total)} %` : "";
    return <li key={i.name} className={i.state}><Icon size={15} className={cx(Icon === LoaderCircle && "spin")} aria-hidden /><b>{i.name}</b><span>{i.error ?? i.waiting ?? `${i.state === "running" ? i.phase === "upscaling" && i.done === 0 ? PREPARING : i.step ?? TEXT.running : TEXT[i.state]}${part}`}</span></li>;
  })}</ul>
    {running && <button type="button" className="button small" disabled={busy} onClick={async () => { setBusy(true); await attempt(() => call("POST", `upscales/samples/${s.id}/cancel`)); await reload(); setBusy(false); }}><X size={14} aria-hidden />Annuler l'essai</button>}</div>;
}
