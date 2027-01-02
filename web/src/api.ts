export type Status = "queued" | "running" | "done" | "failed";

export interface Media {
  id: string; project: string; origin: "creation" | "import"; kind: "image" | "video"; status: Status; batch: string;
  title: string; prompt: string; model: string; ratio: string; resolution: string; width: number; height: number;
  seed: number | null; ext: string; favorite: boolean; keep: boolean; delete_at: number | null; error: string | null; seconds: number | null;
  created: number; finished: number | null;
  live?: { step: string; value: number; max: number; elapsed: number };
  receivedAt?: number; // horloge de la page, pour faire avancer le temps écoulé
}
export interface Project { id: string; name: string; default: boolean; count: number; cover: string | null; updated: number; shots: number; keep: boolean; film?: boolean }
export interface Character { id: string; name: string; description: string; portrait: string | null }
/** Place prise par les fichiers du compte. `quota_bytes` vaut null sans limite (administrateur). */
export interface Room { used_bytes: number; quota_bytes: number | null }
export interface Gpu { used: number | null; total: number | null; loaded: boolean; working: boolean; external: boolean; short: boolean }
export interface Model {
  id: string; name: string; kind: string; available: boolean; references?: boolean; languages?: string[];
  seconds?: Record<string, Record<string, number>>; load_seconds?: number; // temps d'une image : résolution, puis format
}
export interface Studio {
  models: Model[]; max_count: number; sizes: Record<string, Record<string, [number, number]>>; gpu?: Gpu; import_bytes: number;
  can_render: boolean; space: Room; // `gpu` : administrateur seulement
  credits: Credits; prices: Prices;
  film?: { lengths: Record<Length, [number, number]>; framings: string[]; cameras: string[]; takes_per_image: number; max_seconds: number; kinds?: string[]; max_movements?: number };
}

/** Crédits (AF-38). `balance` vaut null pour l'administrateur, qui ne paie rien. */
export interface Credits { balance: number | null; unlimited: boolean }
export type Price = "image" | "writing" | "video" | "upscale" | "upscale_1440" | "upscale_4k" | "film_short" | "film_normal";
export type Prices = Record<Price, number>;

