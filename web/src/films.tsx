/** Films et file commune, tenus à jour en direct (docs/api.md, « Films »). */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { asked, call, emit, tell, plain, events, seconds, type ApiError, type Film, type FilmDetail, type FilmLive, type Plan, type QueueEntry, type QueueState, type Stage } from "./api";
import { usePath } from "./router";
import { useStore } from "./store";

/** La place du premier de la file : son tour n'arrive pas tant que la file est retenue. */
export const turn = (q: QueueState) => q.error ? "Partira quand la file sera relancée" : q.paused ? "Partira à la reprise de la file" : q.waiting ? "Partira dès que la carte sera libre" : "Ton tour arrive";

const NO_QUEUE: QueueState = { paused: false, waiting: null, error: null, holding: null, entries: [] };
/** Nom d'une demande. Celle d'un autre compte n'a que son propriétaire, et seulement chez l'administrateur. Celui d'images est le début de leur texte : le serveur peut couper au milieu d'un personnage cité. */
export const entryName = (e: QueueEntry) => e.mine === false || e.name === undefined ? e.owner ? `${e.kind === "film" ? "Film" : e.kind === "upscale" ? "Agrandissement" : "Images"} de ${e.owner}` : "Demande d'un autre compte" : e.kind !== "images" ? e.name : `${plain(e.name).replace(/@\[([^\]]*)(\].*)?$/, "$1").trim()}${e.name.length >= 80 ? "…" : ""}`;
/** Demandes placées avant celle-ci, -1 si elle n'est pas en file. Un utilisateur ne voit que les siennes : le serveur compte pour lui. */
export function ahead(queue: QueueState, test: (e: QueueEntry) => boolean) {
  const at = queue.entries.findIndex(test);
  return at < 0 ? at : queue.entries[at].ahead ?? at;
}
/** Demande dont l'étape commencée passe avant l'entrée `at`, pourtant placée plus haut. */
export function heldBy(queue: QueueState, at: number) {
  const held = queue.entries.findIndex((e) => e.id === queue.holding?.id);
  return at >= 0 && at < held ? { ...queue.holding!, entry: queue.entries[held] } : null;
}
interface Shelf { films: Film[]; queue: QueueState; loading: boolean; error: string; reload: () => void }
const Context = createContext<Shelf>({ films: [], queue: NO_QUEUE, loading: true, error: "", reload: () => {} });
export const useFilms = () => useContext(Context);

/** Écoute plusieurs événements de la page, et les retire ensemble. */
export function listen(actions: Record<string, (data: any) => void>) {
  const stop = new AbortController();
  for (const [name, action] of Object.entries(actions)) events.addEventListener(name, (e) => action((e as CustomEvent).detail), { signal: stop.signal });
  return () => stop.abort();
}
const stamp = (live: FilmLive | null) => live && { ...live, receivedAt: performance.now() };
const fresh = <T extends Film>(film: T): T => ({ ...film, live: stamp(film.live) });

export const STAGES: { id: Stage; label: string }[] = [
  { id: "storyboard", label: "Storyboard" }, { id: "images", label: "Images" }, { id: "videos", label: "Vidéos" }, { id: "film", label: "Film" }];
export const rank = (stage: Stage) => STAGES.findIndex((s) => s.id === stage);

export type Tone = "you" | "run" | "wait" | "ok" | "bad" | "off";
/** L'état d'un film en trois ou quatre mots, pour les cartes, la file et les notifications. */
export function label(f: Film): { tone: Tone; text: string } {
  const step = f.progress.total > 0 ? ` ${f.progress.done}/${f.progress.total}` : "";
  if (f.state === "done") return f.stale ? { tone: "you", text: "Film à refaire" } : { tone: "ok", text: "Terminé" };
  if (f.state === "cancelled") return { tone: "off", text: "Annulé" };
  if (f.state === "blocked") return { tone: "bad", text: "En échec" };
  if (f.state === "waiting") return { tone: "you", text: f.stage === "storyboard" ? "Storyboard à relire" : "Images à valider" };
  if (f.paused) return { tone: "off", text: "En pause" };
  if (f.state === "queued") return { tone: "wait", text: "En file" };
  return { tone: "run", text: { storyboard: "Écriture du storyboard", images: `Images${step}`, videos: `Vidéos${step}`, film: "Montage" }[f.stage] };
}
export const nameOf = (f: { name: string; idea?: string }) => f.name || f.idea || "Film sans nom";

