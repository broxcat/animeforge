/** Voix (AF-43) : liste et détail tenus à jour en direct, et écoute des extraits. Administrateur seulement. */
import { Pause, Play } from "lucide-react";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { call, emit, type ApiError, type Clip, type Lang, type VoiceDetail, type VoiceLive, type VoiceShelf, type VoiceStatistics } from "./api";
import { listen } from "./films";
import { cx } from "./components/ui";

export const LANGS: { id: Lang; label: string }[] = [{ id: "jpn", label: "VO japonais" }, { id: "fra", label: "VF" }];
export const langOf = (lang: Lang) => LANGS.find((l) => l.id === lang)?.label ?? lang;
export const decimal = (value: number) => value.toLocaleString("fr-FR", { maximumFractionDigits: 1 });
export const minutes = (value: number) => `${decimal(value)} min`;
/** Durée d'un extrait, à la dixième de seconde. */
export const short = (value: number) => `${decimal(value)} s`;
/** Place dans un clip : 3:07. */
export const clock = (value: number) => `${Math.floor(value / 60)}:${String(Math.floor(value % 60)).padStart(2, "0")}`;

/** Relit après un événement, une fois pour toute une rafale. */
function useFresh(load: () => Promise<void>, concerns: (id: string) => boolean) {
  const mine = useRef(concerns);
  mine.current = concerns;
  useEffect(() => {
    let timer = 0;
    load();
    const stop = listen({ reconnected: load, voice: ({ id }) => { if (mine.current(id)) { clearTimeout(timer); timer = window.setTimeout(load, 200); } } });
    return () => { clearTimeout(timer); stop(); };
  }, [load]);
}

export function useVoices() {
  const [shelf, setShelf] = useState<VoiceShelf>();
  const [error, setError] = useState("");
  const serial = useRef(0);
  const reload = useCallback(async () => {
    const mine = ++serial.current;
    try { const now = await call<VoiceShelf>("GET", "voices"); if (mine === serial.current) { setShelf(now); setError(""); } }
    catch (e) { if (mine === serial.current) setError((e as Error).message); }
  }, []);
  useFresh(reload, () => true);
  return { shelf, error, reload };
}

/** Une voix, ses clips, ses statistiques et le calcul en cours. `gone` : supprimée, ou adresse inconnue. */
export function useVoice(id: string) {
  const [voice, setVoice] = useState<VoiceDetail>();
  const [stats, setStats] = useState<VoiceStatistics>();
  const [statsError, setStatsError] = useState("");
  const [error, setError] = useState("");
  const [gone, setGone] = useState(false);
  const [live, setLive] = useState<VoiceLive | null>(null);
  const serial = useRef(0);
  const reload = useCallback(async () => {
    const mine = ++serial.current;
    try {
      const now = await call<VoiceDetail>("GET", `voices/${encodeURIComponent(id)}`);
      if (mine !== serial.current) return;
      setVoice(now); setError("");
      const counted = await call<VoiceStatistics>("GET", `voices/${encodeURIComponent(id)}/statistics`).catch((e: Error) => e);
      if (mine !== serial.current) return;
      if (counted instanceof Error) setStatsError(counted.message); else { setStats(counted); setStatsError(""); }
    } catch (e) {
      if (mine !== serial.current) return;
      if ((e as ApiError).status === 404) setGone(true); else setError((e as Error).message);
    }
  }, [id]);
  useFresh(reload, (changed) => changed === id);
  useEffect(() => listen({ voice_live: (d) => { if (d.id === id) setLive(d.step ? { ...d, receivedAt: performance.now() } : null); }, reconnected: () => setLive(null),
    clip_received: (d: { id: string; clip: Clip }) => { if (d.id === id) { serial.current++; setVoice((v) => v && { ...v, clips: v.clips.map((c) => c.id === d.clip.id ? d.clip : c) }); } } }), [id]);
  return { voice, stats, statsError, error, gone, live, reload };
}

/* Un seul son à la fois dans la page. */
let sound: HTMLAudioElement | undefined, current = "", part = 0;
const ears = new Set<() => void>();
const heard = () => ears.forEach((e) => e());
export function stopSound() { current = ""; part = 0; sound?.pause(); heard(); }
export function play(src: string) {
  if (!sound) {
    sound = new Audio();
    sound.addEventListener("ended", stopSound);
    sound.addEventListener("timeupdate", () => { if (current && sound!.duration) { part = sound!.currentTime / sound!.duration; heard(); } });
    sound.addEventListener("error", () => { if (current) { stopSound(); emit("unheard"); } });
  }
  current = src; part = 0;
  sound.src = src;
  sound.play().catch((e: Error) => { if (e.name === "NotAllowedError") stopSound(); }); // le navigateur attend un geste ; une vraie panne passe par « error »
  heard();
}
export const toggle = (src: string) => current === src ? stopSound() : play(src);
const hear = (e: () => void) => { ears.add(e); return () => { ears.delete(e); }; };
/** Part déjà jouée de ce son, ou -1 s'il ne joue pas. */
export const useSound = (src: string) => useSyncExternalStore(hear, () => current === src ? part : -1);

/** Écouter ou arrêter un extrait. */
export function Listen({ src, label, duration, big, disabled }: { src: string; label: string; duration: number; big?: boolean; disabled?: boolean }) {
  const at = useSound(src), on = at >= 0;
  return <button type="button" className={cx("listen", big && "big", on && "on")} disabled={disabled} data-listen={big || undefined} aria-label={`${on ? "Arrêter" : "Écouter"} : ${label}, ${short(duration)}`} onClick={() => toggle(src)}>
    {on ? <Pause size={big ? 22 : 14} aria-hidden /> : <Play size={big ? 22 : 14} aria-hidden />}<span>{short(duration)}</span>
    <i aria-hidden style={{ width: `${Math.max(0, at) * 100}%` }} /></button>;
}
