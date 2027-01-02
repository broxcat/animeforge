/** Réglages d'un agrandissement : modèle, résolution, options, puis durée, poids et coût avant de lancer. */
import { Box, Check, ChevronDown, Info, LoaderCircle, ImageUpscale, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { about, call, seconds, weight, weights, type ApiError, type Estimate, type Size, type UpscaleDetail, type UpscaleJob, type UpscaleModel } from "../api";
import { DiskFull, useDisk } from "../disk";
import { useStore } from "../store";
import { decimal, GROUPS, nameOfModel, SIZES } from "../upscales";
import { Cost, Lacking, useCredits } from "./Credits";
import { cx, Dialog, Popover } from "./ui";

export interface Choices { model: string; resolution?: Size; denoise: number; keep: boolean }

/** Le menu des modèles, en deux groupes. Un modèle indisponible reste visible, avec sa raison. */
function ModelMenu({ models, value, estimate, onChange }: { models: UpscaleModel[]; value: string; estimate?: Estimate; onChange: (id: string) => void }) {
  const now = models.find((m) => m.id === value)!;
  return <Popover className="model-button" width="lg" label={`Modèle : ${now.name}. Changer`} button={<><Box size={18} aria-hidden /><span><b>{now.name}</b><small>{now.sentence}</small></span><ChevronDown size={16} aria-hidden /></>}>
    {(close) => <div role="menu" aria-label="Modèle" className="menu model-menu">{GROUPS.map((g) => <div key={g.id} role="group" aria-labelledby={`models-${g.id}`}><h3 id={`models-${g.id}`}>{g.label}</h3>
      {models.filter((m) => m.group === g.id).map((m) => { const f = estimate?.models[m.id], slow = m.slow || f?.warnings.some((w) => w.code === "slow"); return <button key={m.id} type="button" role="menuitemradio" aria-checked={m.id === value} aria-disabled={!!m.unavailable || undefined} className="menu-item"
        onClick={() => { if (!m.unavailable) { onChange(m.id); close(); } }}>
        <span className="menu-text"><span className="model-name">{m.name}</span><small>{m.unavailable ? `Indisponible : ${m.unavailable}` : m.sentence}</small>
          {!m.unavailable && (m.default || slow || f) && <span className="model-tags">{m.default && <span className="tag ok">{m.unconfirmed ? "Par défaut, à confirmer" : "Par défaut"}</span>}{slow && <span className="tag slow"><TriangleAlert size={11} aria-hidden />Lent</span>}{f && <small>{about(f.seconds)}</small>}</span>}</span>
        {m.id === value && <Check size={15} aria-hidden />}</button>; })}</div>)}</div>}</Popover>;
}

export function UpscaleSettings({ video: v, models, choices: c, set, estimate, stale, problem, again, launched }: {
  video: UpscaleDetail; models: UpscaleModel[]; choices: Choices; set: (change: Partial<Choices>) => void; estimate?: Estimate; stale: boolean; problem: string; again: () => void; launched: (job: UpscaleJob) => void;
}) {
  const { attempt, online } = useStore();
  const { lacks, afford, agree } = useCredits();
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [refusal, setRefusal] = useState(""); // refus pour la place du serveur : reste écrit près du bouton
  const { disk, clear } = useDisk(), full = disk?.level === "full";
  useEffect(() => setRefusal(""), [c.model, c.resolution, disk?.level, disk?.reliable]);
  const model = models.find((m) => m.id === c.model)!, f = estimate?.models[c.model], cost = estimate?.cost ?? 0;
  const impossible = v.resolutions.filter((r) => !r.possible && r.reason), slow = f?.warnings.find((w) => w.code === "slow") ?? (model.slow ? { code: "slow", text: "Ce modèle est lent." } : undefined);
  const notes = f?.warnings.filter((w) => w.code !== "slow") ?? [];
  const launch = async () => {
    setBusy(true); setRefusal("");
    if (!await clear()) { setBusy(false); setAsking(false); return; }
    const job = await attempt(() => call<UpscaleJob>("POST", `upscales/${v.id}/renders`, { model: c.model, resolution: c.resolution, denoise: model.denoise ? c.denoise : undefined, keep_colors: c.keep, cost: agree(cost) })
      .catch((e: ApiError) => { if (!e.data?.pool) throw e; setRefusal(e.message); return undefined; }));
    setBusy(false); setAsking(false);
    if (job) launched(job); else again(); // refusé : le prix ou la place ont pu changer
  };
  const blocked = !c.resolution || !f || stale || busy || !online || !f.enough_room;
  const summary = !c.resolution ? "Rien à agrandir" : f && !f.enough_room ? "Pas assez de place" : f ? `${about(f.seconds)} · ${weights(f, true)}` : problem ? "Estimation impossible" : "Estimation en cours…";
  return <section className="card upscale-settings" aria-label="Réglages">
    <div className="field"><span>Modèle</span><ModelMenu models={models} value={c.model} estimate={stale ? undefined : estimate} onChange={(id) => set({ model: id })} /></div>
    <div className="field"><span id="size-label">Résolution</span><div className="size-choice" role="group" aria-labelledby="size-label">
      {v.resolutions.map((r) => <button key={r.id} type="button" aria-pressed={r.id === c.resolution} disabled={!r.possible} onClick={() => set({ resolution: r.id })}><b>{SIZES[r.id]}</b><small>{r.width ? `${r.width}×${r.height}` : "indisponible"}</small></button>)}</div>
      {impossible.map((r) => <small key={r.id}>{r.reason}</small>)}</div>
    {model.denoise && <label className="field"><span className="with-value">Débruitage<b>{decimal(c.denoise)}</b></span>
      <input type="range" className="range" min={model.denoise.min} max={model.denoise.max} step={.05} value={c.denoise} aria-valuetext={decimal(c.denoise)} onChange={(e) => set({ denoise: Number(e.target.value) })} />
      <small>Bas : garde le grain. Haut : lisse davantage.</small></label>}
    <label className="toggle keep-colors"><input type="checkbox" checked={c.keep} onChange={(e) => set({ keep: e.target.checked })} /><span>Garder les couleurs d'origine<small>Le modèle redessine les traits, les couleurs viennent de ta vidéo.</small></span></label>
    {c.resolution && <div className={cx("forecast", stale && "stale")} aria-busy={stale}>
      {problem ? <p className="form-error" role="alert">{problem} <button type="button" className="button small" onClick={again}>Réessayer</button></p> : f && estimate ? <>
        <dl><dt>Durée du calcul</dt><dd><b>{about(f.seconds)}</b></dd>
          {f.preparation_seconds > 0 && <><dt>dont préparation de la carte</dt><dd>{about(f.preparation_seconds)}</dd></>}
          {estimate.starts_in > 0 && <><dt>Attente avant de commencer</dt><dd>{about(estimate.starts_in)}</dd></>}
          <dt>Taille du fichier</dt><dd>{weights(f)}</dd><dt>Format</dt><dd className="no-wrap">{estimate.width}×{estimate.height}, .{estimate.container}</dd></dl>
        <ul className="forecast-notes">
          {!f.enough_room && <li className="bad-text"><TriangleAlert size={13} aria-hidden /><span>{f.room_reason ?? "Pas assez de place. Supprime des vidéos ou des résultats."} Ce calcul a besoin de {weight(f.work_bytes)}.</span></li>}
          {f.preparation_seconds > 0 && <li><Info size={13} aria-hidden /><span>La carte se prépare une seule fois pour cette taille : les suivantes iront plus vite.</span></li>}
          {!f.measured && <li><Info size={13} aria-hidden /><span>Durée calculée d'après d'autres tailles, pas encore mesurée pour celle-ci.</span></li>}
          {estimate.container_reason && <li><Info size={13} aria-hidden /><span>{estimate.container_reason}</span></li>}
          {slow && <li className="warn"><TriangleAlert size={13} aria-hidden /><span>{slow.text}</span></li>}
          {notes.map((w) => <li key={w.code}><Info size={13} aria-hidden /><span>{w.text}</span></li>)}</ul></> : <p className="muted">Estimation en cours…</p>}</div>}
    <div className="launch"><div><p className="launch-summary"><b>{nameOfModel(models, c.model)}</b><small>{c.resolution && `${SIZES[c.resolution]} · `}{summary}</small></p>{refusal && !full ? <p className="lacks" role="alert"><TriangleAlert size={13} aria-hidden /><span>{refusal}</span></p> : <DiskFull />}<Lacking cost={cost} /></div>
      <button type="button" className="button primary" disabled={blocked} aria-disabled={!!lacks(cost) || full || undefined} onClick={() => { if (afford(cost)) { if (slow) setAsking(true); else launch(); } }}>
        {busy ? <LoaderCircle size={16} className="spin" aria-hidden /> : <ImageUpscale size={16} aria-hidden />}Agrandir<Cost value={cost} /></button></div>
    {asking && f && <Dialog title="Ce modèle est lent" onClose={() => setAsking(false)}>
      <p>Avec <b>{model.name}</b>, cette vidéo demande <b>{about(f.seconds)}</b> de calcul{f.seconds >= 3600 && estimate ? `, pour ${seconds(v.info!.duration_s)} de vidéo` : ""}.</p>
      <p className="muted">{slow?.text} Les images, les films et les voix passent entre deux morceaux, et tu peux mettre en pause sans rien perdre. Un essai de quelques secondes montre d'abord si la différence en vaut la peine.</p>
      <footer><button type="button" className="button" data-autofocus onClick={() => setAsking(false)}>Revenir</button><button type="button" className="button primary" disabled={busy} onClick={launch}>Lancer quand même<Cost value={cost} /></button></footer></Dialog>}
  </section>;
}