/** Films (docs/api.md). Un film est un projet : même identifiant. */
export type Length = "short" | "normal";
export type Stage = "storyboard" | "images" | "videos" | "film";
export interface FilmLive { kind: "storyboard" | "shot" | "image" | "video" | "film"; shot: string | null; number: number | null; step: string; value: number; max: number; elapsed: number; receivedAt?: number }
export interface Film {
  id: string; name: string; idea: string; length: Length; auto: boolean; stage: Stage; state: "queued" | "running" | "waiting" | "blocked" | "done" | "cancelled";
  paused: boolean; revision: number; created: number; updated: number; since?: number; shots: number; progress: { done: number; total: number };
  estimate: { next_stop: number; total: number; starts_in: number; measured: boolean } | null;
  live: FilmLive | null; error: string | null; film: number | null; cover?: number | null; stale: boolean;
  approval_cost?: number; // valider les images ; sans tenir compte de l'illimité
}
export interface Take {
  id: number; kind: "image" | "video" | "film"; shot: string; number: number; prompt: string; seed: number | null; model: string; settings: Record<string, unknown>;
  seconds: number | null; duration: number | null; source: number | null; created: number; chosen: "user" | "auto" | null; discarded: string | null;
}
export interface Plan {
  id: string; summary: string; framing: string; action: string; movements: string[]; camera: string; keeps: string; characters: string[]; objects: string[]; place: string;
  lines: { character: string; text: string }[]; duration: number; error: string | null; rewriting: boolean; images: Take[]; videos: Take[]; pending?: { images: number; videos: number };
  free?: { images: number; videos: number }; // prises déjà payées, que la prochaine demande ne paiera pas
}
export interface Role {
  id: string; name: string; description: string; role: string; voice: string; kind: string; species: string; age: number; hair: string; eyes: string; outfit: string; mark: string; extra: string[];
}
export interface Thing { id: string; description: string }
export interface FilmDetail extends Film { title: string; characters: Role[]; places: Thing[]; objects: Thing[]; plans: Plan[]; montages?: Take[]; warnings?: string[] }
/** `mine: false` : demande d'un autre compte, sans nom, film ni lot. `owner` : à qui elle est, pour l'administrateur seulement ; null si le compte n'existe plus. `ahead` : pour un utilisateur, qui ne voit que les siennes, les demandes de tous placées avant. */
export interface QueueEntry { id: string; kind: "film" | "images" | "voice" | "upscale"; voice?: string | null; upscale?: string | null; job?: string | null; mine?: boolean; owner?: string | null; film?: string | null; batch?: string | null; name?: string; running: boolean; paused: boolean; estimate: number; starts_in: number; ahead?: number }
export interface QueueState { paused: boolean; waiting: string | null; error: string | null; holding: { id: string; stage: string; left: number; seconds: number } | null; entries: QueueEntry[] }
/** Voix (AF-43), administrateur seulement. Aucun chemin de fichier ne vient du serveur. */
export type Lang = "jpn" | "fra";
export type VoiceStep = "analysis" | "separation" | "speakers" | "review" | "drop";
export interface References { count: number; needed: number; missing: number }
export interface Voice {
  id: string; name: string; lang: Lang; usage: string; created: number; updated: number; busy: boolean;
  clips: Record<"total" | "uploading" | "waiting" | "running" | "question" | "done" | "failed" | "cancelled", number>;
  clean_minutes: number; target_minutes: number; doubts: number; references: References;
}
export interface Excerpt { n: number; duration_s: number }
/** `track` : quelle piste. `speakers` : combien de personnes, au plus `max`. `target` : laquelle est la personne à apprendre. */
export interface Question {
  id: string; kind: "track" | "speakers" | "target"; text: string; max: number | null; examples: Excerpt[];
  choices: { value: string; examples: Excerpt[]; passages?: number; speech_s?: number; language?: string; codec?: string; channel_layout?: string; title?: string }[];
}
export type ClipState = "uploading" | "waiting" | "running" | "question" | "done" | "failed" | "cancelled";
export type ClipAction = "complete" | "retry" | "redo" | "delete";
export interface Clip {
  id: string; name: string; size: number; received: number; created: number; duration_s: number | null; state: ClipState; step: VoiceStep | "upload" | null; error: string | null;
  speakers: number | null; track: string | null; recognized: "user" | "auto" | null; question: Question | null; actions: ClipAction[];
  result: { accepted: number; doubts: number; rejected: number; warnings: string[] } | null;
}
export interface VoiceDetail extends Omit<Voice, "clips"> { clips: Clip[] }
export interface VoiceShelf {
  usage: string; voices: Voice[]; emotions: string[]; disk: { free_bytes: number; reserve_bytes: number; available_bytes: number };
  limits: { file_bytes: number; clip_seconds: number; chunk_bytes: number; extensions: string[] };
}
/** `validated` : retenu, rejeté, ou null, à écouter. `applied` : réponse déjà écrite dans le jeu de données. */
export interface Passage {
  id: string; clip: string | null; start_s: number; end_s: number; duration_s: number; validated: boolean | null; by: "auto" | "manual"; emotion: string | null;
  reason: string | null; similarity: number | null; pitch_hz: number | null; applied: boolean;
}
export interface VoiceStatistics {
  clean_minutes: number; target_minutes: number; passages: { kept: number; doubt: number; rejected: number; held_for_test: number };
  emotions: { name: string; minutes: number; target: number | null }[]; pitches: { name: string; minutes: number }[];
  discarded: { rejected_minutes: number; too_short_minutes: number }; references: References; advice: string;
}
export interface VoiceLive { clip: string | null; step: VoiceStep; pause?: string | null; value: number; max: number; elapsed: number; receivedAt?: number }

