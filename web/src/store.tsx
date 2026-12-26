/** État partagé : session, connexion en direct, projets, personnages, carte graphique et réglages gardés. */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { ApiError, call, emit, events, received, type Character, type Gpu, type Media, type Project, type Studio } from "./api";

export function useSaved<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(() => {
    try {
      const saved = localStorage.getItem(`animeforge.${key}`);
      if (saved === null) return initial;
      const parsed = JSON.parse(saved);
      return isRecord(initial) && isRecord(parsed) ? { ...initial, ...parsed } : parsed;
    } catch { return initial; }
  });
  useEffect(() => {
    try { localStorage.setItem(`animeforge.${key}`, JSON.stringify(value)); } catch { /* stockage refusé */ }
  }, [key, value]);
  return [value, setValue] as const;
}
const isRecord = (v: unknown): v is object => typeof v === "object" && v !== null && !Array.isArray(v);

/** Vrai sous une largeur. Les limites sont celles d'app.css : 1240 et 1000 px. */
export function useBelow(width: 1240 | 1000) {
  const query = useMemo(() => matchMedia(`(max-width: ${width}px)`), [width]);
  const listen = useCallback((update: () => void) => { query.addEventListener("change", update); return () => query.removeEventListener("change", update); }, [query]);
  return useSyncExternalStore(listen, () => query.matches);
}

export interface Draft { prompt: string; model: string; resolution: string; ratio: string; count: number; seed: number | null }
export interface Display { view: "grid" | "list"; size: "small" | "medium" | "large"; fit: "cover" | "contain"; sort: "new" | "old"; panel: boolean }
export interface Toast { id: number; text: string; error: boolean }

interface Store {
  studio: Studio; gpu: Gpu; online: boolean;
  projects: Project[]; project: Project; setProject: (id: string) => void; reloadProjects: () => Promise<void>;
  characters: Character[];
  draft: Draft; setDraft: (change: Partial<Draft>) => void;
  display: Display; setDisplay: (change: Partial<Display>) => void;
  notify: (text: string, error?: boolean) => void;
  /** Lance une action ; en cas d'échec, dit quoi faire. */
  attempt: <T>(action: () => Promise<T>) => Promise<T | undefined>;
  toasts: Toast[]; dismiss: (id: number) => void;
  signOut: () => void;
}
const Context = createContext<Store | null>(null);
export const useStore = () => useContext(Context)!;

export const EMPTY: Draft = { prompt: "", model: "anima-turbo-v1.2", resolution: "720p", ratio: "16:9", count: 4, seed: null };

