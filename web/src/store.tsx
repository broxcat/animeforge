/** État partagé : session, connexion en direct, projets, personnages, carte graphique et réglages gardés. */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { ApiError, call, emit, events, received, type Certificate, type Character, type Cleanup, type Credits, type Gpu, type Media, type Prices, type Project, type Session, type Studio } from "./api";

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

/** Ce que l'interface garde dans le navigateur. L'uid dit si c'est le même compte qui revient ; le nom, lui, peut changer ou être repris. */
const OWNER = "animeforge.account", UID = "animeforge.uid";
/** Seules clés gardées après une déconnexion : des réglages d'affichage, sans texte, projet ni image. */
const HABITS = ["animeforge.display", "animeforge.compare-side", "animeforge.seen"];
function wipe(store: Storage, spare: string[] = []) {
  for (const key of Object.keys(store)) if (key.startsWith("animeforge.") && !spare.includes(key)) store.removeItem(key);
}
export const owner = () => { try { return localStorage.getItem(OWNER); } catch { return null; } };
/** Autre compte : tout est effacé, même dans un onglet resté ouvert : chaque onglet note à qui il est. */
export function keepOwner({ uid, username, admin }: Session) {
  try {
    const before = localStorage.getItem(UID);
    // Sans uid : rangé avant AF-37, où seul l'administrateur gardait quelque chose.
    if (before ? before !== uid : !admin || owner() !== username) wipe(localStorage);
    if (sessionStorage.getItem(UID) !== uid) wipe(sessionStorage);
    localStorage.setItem(UID, uid); sessionStorage.setItem(UID, uid);
    localStorage.setItem(OWNER, username);
  } catch { /* stockage refusé */ }
}
/** Déconnexion volontaire. L'uid reste : au retour, il dit si les réglages gardés sont ceux de ce compte. */
export function forget() { try { wipe(localStorage, [...HABITS, UID]); } catch { /* stockage refusé */ } forgetTab(); }
export function forgetTab() { try { wipe(sessionStorage); } catch { /* stockage refusé */ } }
/** Vu d'un autre onglet : déconnexion, ou autre compte entré. */
export const isGone = (e: StorageEvent, uid: string) => (e.key === OWNER || e.key === null) && e.newValue === null || e.key === UID && e.newValue !== uid;

/** Vrai sous une largeur. Les limites sont celles d'app.css : 1240, 1000 et 760 px. */
export function useBelow(width: 1240 | 1000 | 760) {
  const query = useMemo(() => matchMedia(`(max-width: ${width}px)`), [width]);
  const listen = useCallback((update: () => void) => { query.addEventListener("change", update); return () => query.removeEventListener("change", update); }, [query]);
  return useSyncExternalStore(listen, () => query.matches);
}

export interface Draft { prompt: string; model: string; resolution: string; ratio: string; count: number; seed: number | null }
export interface Display { view: "grid" | "list"; size: "small" | "medium" | "large"; fit: "cover" | "contain"; sort: "new" | "old"; panel: boolean }
export interface Toast { id: number; text: string; error: boolean }

/** Ce que tout compte connecté utilise : messages, déconnexion. */
interface Base {
  online: boolean; certificate: Certificate | null;
  notify: (text: string, error?: boolean) => void;
  /** Lance une action ; en cas d'échec, dit quoi faire. */
  attempt: <T>(action: () => Promise<T>) => Promise<T | undefined>;
  toasts: Toast[]; dismiss: (id: number) => void;
  signOut: () => Promise<void>;
}
/** Les créations du compte. `admin` et `canRender` choisissent ce qui est montré ; les droits sont ceux du serveur. */
interface Store extends Base {
  admin: boolean; canRender: boolean;
  studio: Studio; gpu: Gpu; cleanup: Cleanup | null;
  projects: Project[]; project: Project; setProject: (id: string) => void; reloadProjects: () => Promise<void>;
  characters: Character[];
  draft: Draft; setDraft: (change: Partial<Draft>) => void;
  display: Display; setDisplay: (change: Partial<Display>) => void;
}
const Context = createContext<Store | null>(null);
export const useStore = () => useContext(Context)!;
const BaseContext = createContext<Base | null>(null);
export const useBase = () => useContext(BaseContext)!;