/** Agrandir (AF-35). `seconds` comprend déjà la marge et la préparation de la carte : la page n'ajoute rien. */
export type Size = "1080p" | "1440p" | "4k";
export interface Flag { code: string; text: string }
export interface UpscaleModel {
  id: string; name: string; group: "anime" | "real"; sentence: string; scale: number; default: boolean; unconfirmed: boolean; slow: boolean;
  denoise: { min: number; max: number; default: number } | null; unavailable: string | null;
}
export type Phase = "preparing" | "upscaling" | "assembling" | "thermal" | "card" | "disk" | "yielding";
export type JobState = "queued" | "running" | "pausing" | "paused" | "done" | "failed" | "cancelled";
/** La vidéo entière. `refundable` : annuler maintenant rend les crédits. */
export interface UpscaleJob {
  id: string; video: string; model: string; resolution: Size; denoise: number | null; keep_colors: boolean; state: JobState; phase: Phase | null; step: string | null;
  width: number; height: number; container: string; cost: number; refunded: boolean; refundable: boolean; retry_cost: number | null; warnings: Flag[];
  error: string | null; waiting: string | null; ahead: number; frames_done: number; frames_total: number; chunks_done: number | null; chunks_total: number | null;
  elapsed: number; remaining_s: number | null; playable: boolean; play: { state: "none" | "preparing" | "ready" | "failed"; error: string | null } | null; created: number; finished: number | null; actions: ("pause" | "resume" | "cancel" | "retry" | "delete")[];
  result: { width: number; height: number; fps: string; frames: number; bytes: number; seconds: number; filename: string; complement: number | null; dropped: string[]; checked: boolean } | null;
}
export interface SampleItem { model: string; denoise: number | null; keep_colors: boolean; state: JobState; phase: Phase | null; step: string | null; error: string | null; waiting: string | null; done?: number; total?: number }
export interface Sample {
  id: string; video: string; start_s: number; seconds: number; resolution: Size; width: number; height: number; fps: string; frames: number; cost: number; refundable: boolean; created: number;
  original: { state: JobState; error: string | null }; items: SampleItem[]; actions: "cancel"[];
}
export interface UpscaleVideo {
  id: string; name: string; origin: "upload" | "film"; film: string | null; state: "uploading" | "checking" | "ready" | "refused"; progress?: number | null; error: string | null; code: string | null;
  size: number; received: number; created: number; updated: number; thumb: boolean; disk_bytes: number; busy: boolean; current: UpscaleJob | null; results: number; warnings: Flag[];
  info: { width: number; height: number; display_width: number; display_height: number; fps: string; frames: number; duration_s: number; variable_fps: boolean; interlaced: boolean; audio: number; subtitles: number; attachments: number; chapters: number } | null;
  resolutions: { id: Size; width: number | null; height: number | null; possible: boolean; reason: string | null }[];
}
export interface UpscaleDetail extends UpscaleVideo { sample: Sample | null; renders: UpscaleJob[] }
export interface Preparation { model: string; source: string; resolution: Size; state: "todo" | "queued" | "running" | "done" | "failed"; error: string | null }
export interface UpscaleShelf {
  videos: UpscaleVideo[]; models: UpscaleModel[]; resolutions: Size[]; films: { id: string; name: string; width: number; height: number; duration_s: number }[];
  limits: { file_bytes: number; chunk_bytes: number; sample_seconds: number; sample_models: number; sample_cost: number; extensions: string[] };
  disk: { free_bytes: number; reserve_bytes: number; available_bytes: number }; quota: { used_bytes: number; limit_bytes: number | null };
  active_sample: { video: string; sample: string } | null; preparation: Preparation[];
}
export interface Forecast { seconds: number; preparation_seconds: number; measured: boolean; bytes: number; out_bytes_low: number; out_bytes_high: number; work_bytes: number; enough_room: boolean; room_reason: string | null; complement: number | null; sample_seconds: number; warnings: Flag[] }
export interface Estimate { resolution: Size; width: number; height: number; container: string; container_reason: string | null; cost: number; starts_in: number; models: Record<string, Forecast> }
export interface UpscaleLive { id: string; job: string; model: string; phase: Phase | null; step: string | null; frames_done: number; frames_total: number; elapsed: number; remaining_s: number | null }

