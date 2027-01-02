/** Envoi des clips vers une voix, ou des vidéos à agrandir, hors de React : il continue quand on change de page. Un fichier à la fois, un morceau à la fois.
 *  Le serveur dit ce qu'il a reçu ; la page repart toujours de là. Un fichier n'est jamais lu en entier en mémoire. */
import { useSyncExternalStore } from "react";
import { call, emit, events, type ApiError, type Clip } from "./api";

/** `cut` : réseau coupé, nouvel essai seul. `session` : attend la reconnexion. `full` : disque plein, attend « Réessayer ». */
export type Phase = "waiting" | "reading" | "sending" | "checking" | "cut" | "session" | "full" | "refused";
export interface Upload {
  key: number; voice: string | null; file: File; speakers: number | null; clip: string | null; sent: number; phase: Phase; error: string;
  since: number; from: number; // début de l'envoi en cours, pour estimer la fin
}

const MO = 1_048_576;
let list: Upload[] = [], serial = 0, running = false;
const watchers = new Set<() => void>();

export const pending = (u: Upload) => u.phase !== "refused";
const warn = (e: BeforeUnloadEvent) => e.preventDefault();
function publish(next: Upload[]) {
  list = next;
  removeEventListener("beforeunload", warn);
  if (list.some(pending)) addEventListener("beforeunload", warn); // seulement pendant un envoi : sinon la page serait toujours retenue
  watchers.forEach((w) => w());
}
const change = (key: number, now: Partial<Upload>) => publish(list.map((u) => u.key === key ? { ...u, ...now } : u));
const find = (key: number) => list.find((u) => u.key === key);
const watch = (w: () => void) => { watchers.add(w); return () => { watchers.delete(w); }; };
export const useUploads = () => useSyncExternalStore(watch, () => list);

/** `voice` vaut null pour une vidéo à agrandir. */
export function addUploads(voice: string | null, files: { file: File; speakers: number | null }[]) {
  const known = (f: File) => list.some((u) => u.voice === voice && u.phase !== "refused" && u.file.name === f.name && u.file.size === f.size && u.file.lastModified === f.lastModified);
  publish([...list, ...files.filter(({ file }) => !known(file)).map(({ file, speakers }): Upload =>
    ({ key: ++serial, voice, file, speakers, clip: null, sent: 0, phase: "waiting", error: "", since: 0, from: 0 }))]);
  run();
}
export const retryUpload = (key: number) => { change(key, { phase: "waiting", error: "" }); run(); };
export const dropUpload = (key: number) => publish(list.filter((u) => u.key !== key));
/** Oublie les envois : d'une voix supprimée, ou tous à la déconnexion. */
export const dropUploads = (voice?: string) => publish(voice ? list.filter((u) => u.voice !== voice) : []);

async function run() {
  if (running) return;
  running = true;
  try { for (let u; (u = list.find((x) => x.phase === "waiting"));) await send(u); } finally { running = false; }
}

class Unreadable extends Error {}
const bytes = (part: Blob) => part.arrayBuffer().catch(() => { throw new Unreadable("Ce fichier n'est plus lisible sur ton appareil : il a été déplacé, modifié ou débranché. Choisis-le à nouveau."); });
/** Premier Mo suivi du dernier Mo, comme le serveur. */
async function fingerprint(file: File) {
  const both = await bytes(new Blob([file.slice(0, MO), file.slice(Math.max(0, file.size - MO))]));
  return [...new Uint8Array(await crypto.subtle.digest("SHA-256", both))].map((b) => b.toString(16).padStart(2, "0")).join("");
}
/** Attend un événement de la page, ou au plus `ms`. */
const until = (name: string, ms?: number) => new Promise<void>((done) => {
  const end = () => { clearTimeout(timer); events.removeEventListener(name, end); done(); };
  const timer = ms === undefined ? undefined : setTimeout(end, ms);
  events.addEventListener(name, end);
});

async function send({ key, voice, file, speakers }: Upload) {
  const { size } = file, path = voice === null ? "upscales" : `voices/${voice}/clips`;
  const changed = () => voice === null ? emit("upscale", { id: clip }) : emit("voice", { id: voice });
  let head = "", clip = "", chunk = 0, failures = 0, stuck = 0;
  let at: number | null = null; // reçu par le serveur ; null : à lui demander
  let doing: "open" | "chunk" | "complete" = "open";
  change(key, { phase: "reading", error: "" });
  while (find(key)) { // retiré de la liste : l'envoi est arrêté
    try {
      head ||= await fingerprint(file);
      if (at === null) {
        doing = "open";
        const open = await call<Clip & { chunk_bytes: number }>("POST", path, { name: file.name, size, head, speakers: speakers ?? undefined }, 30_000);
        if (!find(key)) { call("DELETE", `${path}/${open.id}`).catch(() => {}); return; } // arrêté pendant l'ouverture
        clip = open.id; chunk = open.chunk_bytes; at = open.received;
        change(key, { clip, sent: at, phase: "sending", error: "", since: performance.now(), from: at });
        changed();
      }
      while (at < size) {
        doing = "chunk";
        const part = await bytes(file.slice(at, at + chunk));
        if (!find(key)) return;
        const reply: { received: number } = await call("PUT", `${path}/${clip}/chunk?offset=${at}`, new Blob([part]), 120_000);
        if (reply.received > at) { failures = 0; stuck = 0; }
        at = reply.received;
        change(key, { sent: at, phase: "sending", error: "" });
        if (!find(key)) return;
      }
      doing = "complete";
      change(key, { sent: size, phase: "checking", error: "" });
      const done = await call<Clip>("POST", `${path}/${clip}/complete`, undefined, 600_000);
      if (voice !== null) emit("clip_received", { id: voice, clip: done }); // le clip prend aussitôt la suite dans la liste
      changed();
      dropUpload(key);
      return;
    } catch (error) {
      if (!find(key)) return;
      const { status, message, data } = error as ApiError;
      const refuse = (text = message) => { change(key, { phase: "refused", error: text }); changed(); };
      if (error instanceof Unreadable || status === undefined) return refuse();
      if (status === 401) {
        change(key, { phase: "session" });
        await until("verified");
        if (doing === "chunk") at = null;
      } else if (status === 404 && doing === "complete" && failures) return refuse("Le serveur n'a pas gardé ce clip : fichier refusé au contrôle pendant la coupure, ou supprimé. Vérifie que c'est une vidéo MP4, MKV ou MOV" + (voice === null ? "" : " d'au plus 45 min") + ", puis dépose-la à nouveau.");
      else if (status === 409 && typeof data?.received === "number") {
        stuck = at !== null && data.received > at ? 0 : stuck + 1; // reçu d'un autre onglet : le dépôt avance, ce n'est pas un blocage
        if (stuck > 5) return refuse();
        at = data.received; change(key, { sent: data.received });
      } else if (status === 409 && doing === "chunk") at = size; // déjà terminé : le contrôle le confirmera
      else if (status === 507 || status === 413 && data?.quota) { change(key, { phase: "full", error: message }); changed(); return; } // les suivants, plus petits, passent peut-être
      else if (status === 0 || status >= 500) {
        if (status && failures >= 5) return refuse();
        change(key, { phase: "cut" });
        await until("reconnected", Math.min(15_000, 1000 * 2 ** failures++));
        if (doing === "chunk") at = null; // un morceau a pu arriver ; après un contrôle, rouvrir serait refusé
      } else return refuse();
    }
  }
}