export function StoreProvider({ children, loading, failed, onSignedOut }: {
  children: ReactNode; loading: ReactNode; failed: (text: string, retry: () => void) => ReactNode; onSignedOut: () => void;
}) {
  const [studio, setStudio] = useState<Studio>();
  const [gpu, setGpu] = useState<Gpu>();
  const [projects, setProjects] = useState<Project[]>();
  const [characters, setCharacters] = useState<Character[]>([]);
  const [online, setOnline] = useState(true);
  const [problem, setProblem] = useState("");
  const [current, setProject] = useSaved("project", "defaut");
  const [draft, saveDraft] = useSaved<Draft>("draft", EMPTY);
  const [display, saveDisplay] = useSaved<Display>("display", { view: "grid", size: "medium", fit: "cover", sort: "new", panel: false });
  const [toasts, setToasts] = useState<Toast[]>([]);
  const counter = useRef(0);

  const dismiss = useCallback((id: number) => setToasts((all) => all.filter((t) => t.id !== id)), []);
  const notify = useCallback((text: string, error = false) => {
    const id = ++counter.current;
    setToasts((all) => [...all.slice(-2), { id, text, error }]);
    setTimeout(() => dismiss(id), error ? 9000 : 3500);
  }, [dismiss]);
  const attempt = useCallback(async <T,>(action: () => Promise<T>) => {
    try { return await action(); } catch (error) {
      if (!(error instanceof ApiError && error.status === 401)) notify((error as Error).message, true);
    }
  }, [notify]);

  const reloadProjects = useCallback(async () => setProjects(await call<Project[]>("GET", "projects")), []);
  const reloadCharacters = useCallback(async () => setCharacters(await call<Character[]>("GET", "characters")), []);
  const load = useCallback(async () => {
    try {
      const [state] = await Promise.all([call<Studio>("GET", "studio"), reloadProjects(), reloadCharacters()]);
      setStudio(state); setGpu(state.gpu); setProblem("");
    } catch (error) { setProblem((error as Error).message); }
  }, [reloadProjects, reloadCharacters]);

  useEffect(() => {
    load();
    let source: EventSource, retry: number, timer: number, wasLost = false, closed = false;
    const later = () => { clearTimeout(timer); timer = window.setTimeout(() => reloadProjects().catch(() => {}), 400); };
    const open = () => {
      source = new EventSource("/api/events");
      const on = (name: string, action: (data: any) => void) =>
        source.addEventListener(name, (e) => action(JSON.parse((e as MessageEvent).data)));
      on("hello", () => {
        setOnline(true);
        if (wasLost) { wasLost = false; load(); emit("reconnected"); }
      });
      on("gpu", setGpu);
      on("media", ({ items }) => {
        emit("media", received(items));
        if (items.some((m: Media) => m.status !== "running")) later();
      });
      on("removed", ({ ids }) => { emit("removed", ids); later(); });
      on("projects", later);
      on("characters", () => reloadCharacters().catch(() => {}));
      source.onerror = () => {
        wasLost = true;
        setOnline(false);
        if (source.readyState === EventSource.CLOSED && !closed) {
          call("GET", "session").catch((e: ApiError) => { if (e.status === 401) onSignedOut(); });
          clearTimeout(retry);
          retry = window.setTimeout(open, 3000);
        }
      };
    };
    open();
    events.addEventListener("signed-out", onSignedOut);
    return () => {
      closed = true; source.close(); clearTimeout(retry); clearTimeout(timer);
      events.removeEventListener("signed-out", onSignedOut);
    };
  }, [load, reloadProjects, reloadCharacters, onSignedOut]);

  const project = projects?.find((p) => p.id === current) ?? projects?.[0];
  const value = useMemo<Store | null>(() => studio && gpu && projects && project ? {
    studio, gpu, online, projects, project, setProject, reloadProjects, characters, draft, display, notify, attempt, toasts, dismiss,
    setDraft: (change) => saveDraft((d) => ({ ...d, ...change })),
    setDisplay: (change) => saveDisplay((d) => ({ ...d, ...change })),
    signOut: async () => { await call("DELETE", "session").catch(() => {}); onSignedOut(); },
  } : null, [studio, gpu, online, projects, project, characters, draft, display, toasts, setProject, reloadProjects, notify, attempt, dismiss, saveDraft, saveDisplay, onSignedOut]);

  if (!value) return problem ? failed(problem, load) : loading;
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export interface Query { project?: string; origin?: string; favorite?: boolean; status?: string; ratio?: string; q?: string; sort?: "new" | "old"; limit?: number }

function matches(m: Media, query: Query) {
  const text = `${m.prompt} ${m.title}`.toLowerCase();
  return (!query.project || m.project === query.project) && (!query.origin || m.origin === query.origin)
    && (!query.favorite || m.favorite) && (!query.ratio || m.ratio === query.ratio)
    && (!query.status || (query.status === "active" ? m.status === "queued" || m.status === "running" : m.status === query.status))
    && (query.q ?? "").toLowerCase().split(/\s+/).every((word) => text.includes(word));
}

/** Remplace, ajoute ou retire selon la demande, sans perdre l'ordre. */
function merge(items: Media[], changes: Media[], query: Query, partial: boolean) {
  const newest = query.sort !== "old";
  const added = new Map<string, Media>();
  for (const m of changes) {
    const at = items.findIndex((o) => o.id === m.id);
    if (at >= 0) items = matches(m, query) ? items.with(at, m) : items.toSpliced(at, 1);
    else if (matches(m, query)) added.set(m.id, m);
    else added.delete(m.id);
  }
  if (!added.size) return items;
  const last = items.at(-1);
  const shown = [...added.values()].filter((m) => !partial || !last || (newest ? m.created >= last.created : m.created <= last.created));
  return [...shown, ...items].sort((a, b) => newest ? b.created - a.created : a.created - b.created);
}

/** Liste de médias tenue à jour en direct, chargée page par page. */
export function useMedia(query: Query) {
  const key = JSON.stringify(query);
  const [state, setState] = useState<{ key: string; items: Media[]; next: string | null; loading: boolean; error: string }>(
    { key, items: [], next: null, loading: true, error: "" });
  const serial = useRef(0);

  const url = useCallback((after?: string) => {
    const params = new URLSearchParams();
    for (const [name, value] of Object.entries({ ...JSON.parse(key), after })) if (value) params.set(name, String(value));
    return `media?${params}`;
  }, [key]);
  /** Ce qui change pendant un chargement : la réponse du serveur peut être plus ancienne. */
  const during = useRef<{ media: Media[]; removed: string[] }>({ media: [], removed: [] });
  const load = useCallback(async () => {
    const mine = ++serial.current;
    during.current = { media: [], removed: [] };
    setState((s) => s.key === key ? { ...s, error: "" } : { key, items: [], next: null, loading: true, error: "" });
    try {
      const page = await call<{ items: Media[]; next: string | null }>("GET", url());
      if (mine !== serial.current) return;
      const { media, removed } = during.current;
      const items = received(page.items).filter((m) => !removed.includes(m.id));
      setState({ key, items: merge(items, media, JSON.parse(key), !!page.next), next: page.next, loading: false, error: "" });
    } catch (error) {
      if (mine === serial.current) setState((s) => ({ ...s, loading: false, error: (error as Error).message }));
    }
  }, [key, url]);
  const more = useCallback(async (after: string) => {
    const mine = serial.current;
    const page = await call<{ items: Media[]; next: string | null }>("GET", url(after)).catch(() => null);
    if (page && mine === serial.current) setState((s) => {
      const known = new Set(s.items.map((m) => m.id));
      return { ...s, items: [...s.items, ...received(page.items).filter((m) => !known.has(m.id))], next: page.next };
    });
  }, [url]);

  useEffect(() => {
    load();
    const apply = (changes: Media[], onlyNew: boolean) => setState((s) => {
      const items = merge(s.items, onlyNew ? changes.filter((m) => !s.items.some((o) => o.id === m.id)) : changes, JSON.parse(key), !!s.next);
      return { ...s, items };
    });
    const onMedia = (e: Event) => { const d = (e as CustomEvent<Media[]>).detail; during.current.media.push(...d); apply(d, false); };
    // Réponse à une demande : l'avancement reçu en direct est peut-être déjà plus récent.
    const onAdded = (e: Event) => apply((e as CustomEvent<Media[]>).detail, true);
    const onRemoved = (e: Event) => {
      const ids = (e as CustomEvent<string[]>).detail;
      during.current.removed.push(...ids);
      setState((s) => ({ ...s, items: s.items.filter((m) => !ids.includes(m.id)) }));
    };
    events.addEventListener("added", onAdded);
    events.addEventListener("media", onMedia);
    events.addEventListener("removed", onRemoved);
    events.addEventListener("reconnected", load);
    return () => {
      events.removeEventListener("media", onMedia);
      events.removeEventListener("added", onAdded);
      events.removeEventListener("removed", onRemoved);
      events.removeEventListener("reconnected", load);
    };
  }, [key, load]);

  const fresh = state.key === key;
  return { items: fresh ? state.items : [], next: fresh ? state.next : null, loading: !fresh || state.loading, error: fresh ? state.error : "", reload: load, more };
}
export type MediaList = ReturnType<typeof useMedia>;