export const takeFile = (id: number) => `/api/takes/${id}/file`;
export const takeThumb = (id: number) => `/api/takes/${id}/thumb`;

/** Réserve disque du serveur (AF-44). `warn` : 80 % ou chiffre non fiable ; `full` : 88 %, rien de nouveau n'est accepté. Les chiffres ne sont montrés qu'à l'administrateur. */
export interface Disk {
  level: "ok" | "warn" | "full"; reliable: boolean; message: string | null; percent?: number | null; age_s?: number | null;
  data_percent?: number | null; meta_percent?: number | null; size_bytes?: number | null; pending_bytes?: number | null;
}

/** Suppression automatique. `days` vaut null pour « jamais » ; `suspended` : phrase, si elle s'est arrêtée par prudence. */
export interface Cleanup {
  days: number | null; active: boolean; suspended: string | null; warning_days: number; choices: (number | null)[];
  used_bytes: number; freed_bytes: number; next_at: number | null; error: string | null;
}
export interface CleanupItem {
  kind: "media" | "takes"; id: string; project: string; title: string; created: number | null; size: number; delete_at: number | null; reason: string | null;
}
export interface CleanupPreview {
  days: number; token: string; delete: CleanupItem[]; kept: CleanupItem[]; later: { count: number; bytes: number }; used_bytes: number; freed_bytes: number;
}
export interface CleanupLog extends Omit<CleanupItem, "delete_at"> { seq: number; at: number; days: number | null; files: string[]; state: "deleted" | "refused" | "pending" | "error" }

/** `admin` et `must_change_password` choisissent ce que l'écran montre. Les droits, eux, sont vérifiés par le serveur à chaque demande. */
export interface Session { uid: string; username: string; expires: number; remember: boolean; admin: boolean; must_change_password: boolean }
export interface Certificate { expires: number | null; error: string | null }
export interface OpenSession { id: string; device: string; address: string; created: number; last_seen: number; expires: number; current: boolean }
/** Un compte utilisateur, vu par l'administrateur. */
export interface Managed {
  uid: string; username: string; created: number; disabled: boolean; password_changed: number;
  must_change_password: boolean; password_expires: number | null; password_expired: boolean;
  credits: { balance: number; unlimited: boolean } | null; // null : jamais réglés, le compte ne peut pas encore créer
}
/** Compte supprimé dont les créations restent. Nom inconnu : « compte supprimé ». */
export interface Deleted { uid: string; username: string; count: number }
/** L'espace d'un autre compte, ouvert en lecture seule. `left` : secondes restantes, selon le serveur. */
export interface SpaceView { uid: string; username: string; expires: number; left: number; projects: Project[]; characters: Character[]; used_bytes: number }
/** Une ligne de l'activité. Les champs qui ne concernent pas ce `type` valent null ; un `type` inconnu reste affichable. */
export interface Who { uid: string; username: string | null; deleted: boolean }
export interface Activity { id: string; at: number; type: string; account: Who | null; by: Who | null; amount: number | null; balance: number | null; item: Price | null; value: number | null }
export interface Account { username: string; password_changed: number; sessions: OpenSession[]; certificate: Certificate }

export class ApiError extends Error {
  /** `wait` : secondes à attendre avant de recommencer, après trop d'essais. */
  constructor(message: string, public status: number, public wait = 0, public data?: any) { super(message); }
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
  if (reply.ok) {
    if (method !== "GET" && /^(accounts|credits)\b/.test(path)) emit("acted"); // une action de l'administrateur : l'activité se relit
    return data as T;
  }
  if (reply.status === 401 && path !== "session") emit("signed-out");
  if (reply.status === 402 || reply.status === 409 && data?.cost !== undefined) emit("recount"); // le solde ou le coût affiché n'était plus le bon
  if (reply.status === 507 && data?.pool) emit("disk"); // réserve du serveur : le bandeau se met à jour
  throw refusal(data, reply.status);
}