export const EMPTY: Draft = { prompt: "", model: "anima-turbo-v1.2", resolution: "720p", ratio: "16:9", count: 4, seed: null };

function useMessages(lapsed: boolean, onSignedOut: () => void) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const counter = useRef(0);
  const refused = useRef(false); // une action a été refusée, session finie

  const dismiss = useCallback((id: number) => setToasts((all) => all.filter((t) => t.id !== id)), []);
  const notify = useCallback((text: string, error = false) => {
    const id = ++counter.current;
    setToasts((all) => [...all.filter((t) => t.text !== text).slice(-2), { id, text, error }]); // redit, il ne s'empile pas
    setTimeout(() => dismiss(id), error ? 9000 : 3500);
  }, [dismiss]);
  const attempt = useCallback(async <T,>(action: () => Promise<T>) => {
    try { return await action(); } catch (error) {
      if (error instanceof ApiError && error.status === 401) refused.current = true;
      else notify((error as Error).message, true);
    }
  }, [notify]);
  const signOut = useCallback(async () => {
    try { await call("DELETE", "session"); } catch (error) {
      if ((error as ApiError).status !== 401) return notify(`Tu es encore connecté. ${(error as Error).message}`, true);
    }
    onSignedOut();
  }, [notify, onSignedOut]);

  useEffect(() => {
    const onVerified = () => {
      if (refused.current) notify("Ta dernière action n'a pas été faite : la session était finie. Recommence.", true);
      refused.current = false;
    };
    events.addEventListener("verified", onVerified);
    return () => events.removeEventListener("verified", onVerified);
  }, [notify]);
  useEffect(() => { if (lapsed) setToasts([]); }, [lapsed]);
  useEffect(() => { // le solde a changé : « Il te faut 4 crédits… » n'est peut-être plus vrai
    const onCredits = () => setToasts((all) => all.some((t) => t.text.startsWith("Il te faut ")) ? all.filter((t) => !t.text.startsWith("Il te faut ")) : all);
    events.addEventListener("credits", onCredits);
    return () => events.removeEventListener("credits", onCredits);
  }, []);

  return useMemo(() => ({ toasts, notify, attempt, dismiss, signOut }), [toasts, notify, attempt, dismiss, signOut]);
}

/** Messages seulement, sans créations ni flux direct : l'espace d'un autre compte ne se mêle à rien. */
export function QuietProvider({ children, lapsed, onSignedOut }: { children: ReactNode; lapsed: boolean; onSignedOut: () => void }) {
  const messages = useMessages(lapsed, onSignedOut);
  const value = useMemo<Base>(() => ({ ...messages, online: true, certificate: null }), [messages]);
  return <BaseContext.Provider value={value}>{children}</BaseContext.Provider>;
}

const NO_GPU: Gpu = { used: null, total: null, loaded: false, working: false, external: false, short: false }; // un utilisateur ne la voit pas

