export type Status = "queued" | "running" | "done" | "failed";

export interface Media {
  id: string; project: string; origin: "creation" | "import"; kind: "image" | "video"; status: Status; batch: string;
  title: string; prompt: string; model: string; ratio: string; resolution: string; width: number; height: number;
  seed: number | null; ext: string; favorite: boolean; error: string | null; seconds: number | null;
  created: number; finished: number | null;
  live?: { step: string; value: number; max: number; elapsed: number };
  receivedAt?: number; // horloge de la page, pour faire avancer le temps écoulé
}
export interface Project { id: string; name: string; default: boolean; count: number; cover: string | null; updated: number; shots: number }
export interface Character { id: string; name: string; description: string; portrait: string | null }
export interface Gpu { used: number | null; total: number | null; loaded: boolean; working: boolean; external: boolean; short: boolean }
export interface Model {
  id: string; name: string; kind: string; available: boolean; references?: boolean; languages?: string[];
  seconds?: Record<string, number>; load_seconds?: number;
}
export interface Studio {
  models: Model[]; max_count: number; sizes: Record<string, Record<string, [number, number]>>; gpu: Gpu; import_bytes: number;
}

export interface Session { username: string; expires: number; remember: boolean }
export interface Certificate { expires: number | null; error: string | null }
export interface OpenSession { id: string; device: string; address: string; created: number; last_seen: number; expires: number; current: boolean }
export interface Account { username: string; password_changed: number; sessions: OpenSession[]; certificate: Certificate }

export class ApiError extends Error {
  /** `wait` : secondes à attendre avant de recommencer, après trop d'essais. */
  constructor(message: string, public status: number, public wait = 0) { super(message); }
}

export const events = new EventTarget();
export const emit = (name: string, detail?: unknown) => events.dispatchEvent(new CustomEvent(name, { detail }));

export async function call<T>(method: string, path: string, body?: unknown, timeout?: number): Promise<T> {
  const raw = body instanceof Blob;
  let reply: Response;
  try {
    reply = await fetch(`/api/${path}`, {
      method,
      signal: timeout ? AbortSignal.timeout(timeout) : undefined,
      headers: body === undefined || raw ? undefined : { "Content-Type": "application/json" },
      body: raw ? body : body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("Le serveur ne répond pas. Vérifie que le container est allumé, puis réessaie.", 0);
  }
  const data = await reply.json().catch(() => null);
  if (reply.ok) return data as T;
  if (reply.status === 401 && path !== "session") emit("signed-out");
  throw refusal(data, reply.status);
}

const refusal = (data: any, status: number) => {
  const detail = data?.detail;
  return new ApiError(typeof detail === "string" ? detail : "Demande refusée. Vérifie les champs, puis réessaie.", status, Number(data?.retry_after) || 0);
};

export const fileUrl = (m: { id: string }) => `/api/media/${m.id}/file`;
export const thumbUrl = (id: string) => `/api/media/${id}/thumb`;

/** Le navigateur écrit le fichier lui-même, sans passer par la mémoire de la page. Rien ne se charge alors dans le cadre :
    s'il se charge, le serveur a refusé, et on relit la cause. */
export function download(ids: string[], refused: (text: string) => void) {
  const url = ids.length === 1 ? `/api/media/${ids[0]}/file?download=1` : `/api/media/archive?ids=${ids.join(",")}`;
  const frame = document.createElement("iframe");
  frame.hidden = true;
  frame.src = url;
  frame.onload = async () => {
    frame.remove();
    const reply = await fetch(url).catch(() => null);
    if (reply?.ok) { reply.body?.cancel(); return refused("Le téléchargement n'a pas pu démarrer. Réessaie."); }
    if (reply?.status === 401) return emit("signed-out");
    refused(reply ? refusal(await reply.json().catch(() => null), reply.status).message : "Le serveur ne répond pas. Réessaie dans un instant.");
  };
  document.body.append(frame);
}

export const received = (items: Media[]) => {
  const now = performance.now();
  return items.map((m) => ({ ...m, receivedAt: now }));
};

/** Personnage cité dans un texte : @[Nom](perso:identifiant) */
export const MENTION = /@\[([^\]\n]*)\]\(perso:([0-9a-f]{12})\)/g;
export const plain = (text: string) => text.replace(MENTION, "$1");
export const titleOf = (m: Media) => plain(m.title || m.prompt) || "Sans titre";

export function seconds(value: number) {
  const s = Math.max(0, Math.round(value));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")}`;
}
export const go = (value: number) => `${value.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} Go`;