/** Le coût affiché, en paramètre d'adresse pour une route sans corps. */
export const asked = (cost?: number) => cost === undefined ? "" : `?cost=${cost}`;
/** Refus d'un coût dépassé : le nouveau est transmis, et l'erreur suit son cours. */
export const tell = (dearer?: (cost: number) => void) => (error: ApiError): never => {
  if (error.status === 409 && typeof error.data?.cost === "number") dearer?.(error.data.cost);
  throw error;
};

const refusal = (data: any, status: number) => {
  const detail = data?.detail;
  return new ApiError(typeof detail === "string" ? detail : "Demande refusée. Vérifie les champs, puis réessaie.", status, Number(data?.retry_after) || 0, data);
};

/** `space` : l'espace d'un autre compte, ouvert par l'administrateur. */
const mediaUrl = (space?: string) => `/api/${space ? `spaces/${space}/` : ""}media`;
export const fileUrl = (m: { id: string }, space?: string) => `${mediaUrl(space)}/${m.id}/file`;
export const thumbUrl = (id: string, space?: string) => `${mediaUrl(space)}/${id}/thumb`;

/** Le serveur prépare d'abord : ses refus arrivent ici. Le navigateur écrit ensuite le fichier, sans la mémoire de la page. */
export async function download(ids: string[]) {
  const { url } = await call<{ url: string }>("POST", "media/downloads", { ids });
  const link = document.createElement("a");
  link.href = url;
  link.download = ""; // en cas d'erreur, la page reste en place ; le nom vient du serveur
  link.click();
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
/** Un temps annoncé n'est qu'une estimation : arrondi, et toujours précédé de « environ ». */
export function about(value: number) {
  const m = Math.round(value / 60);
  return `environ ${value < 55 ? `${Math.max(5, Math.ceil(value / 5) * 5)} s` : m < 60 ? `${Math.max(1, m)} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${String(m % 60).padStart(2, "0")}` : ""}`}`;
}
export const many = (n: number, one: string, more = `${one}s`) => `${n} ${n > 1 ? more : one}`;
export const day = (at: number, short = false) => new Date(at * 1000).toLocaleDateString("fr-FR", { day: "numeric", month: short ? "short" : "long", year: short ? undefined : "numeric" });
export function weight(bytes: number) {
  const [size, unit] = bytes >= 1e9 ? [bytes / 1e9, "Go"] : bytes >= 1e6 ? [bytes / 1e6, "Mo"] : [bytes / 1e3, "ko"];
  return `${size.toLocaleString("fr-FR", { maximumFractionDigits: size < 10 ? 1 : 0 })} ${unit}`;
}
/** Une taille annoncée : « entre 1,4 et 1,9 Go », une seule valeur si les bornes se touchent, « 11 Mo au plus » si le haut dépasse quatre fois le bas. `short` : « 1,4 à 1,9 Go ». */
export function weights({ bytes, out_bytes_low: low, out_bytes_high: high }: { bytes: number; out_bytes_low: number; out_bytes_high: number }, short = false) {
  const [a, b] = [weight(low), weight(high)];
  if (a === b || high < low * 1.1) return `${short ? "" : "environ "}${weight(bytes)}`.replaceAll(" ", "\u00a0");
  if (high > low * 4) return `${b} au plus`.replaceAll(" ", "\u00a0"); // trop large pour dire quelque chose
  const [n, unit] = a.split(/ (?=\D+$)/), from = b.endsWith(` ${unit}`) ? n : a;
  return (short ? `${from} à ${b}` : `entre ${from} et ${b}`).replaceAll(" ", "\u00a0");
}
export const decimal1 = (value: number) => value.toLocaleString("fr-FR", { maximumFractionDigits: 1 });
export const go = (value: number) => `${value.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} Go`;