export const usable = (p: Plan, kind: "images" | "videos") => p[kind].filter((t) => !t.discarded);
export const chosen = (p: Plan, kind: "images" | "videos") => p[kind].find((t) => t.chosen && !t.discarded);
export const toChoose = (plans: Plan[]) => plans.filter((p) => usable(p, "images").length > 0 && !chosen(p, "images"));
/** Calculs demandés et pas encore finis pour un plan. */
export function awaited(f: FilmDetail, p: Plan, kind: "images" | "videos", perImage: number) {
  if (f.state !== "queued" && f.state !== "running") return 0;
  if (p.pending) return p.pending[kind];
  return f.stage === kind && !p.error ? Math.max(0, (kind === "images" ? perImage : 1) - usable(p, kind).length) : 0;
}

/** Vide, sans rien demander au serveur, pour un compte qui ne peut pas encore créer. */
export function FilmsProvider({ children }: { children: ReactNode }) {
  const { notify, canRender, studio } = useStore();
  const path = usePath();
  const [films, setFilms] = useState<Film[]>();
  const [queue, setQueue] = useState(NO_QUEUE);
  const [error, setError] = useState("");
  const known = useRef(new Map<string, Film>());
  const here = useRef(path);
  here.current = path;

  const reload = useCallback(async () => {
    try {
      const [all, now] = await Promise.all([call<Film[]>("GET", "films"), call<QueueState>("GET", "queue")]);
      known.current = new Map(all.map((f) => [f.id, f]));
      setFilms(all.map(fresh)); setQueue(now); setError("");
    } catch (e) { setError((e as Error).message); }
  }, []);
  useEffect(() => {
    if (!canRender) return;
    reload();
    return listen({
      reconnected: reload, recount: reload, queue: setQueue,
      film: (f: Film) => {
        const before = known.current.get(f.id);
        known.current.set(f.id, f);
        setFilms((all) => all && (all.some((o) => o.id === f.id) ? all.map((o) => o.id === f.id ? { ...f, live: f.live ? stamp(f.live) : f.state === "running" ? o.live : null } : o) : [fresh(f), ...all]));
        if (before && before.state !== f.state && here.current !== `/films/${f.id}`) {
          if (f.state === "waiting") notify(`« ${nameOf(f)} » attend ton accord : ${label(f).text.toLowerCase()}.`);
          if (f.state === "done") notify(`« ${nameOf(f)} » est terminé.`);
          if (f.state === "blocked") notify(`« ${nameOf(f)} » s'est arrêté. ${f.error ?? ""}`, true);
        }
      },
      film_live: ({ id, live }) => setFilms((all) => all?.map((f) => f.id === id ? { ...f, live: stamp(live) } : f)),
      film_removed: ({ id }) => { known.current.delete(id); setFilms((all) => all?.filter((f) => f.id !== id)); },
    });
  }, [reload, notify, canRender]);
  const video = studio.prices?.video, priced = useRef(video);
  useEffect(() => { if (priced.current !== video && canRender) reload(); priced.current = video; }, [video, canRender, reload]); // `approval_cost` en dépend
  const value = useMemo(() => ({ films: films ?? [], queue, loading: !films && !error, error: films ? "" : error, reload }), [films, queue, error, reload]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

/** Un film et ses plans. `gone` : supprimé, ou adresse inconnue. */
export function useFilm(id: string) {
  const { films } = useFilms();
  const [film, setFilm] = useState<FilmDetail>();
  const [error, setError] = useState("");
  const [gone, setGone] = useState(false);
  const [warnings, setWarnings] = useState<string[]>([]);
  const serial = useRef(0);
  const during = useRef(new Map<string, Plan>()); // reçus pendant un chargement : plus récents que la réponse
  const reload = useCallback(async () => {
    const mine = ++serial.current;
    during.current.clear();
    try {
      const f = await call<FilmDetail>("GET", `films/${id}`);
      if (mine !== serial.current) return;
      setFilm({ ...fresh(f), plans: f.plans.map((p) => during.current.get(p.id) ?? p) }); setError("");
    } catch (e) {
      if (mine !== serial.current) return;
      if ((e as ApiError).status === 404) setGone(true); else setError((e as Error).message);
    }
  }, [id]);
  useEffect(() => {
    reload();
    return listen({
      reconnected: reload, recount: reload,
      film_removed: (d) => { if (d.id === id) setGone(true); },
      storyboard: (d) => { if (d.film === id) reload(); },
      shot: (d: { film: string; plan: Plan }) => {
        if (d.film !== id) return;
        during.current.set(d.plan.id, d.plan);
        setFilm((f) => f && { ...f, plans: f.plans.map((p) => p.id === d.plan.id ? d.plan : p) });
      },
      corrected: (f: FilmDetail) => { if (f.id === id) { serial.current++; setFilm(fresh(f)); setWarnings(f.warnings ?? []); } },
    });
  }, [id, reload]);
  // Le résumé arrive par la liste : un seul endroit suit l'état et l'avancement.
  const summary = films.find((f) => f.id === id);
  const montage = summary?.film;
  const seen = useRef(montage);
  useEffect(() => { if (seen.current !== montage && montage) reload(); seen.current = montage; }, [montage, reload]);
  const whole = useMemo(() => film && { ...film, ...summary, revision: film.revision }, [film, summary]); // la révision des plans affichés
  return { film: whole, error: film ? "" : error, gone, reload, warnings, clearWarnings: () => setWarnings([]) };
}

/** Actions sur un film. Chacune rend vrai si le serveur l'a acceptée. `cost` : le coût affiché, absent pour qui ne paie pas. */
export function useFilmActions() {
  const { attempt, notify } = useStore();
  return useMemo(() => {
    const act = async (method: string, path: string, body?: unknown, said?: string) => {
      const film = await attempt(() => call<Film>(method, `films/${path}`, body));
      if (film) { emit("film", film); if (said) notify(said); }
      return !!film;
    };
    return {
      approve: (f: Film, cost?: number) => act("POST", `${f.id}/approve`, { stage: f.stage, revision: f.revision, cost }),
      pause: (f: { id: string }, paused: boolean) => act("PATCH", f.id, { paused }),
      auto: (f: Film, auto: boolean, cost?: number) => act("PATCH", f.id, { auto, cost }, auto ? "Sans arrêt : le film avance seul jusqu'au bout." : "Le film s'arrêtera pour ton accord."),
      rename: (f: Film, name: string) => act("PATCH", f.id, { name }),
      cancel: (id: string) => act("POST", `${id}/cancel`),
      resume: (f: Film) => act("POST", `${f.id}/resume`),
      assemble: (f: Film) => act("POST", `${f.id}/assemble`),
      more: (f: Film, shot: string, kind: "image" | "video", count: number, cost?: number) =>
        act("POST", `${f.id}/shots/${shot}/takes`, { kind, count, cost }, kind === "video" ? "Nouvelle vidéo en file. L'ancienne est gardée." : `${count > 1 ? `${count} images` : "Une image"} de plus en file.`),
      /** `dearer` : reçoit le coût demandé par le serveur s'il dépasse celui affiché. */
      choose: async (f: Film, take: number, cost?: number, dearer?: (cost: number) => void) => {
        const plan = await attempt(() => call<Plan>("POST", `takes/${take}/choose${asked(cost)}`).catch(tell(dearer)));
        if (plan) emit("shot", { film: f.id, plan });
        return !!plan;
      },
      queue: async (paused: boolean) => { const q = await attempt(() => call<QueueState>("PATCH", "queue", { paused })); if (q) emit("queue", q); },
      order: async (ids: string[]) => {
        const q = await attempt(() => call<QueueState>("PUT", "queue/order", { ids }));
        const now = q ?? await call<QueueState>("GET", "queue").catch(() => null); // refusé : la file a changé, montrer la vraie
        if (now) emit("queue", now);
      },
    };
  }, [attempt, notify]);
}
export type FilmActions = ReturnType<typeof useFilmActions>;

/** Temps écoulé d'un calcul, qui avance entre deux nouvelles du serveur. */
export function Elapsed({ live }: { live: Pick<FilmLive, "elapsed" | "receivedAt"> }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(t); }, []);
  return <>{seconds(live.elapsed + (performance.now() - (live.receivedAt ?? performance.now())) / 1000)}</>;
}
export const stepOf = (live: FilmLive) => `${live.step}${live.max > 0 && live.value < live.max ? ` ${live.value}/${live.max}` : ""}`;
