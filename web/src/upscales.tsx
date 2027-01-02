/** Agrandir (AF-35) : liste, vidéo et avancement tenus à jour en direct, estimation, et les mots de l'écran. */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { call, many, type ApiError, type Estimate, type Size, type UpscaleDetail, type UpscaleJob, type UpscaleLive, type UpscaleModel, type UpscaleShelf, type UpscaleVideo } from "./api";
import { listen, type Tone } from "./films";

export const SIZES: Record<Size, string> = { "1080p": "1080p", "1440p": "1440p", "4k": "4K" };
export const GROUPS = [{ id: "anime", label: "Anime" }, { id: "real", label: "Images réelles" }] as const;
export const ORIGINAL = "original";
export const nameOfModel = (models: UpscaleModel[], id: string) => id === ORIGINAL ? "Original" : models.find((m) => m.id === id)?.name ?? id;
export const decimal = (value: number) => value.toLocaleString("fr-FR", { maximumFractionDigits: 3 });
/** La cadence arrive en fraction exacte : 24000/1001. */
export const rate = (fps: string) => { const [a, b = 1] = fps.split("/").map(Number); return a / b; };
export const perSecond = (fps: string) => `${decimal(Math.round(rate(fps) * 1000) / 1000)} images/s`;
/** 23:40, ou 2:03:07. */
export function clock(value: number) {
  const s = Math.floor(value), pad = (n: number) => String(n).padStart(2, "0"), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
}
export const percent = (part: number, whole: number) => whole ? Math.min(100, Math.floor(part / whole * 100)) : 0;
export const active = (j: { state: string }) => ["queued", "running", "pausing", "paused"].includes(j.state);
/** Réglages d'un calcul qui s'écartent du modèle seul. */
export const options = (j: { denoise: number | null; keep_colors: boolean }) => [j.denoise !== null && `débruitage ${decimal(j.denoise)}`, j.keep_colors && "couleurs d'origine"].filter(Boolean) as string[];

/** Avant la première image, rien ne se calcule encore : jamais « Agrandissement, 0 % ». */
export const PREPARING = "Préparation de la carte";
/** L'état d'un calcul en quelques mots. Le code vient de `phase`, jamais du texte. */
export function jobLabel(j: UpscaleJob): { tone: Tone; text: string } {
  const done = percent(j.frames_done, j.frames_total);
  switch (j.state) {
    case "queued": return { tone: "wait", text: j.phase === "card" ? "Attend la carte" : j.phase === "disk" ? "Attend de la place" : j.phase === "yielding" ? "Laisse passer un rendu" : "En file" };
    case "running": return j.phase === "assembling" ? { tone: "run", text: "Assemblage du fichier" } : j.phase === "preparing" || j.phase === "upscaling" && !j.frames_done ? { tone: "run", text: PREPARING } : j.phase === "upscaling" ? { tone: "run", text: `Agrandissement, ${done} %` } : j.phase === "thermal" ? { tone: "wait", text: j.step ?? "Pause, carte trop chaude" } : { tone: "run", text: j.step ?? "En cours" };
    case "pausing": return { tone: "wait", text: "Pause demandée" };
    case "paused": return { tone: "off", text: `En pause à ${done} %` };
    case "done": return { tone: "ok", text: "Terminé" };
    case "failed": return { tone: "bad", text: "En échec" };
    case "cancelled": return { tone: "off", text: "Annulé" };
  }
}
export function videoLabel(v: UpscaleVideo): { tone: Tone; text: string } {
  if (v.state === "uploading") return { tone: "off", text: v.received < v.size ? "Dépôt interrompu" : "Dépôt à terminer" };
  if (v.state === "checking") return { tone: "run", text: `Contrôle du fichier${v.progress ? `, ${Math.floor(v.progress * 100)} %` : ""}` };
  if (v.state === "refused") return { tone: "bad", text: "Refusée" };
  if (v.current && (active(v.current) || v.current.state === "failed")) return jobLabel(v.current);
  if (v.busy) return { tone: "run", text: "Essai en cours" };
  return v.results ? { tone: "ok", text: many(v.results, "résultat") } : { tone: "off", text: "Prête" };
}

const merge = (j: UpscaleJob, d: UpscaleLive): UpscaleJob => j.id === d.job && active(j) ? { ...j, phase: d.phase, step: d.step, frames_done: d.frames_done, frames_total: d.frames_total, elapsed: d.elapsed, remaining_s: d.remaining_s } : j;