export function StoreProvider({ session, children, loading, failed, lapsed, onSignedOut }: {
  session: Session; children: ReactNode; loading: ReactNode; failed: (text: string, retry: () => void) => ReactNode; lapsed: boolean; onSignedOut: () => void;
}) {
  const { uid, admin } = session;
  const messages = useMessages(lapsed, onSignedOut);
  const [studio, setStudio] = useState<Studio>();
  const [gpu, setGpu] = useState<Gpu>();
  const [projects, setProjects] = useState<Project[]>();
  const [characters, setCharacters] = useState<Character[]>([]);
  const [online, setOnline] = useState(true);
  const [certificate, setCertificate] = useState<Certificate | null>(null);
  const [cleanup, setCleanup] = useState<Cleanup | null>(null);
  const shown = useRef<Cleanup>(null); // dernier état reçu
  const [problem, setProblem] = useState("");
  const [current, setProject] = useSaved("project", "");
  const [draft, saveDraft] = useSaved<Draft>("draft", EMPTY);
  const [display, saveDisplay] = useSaved<Display>("display", { view: "grid", size: "medium", fit: "cover", sort: "new", panel: false });
  const lost = useRef(false); // le direct a été coupé : tout relire à son retour

  // Un film sans image de Générer n'a sa place que dans Films.
  const reloadProjects = useCallback(async () => setProjects((await call<Project[]>("GET", "projects")).filter((p) => !p.film || p.count > 0)), []);
  const reloadCharacters = useCallback(async () => setCharacters(await call<Character[]>("GET", "characters")), []);
  const counted = useRef(0); // dernier solde reçu en direct : une réponse demandée avant est plus ancienne
  const readStudio = useCallback(async () => {
    const asked = performance.now(), state = await call<Studio>("GET", "studio");
    setStudio((now) => now && counted.current > asked ? { ...state, credits: now.credits, prices: now.prices } : state);
    return state;
  }, []);
  const load = useCallback(async () => {
    try {
      const [state] = await Promise.all([readStudio(), reloadProjects(), reloadCharacters()]);
      setGpu(state.gpu ?? NO_GPU); setProblem("");
    } catch (error) { setProblem((error as Error).message); }
  }, [readStudio, reloadProjects, reloadCharacters]);

  useEffect(() => {
    if (lapsed) { lost.current = true; setOnline(true); return; }
    if (!lost.current) load();
    let source: EventSource, retry: number, timer: number, failures = 0, closed = false;
    const later = () => { clearTimeout(timer); timer = window.setTimeout(() => {
      reloadProjects().catch(() => {});
      if (!admin) readStudio().catch(() => {}); // jauge d'espace
    }, 400); };
    const again = (delay: number) => { if (!closed) { clearTimeout(retry); retry = window.setTimeout(open, delay); } };
    const open = () => {
      source = new EventSource("/api/events");
      const on = (name: string, action: (data: any) => void) =>
        source.addEventListener(name, (e) => action(JSON.parse((e as MessageEvent).data)));
      on("hello", () => {
        failures = 0;
        setOnline(true);
        if (lost.current) { lost.current = false; load(); emit("reconnected"); }
      });
      on("gpu", setGpu);
      on("certificate", setCertificate);
      on("cleanup", (state) => emit("cleanup", state));
      on("credits", (state) => emit("credits", state));
      on("media", ({ items }) => {
        emit("media", received(items));
        if (items.some((m: Media) => m.status !== "running")) later();
      });
      on("removed", ({ ids }) => { emit("removed", ids); later(); });
      on("projects", later);
      for (const name of ["queue", "film", "film_live", "shot", "storyboard", "film_removed", "voice", "voice_live", "upscale", "upscale_removed", "upscale_live", "upscale_preparation"]) on(name, (data) => emit(name, data)); // films.tsx, voices.tsx, upscales.tsx
      on("characters", () => reloadCharacters().catch(() => {}));
      // Coupure : session finie, ou serveur injoignable ? On le demande avant de l'annoncer.
      source.onerror = async () => {
        source.close();
        lost.current = true;
        let status = 200;
        try { if ((await call<Session>("GET", "session", undefined, 5000)).uid !== uid) status = 401; } catch (error) { status = (error as ApiError).status; }
        if (closed) return;
        if (status === 401) emit("signed-out");
        else if (status !== 200 || ++failures > 1) setOnline(false);
        again(status === 200 && failures < 2 ? 300 : 3000);
      };
    };
    open();
    return () => { closed = true; source.close(); clearTimeout(retry); clearTimeout(timer); };
  }, [load, readStudio, reloadProjects, reloadCharacters, lapsed, uid, admin]);

  useEffect(() => { // solde ou prix changés ; refus sur le solde ou le coût : relire
    const onCredits = (e: Event) => {
      const { prices, ...mine } = (e as CustomEvent<Partial<Credits> & { prices?: Prices }>).detail;
      counted.current = performance.now();
      setStudio((s) => s && { ...s, credits: { ...s.credits, ...mine }, prices: prices ?? s.prices });
    };
    const onRecount = () => { readStudio().catch(() => {}); };
    events.addEventListener("credits", onCredits); events.addEventListener("recount", onRecount);
    return () => { events.removeEventListener("credits", onCredits); events.removeEventListener("recount", onRecount); };
  }, [readStudio]);

  useEffect(() => { // réglage ou date changés : les listes relisent leurs dates de suppression
    const onCleanup = (e: Event) => {
      const now = (e as CustomEvent<Cleanup>).detail, before = shown.current;
      shown.current = now; setCleanup(now);
      if (before && JSON.stringify(before) !== JSON.stringify(now)) emit("dates");
    };
    events.addEventListener("cleanup", onCleanup);
    return () => events.removeEventListener("cleanup", onCleanup);
  }, []);

  const project = projects?.find((p) => p.id === current) ?? projects?.find((p) => p.default) ?? projects?.[0];
  const value = useMemo<Store | null>(() => studio && gpu && projects && project ? {
    ...messages, admin, canRender: studio.can_render, studio, gpu, online, certificate, cleanup, projects, project, setProject, reloadProjects, characters, draft, display,
    setDraft: (change) => saveDraft((d) => ({ ...d, ...change })),
    setDisplay: (change) => saveDisplay((d) => ({ ...d, ...change })),
  } : null, [messages, admin, studio, gpu, online, certificate, cleanup, projects, project, characters, draft, display, setProject, reloadProjects, saveDraft, saveDisplay]);

  if (!value) return problem ? failed(problem, load) : loading;
  return <BaseContext.Provider value={value}><Context.Provider value={value}>{children}</Context.Provider></BaseContext.Provider>;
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

/** Liste de médias tenue à jour en direct, chargée page par page. `space` : celle d'un autre compte, sans le direct, qui ne parle que des créations de l'administrateur. */
export function useMedia(query: Query, space?: string) {
  const key = JSON.stringify(query);
  const [state, setState] = useState<{ key: string; items: Media[]; next: string | null; loading: boolean; error: string }>(
    { key, items: [], next: null, loading: true, error: "" });
  const serial = useRef(0);

  const url = useCallback((after?: string) => {
    const params = new URLSearchParams();
    for (const [name, value] of Object.entries({ ...JSON.parse(key), after })) if (value) params.set(name, String(value));
    return `${space ? `spaces/${space}/` : ""}media?${params}`;
  }, [key, space]);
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

  const size = useRef(0);
  size.current = state.items.length;
  /** Relit seulement « Garder » et la date de suppression : la liste, sa longueur et le défilement ne bougent pas. */
  const dates = useCallback(async () => {
    const seen = new Map<string, Media>();
    const wanted = size.current;
    let after: string | undefined;
    do {
      const page: { items: Media[]; next: string | null } | null = await call<{ items: Media[]; next: string | null }>("GET", url(after)).catch(() => null);
      if (!page) return;
      for (const m of page.items) seen.set(m.id, m);
      after = page.next ?? undefined;
    } while (after && seen.size < wanted);
    setState((s) => ({ ...s, items: s.items.map((m) => { const now = seen.get(m.id); return now ? { ...m, keep: now.keep, delete_at: now.delete_at } : m; }) }));
  }, [url]);

  useEffect(() => {
    load();
    if (space) return;
    let timer = 0;
    const onDates = () => { clearTimeout(timer); timer = window.setTimeout(dates, 200); };
    events.addEventListener("dates", onDates);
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
      clearTimeout(timer);
      events.removeEventListener("dates", onDates);
      events.removeEventListener("media", onMedia);
      events.removeEventListener("added", onAdded);
      events.removeEventListener("removed", onRemoved);
      events.removeEventListener("reconnected", load);
    };
  }, [key, load, dates, space]);

  const fresh = state.key === key;
  return { items: fresh ? state.items : [], next: fresh ? state.next : null, loading: !fresh || state.loading, error: fresh ? state.error : "", reload: load, more };
}
export type MediaList = ReturnType<typeof useMedia>;
