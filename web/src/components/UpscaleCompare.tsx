/** Comparaison au curseur : deux rendus du même extrait, superposés. À la souris, au doigt et au clavier. */
import { Check, ChevronDown, LoaderCircle, Maximize, Pause, Play, StepBack, StepForward } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import type { Sample, UpscaleModel } from "../api";
import { clock, nameOfModel, options, ORIGINAL, rate } from "../upscales";
import { cx, Menu, Popover, Segmented } from "./ui";

const clamp = (v: number, low: number, high: number) => Math.min(high, Math.max(low, v));
type Zoom = "1" | "2" | "4";

export function UpscaleCompare({ sample: s, models, chosen, onChoose }: { sample: Sample; models: UpscaleModel[]; chosen: string; onChoose: (model: string) => void }) {
  const ready = [...(s.original.state === "done" ? [ORIGINAL] : []), ...s.items.filter((i) => i.state === "done").map((i) => i.model)];
  const [pick, setPick] = useState({ left: "", right: "" });
  // Un côté plus disponible (nouvel essai) revient à son choix de départ.
  const left = ready.includes(pick.left) ? pick.left : ready[0], right = ready.includes(pick.right) ? pick.right : ready.find((r) => r !== left) ?? ready[0];
  const [at, setAt] = useState(50);
  const [zoom, setZoom] = useState<Zoom>("1");
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [moving, setMoving] = useState(false); // vidéos demandées : avant, deux images fixes suffisent
  const [playing, setPlaying] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const [time, setTime] = useState(s.seconds / 2);
  const stage = useRef<HTMLDivElement>(null), frame = useRef<HTMLDivElement>(null), a = useRef<HTMLVideoElement>(null), b = useRef<HTMLVideoElement>(null);
  const fps = rate(s.fps), last = Math.max(0, s.frames - 1), z = Number(zoom), limit = (z - 1) / 2 * 100;
  const label = (side: string) => nameOfModel(models, side);
  const url = (side: string) => `/api/upscales/samples/${s.id}/${side}`;

  // Les deux vidéos avancent ensemble : la gauche suit la droite, et si l'une attend des données, l'autre attend aussi.
  useEffect(() => {
    if (!moving || !playing) return;
    let id = 0, stuck = false;
    const tick = () => {
      const l = a.current, r = b.current;
      id = requestAnimationFrame(tick);
      if (!l || !r) return;
      const ok = l.readyState >= 3 && r.readyState >= 3;
      if (ok === stuck) { stuck = !ok; setWaiting(!ok); }
      if (!ok) { l.pause(); r.pause(); return; }
      if (r.ended || l.ended) { l.currentTime = r.currentTime = 0; return; }
      const drift = l.currentTime - r.currentTime;
      if (Math.abs(drift) > .15) l.currentTime = r.currentTime;
      l.playbackRate = Math.abs(drift) > .25 / fps ? drift > 0 ? .95 : 1.05 : 1;
      if (l.paused) l.play().catch(() => setPlaying(false));
      if (r.paused) r.play().catch(() => setPlaying(false));
      setTime(r.currentTime);
    };
    tick();
    return () => { cancelAnimationFrame(id); setWaiting(false); a.current?.pause(); b.current?.pause(); };
  }, [moving, playing, fps, left, right]);
  // À l'arrêt aussi : tant qu'un côté cherche son image, les deux peuvent différer. Il faut le dire.
  useEffect(() => {
    if (!moving || playing) return;
    let id = 0, since = 0;
    const look = (now: number) => {
      id = requestAnimationFrame(look);
      const late = [a.current, b.current].some((v) => v && !v.error && (v.seeking || v.readyState < 2));
      since = late ? since || now : 0;
      setWaiting(late && now - since > 150);
    };
    id = requestAnimationFrame(look);
    return () => { cancelAnimationFrame(id); setWaiting(false); };
  }, [moving, playing, left, right]);
  /** À l'arrêt, les deux côtés montrent exactement la même image. */
  const seek = (to: number) => {
    const n = clamp(Math.round(to * fps - .5), 0, last), t = (n + .5) / fps;
    setMoving(true); setTime(t);
    for (const v of [a.current, b.current]) if (v) v.currentTime = t;
  };
  const toggle = () => { if (playing) { setPlaying(false); seek(b.current?.currentTime ?? time); } else { setMoving(true); setPlaying(true); } };
  const step = (by: number) => { setPlaying(false); seek((Math.floor(time * fps) + by + .5) / fps); };
  const placed = (v: HTMLVideoElement | null) => { if (v && !playing) v.currentTime = time; };

  const grab = useRef<{ pan: boolean; x: number; y: number; from: { x: number; y: number } }>(null);
  const slide = (x: number) => { const r = frame.current!.getBoundingClientRect(); setAt(clamp((x - r.left) / r.width * 100, 0, 100)); };
  const down = (e: PointerEvent) => {
    if (e.button) return;
    const onHandle = !!(e.target as HTMLElement).closest(".wipe-handle");
    grab.current = { pan: z > 1 && !onHandle, x: e.clientX, y: e.clientY, from: pan };
    frame.current!.setPointerCapture(e.pointerId);
    if (!grab.current.pan) slide(e.clientX);
  };
  const move = (e: PointerEvent) => {
    const g = grab.current;
    if (!g) return;
    if (!g.pan) return slide(e.clientX);
    const r = frame.current!.getBoundingClientRect();
    shift(g.from.x + (e.clientX - g.x) / r.width * 100, g.from.y + (e.clientY - g.y) / r.height * 100);
  };
  const shift = (x: number, y: number) => setPan({ x: clamp(x, -limit, limit), y: clamp(y, -limit, limit) });
  const handleKeys = (e: KeyboardEvent) => {
    const to = { ArrowLeft: at - 2, ArrowDown: at - 2, ArrowRight: at + 2, ArrowUp: at + 2, PageDown: at - 10, PageUp: at + 10, Home: 0, End: 100 }[e.key];
    if (to !== undefined) { e.preventDefault(); e.stopPropagation(); setAt(clamp(to, 0, 100)); }
  };
  const panKeys = (e: KeyboardEvent) => {
    const to = { ArrowLeft: [10, 0], ArrowRight: [-10, 0], ArrowUp: [0, 10], ArrowDown: [0, -10] }[e.key];
    if (to && z > 1 && e.target === e.currentTarget) { e.preventDefault(); shift(pan.x + to[0], pan.y + to[1]); }
  };
  const changeZoom = (v: Zoom) => { const l = (Number(v) - 1) / 2 * 100; setZoom(v); setPan((p) => ({ x: clamp(p.x, -l, l), y: clamp(p.y, -l, l) })); };

  const layer = (side: string, video: typeof a, clip?: string) => <div className="wipe-layer" style={{ clipPath: clip }}>
    <div className="wipe-media" style={{ transform: `translate(${pan.x}%, ${pan.y}%) scale(${z})` }}>
      <img key={`${s.id}${side}`} src={`${url(side)}/still`} alt="" draggable={false} />
      {moving && <video key={url(side)} ref={video} src={url(side)} muted playsInline preload="auto" onLoadedMetadata={(e) => placed(e.currentTarget)} />}
    </div></div>;
  const choice = (which: "left" | "right", side: string) => <Popover className="wipe-name" width="lg" label={`${which === "left" ? "À gauche" : "À droite"} : ${label(side)}. Changer`} button={<><span>{label(side)}</span><ChevronDown size={14} aria-hidden /></>}>
    {(close) => <Menu label={which === "left" ? "À gauche" : "À droite"} close={close} items={ready.map((r) => ({ id: r, label: label(r), checked: r === side, note: r === ORIGINAL ? "Le même extrait, agrandi sans modèle" : options(s.items.find((i) => i.model === r)!).join(", ") || undefined,
      run: () => setPick(r === (which === "left" ? right : left) ? { left: right, right: left } : { left, right, [which]: r }) }))} />}</Popover>;
  const target = right === ORIGINAL ? left : right;

  return <div ref={stage} className="wipe" style={{ "--ratio": s.width / s.height } as React.CSSProperties}>
    <div className="wipe-head">{choice("left", left)}{choice("right", right)}</div>
    <div ref={frame} className={cx("wipe-frame", z > 1 && "zoomed")} role="group" tabIndex={z > 1 ? 0 : -1} aria-label={z > 1 ? "Image agrandie : les flèches la déplacent" : "Comparaison"}
      onPointerDown={down} onPointerMove={move} onPointerUp={() => { grab.current = null; }} onPointerCancel={() => { grab.current = null; }} onKeyDown={panKeys}>
      {layer(right, b)}{layer(left, a, `inset(0 ${100 - at}% 0 0)`)}
      <div className="wipe-handle" role="slider" tabIndex={0} aria-label="Curseur de comparaison" aria-orientation="horizontal" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(at)}
        aria-valuetext={`${label(left)} sur ${Math.round(at)} %, ${label(right)} sur ${100 - Math.round(at)} %`} style={{ left: `${at}%` }} onKeyDown={handleKeys}><i aria-hidden /></div>
      {waiting && <LoaderCircle size={28} className="spin wipe-wait" role="status" aria-label="Chargement des vidéos" />}
    </div>
    <div className="wipe-tools">
      <button type="button" className="icon-button" aria-label={playing ? "Pause" : "Lire les deux"} title={playing ? "Pause" : "Lire les deux"} onClick={toggle}>{playing ? <Pause size={18} /> : <Play size={18} />}</button>
      <button type="button" className="icon-button" aria-label="Image précédente" title="Image précédente" onClick={() => step(-1)}><StepBack size={16} /></button>
      <button type="button" className="icon-button" aria-label="Image suivante" title="Image suivante" onClick={() => step(1)}><StepForward size={16} /></button>
      <input type="range" className="range" min={0} max={s.seconds} step="any" value={Math.min(time, s.seconds)} aria-label="Place dans l'extrait" aria-valuetext={`${Math.round(time * 10) / 10} s`}
        onKeyDown={(e) => { const by = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[e.key]; if (by) { e.preventDefault(); step(by * Math.round(fps / 2)); } }}
        onChange={(e) => { setPlaying(false); seek(Number(e.target.value)); }} />
      <small className="wipe-time">{clock(s.start_s + time)}</small>
      <Segmented<Zoom> label="Zoom" value={zoom} onChange={changeZoom} options={[{ id: "1", label: "Entière" }, { id: "2", label: "×2" }, { id: "4", label: "×4" }]} />
      {document.fullscreenEnabled && <button type="button" className="icon-button" aria-label="Plein écran" title="Plein écran" onClick={() => document.fullscreenElement ? document.exitFullscreen() : stage.current!.requestFullscreen()}><Maximize size={16} /></button>}
    </div>
    {target && target !== ORIGINAL && (target === chosen ? <p className="wipe-chosen"><Check size={14} aria-hidden />{label(target)} est le modèle choisi pour la vidéo entière.</p>
      : <button type="button" className="button wipe-choose" onClick={() => onChoose(target)}><Check size={15} aria-hidden />Choisir {label(target)}</button>)}
  </div>;
}