/** Les avancements reçus pendant une lecture : la réponse, partie avant eux, ne doit pas les effacer. */
function useLate() {
  const late = useRef(new Map<string, { at: number; d: UpscaleLive }>());
  return useMemo(() => ({
    keep: (d: UpscaleLive) => { late.current.set(`${d.job} ${d.model}`, { at: performance.now(), d }); },
    since: (start: number) => [...late.current.values()].filter((l) => l.at >= start).map((l) => l.d),
  }), []);
}
const inShelf = (s: UpscaleShelf, d: UpscaleLive): UpscaleShelf => ({ ...s, videos: s.videos.map((v) => v.id === d.id && v.current ? { ...v, current: merge(v.current, d) } : v) });
const inVideo = (v: UpscaleDetail, d: UpscaleLive): UpscaleDetail => d.id !== v.id ? v : { ...v, renders: v.renders.map((j) => merge(j, d)),
  sample: v.sample?.id === d.job ? { ...v.sample, items: v.sample.items.map((i) => i.model === d.model ? { ...i, phase: d.phase, step: d.step, done: d.frames_done, total: d.frames_total } : i) } : v.sample };

/** Relit après un événement, une fois pour toute une rafale. */
function useFresh(load: () => void, names: Record<string, (data: any) => boolean>, live: (d: UpscaleLive) => void) {
  const now = useRef({ names, live });
  now.current = { names, live };
  useEffect(() => {
    let timer = 0;
    load();
    const soon = () => { clearTimeout(timer); timer = window.setTimeout(load, 200); };
    const stop = listen({ reconnected: load, upscale_live: (d) => now.current.live(d),
      ...Object.fromEntries(Object.keys(names).map((name) => [name, (data: any) => { if (now.current.names[name](data)) soon(); }])) });
    return () => { clearTimeout(timer); stop(); };
  }, [load]); // eslint-disable-line
}

export function useUpscales() {
  const [shelf, setShelf] = useState<UpscaleShelf>();
  const [error, setError] = useState("");
  const serial = useRef(0), late = useLate();
  const reload = useCallback(async () => {
    const mine = ++serial.current, start = performance.now();
    try { const now = await call<UpscaleShelf>("GET", "upscales"); if (mine === serial.current) { setShelf(late.since(start).reduce(inShelf, now)); setError(""); } }
    catch (e) { if (mine === serial.current) setError((e as Error).message); }
  }, []);
  const always = () => true;
  useFresh(reload, { upscale: always, upscale_removed: always, upscale_preparation: always }, (d) => { late.keep(d); setShelf((s) => s && inShelf(s, d)); });
  return { shelf, error, reload };
}

/** Une vidéo, son essai et ses calculs. `gone` : supprimée, ou adresse inconnue. */
export function useUpscale(id: string) {
  const [video, setVideo] = useState<UpscaleDetail>();
  const [error, setError] = useState("");
  const [gone, setGone] = useState(false);
  const serial = useRef(0), late = useLate();
  const reload = useCallback(async () => {
    const mine = ++serial.current, start = performance.now();
    try { const now = await call<UpscaleDetail>("GET", `upscales/${encodeURIComponent(id)}`); if (mine === serial.current) { setVideo(late.since(start).reduce(inVideo, now)); setError(""); } }
    catch (e) { if (mine !== serial.current) return; if ((e as ApiError).status === 404) setGone(true); else setError((e as Error).message); }
  }, [id]);
  useFresh(reload, { upscale: (d) => d.id === id, upscale_removed: (d) => d.id === id }, (d) => { if (d.id !== id) return; late.keep(d); setVideo((v) => v && inVideo(v, d)); });
  return { video, error, gone, reload };
}

/** Durée, poids et coût de tous les modèles, pour ces réglages. L'ancienne estimation reste affichée, grisée, pendant la nouvelle. */
export function useEstimate(id: string, resolution: Size | undefined, denoise: number | null, keep: boolean) {
  const key = JSON.stringify({ resolution, denoise: denoise ?? undefined, keep_colors: keep });
  const [state, setState] = useState<{ key: string; estimate?: Estimate; error: string }>({ key: "", error: "" });
  const [turn, setTurn] = useState(0);
  const again = useCallback(() => setTurn((n) => n + 1), []);
  useEffect(() => {
    if (!resolution) return;
    let off = false;
    const timer = setTimeout(async () => {
      try { const estimate = await call<Estimate>("POST", `upscales/${id}/estimate`, JSON.parse(key)); if (!off) setState({ key, estimate, error: "" }); }
      catch (e) { if (!off) setState({ key, error: (e as Error).message }); }
    }, 150);
    return () => { off = true; clearTimeout(timer); };
  }, [id, key, resolution, turn]);
  useEffect(() => { // prix, carte ou file changés
    let timer = 0;
    const soon = () => { clearTimeout(timer); timer = window.setTimeout(again, 400); };
    const stop = listen({ reconnected: soon, recount: soon, credits: (d) => { if (d.prices) soon(); }, upscale: (d) => { if (d.id === id) soon(); } });
    return () => { clearTimeout(timer); stop(); };
  }, [id, again]);
  return { estimate: state.estimate, error: state.key === key ? state.error : "", stale: state.key !== key, again };
}
