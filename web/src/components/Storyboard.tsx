/** Storyboard d'un film : lecture en français, corrections, et ce qu'une correction écarte. */
import { Box, ChevronRight, Clock, Info, LoaderCircle, MapPin, Pencil, Plus, Sparkles, Trash2, TriangleAlert, UserRound, X } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { call, emit, many, type ApiError, type FilmDetail, type Length, type Plan, type Role, type Thing } from "../api";
import { useStore } from "../store";
import { secondsLong, Working } from "./Clips";
import { Cost, credits, Lacking, useCredits } from "./Credits";
import { cx, Dialog, Segmented } from "./ui";

export const FRAMINGS: Record<string, string> = { "extreme wide shot": "Plan très large", "wide shot": "Plan large", "full shot": "Plan en pied", "medium shot": "Plan moyen", "medium close-up": "Plan rapproché", "close-up": "Gros plan" };
const CAMERAS: Record<string, string> = { static: "Caméra fixe", "pan left": "Panoramique à gauche", "pan right": "Panoramique à droite", "push in": "La caméra avance", "pull back": "La caméra recule", follow: "La caméra suit" };
const KINDS: Record<string, string> = { girl: "Fille", boy: "Garçon", woman: "Femme", man: "Homme", animal: "Animal", robot: "Robot", creature: "Créature" };

interface Affected { plans: { id: string; images: number; videos: number }[]; film: boolean | number | null; cost?: number; /** coût accepté juste avant, si le prix a changé depuis */ was?: number; /** tout le storyboard */ all?: boolean; again: () => Promise<boolean> }
/** Envoie une correction. Si elle écarte des prises, le serveur le dit d'abord : `affected` demande alors confirmation.
    Chaque envoi porte le coût affiché (`shown`, 0 si aucun) : s'il a augmenté, le serveur refuse et la boîte redemande l'accord. */
function useCorrection(film: FilmDetail) {
  const { notify } = useStore();
  const { agree } = useCredits();
  const [affected, setAffected] = useState<Affected>();
  const [busy, setBusy] = useState(false);
  const send = async (method: string, path: string, body: object = {}, shown = 0, again?: { revision: number; discard: boolean }): Promise<boolean> => {
    const cost = agree(shown), revision = again?.revision ?? film.revision;
    const change = { ...body, revision, ...(again?.discard && { confirm: true }), ...(cost !== undefined && { cost }) };
    setBusy(true);
    try {
      const url = `films/${film.id}/${path}`;
      emit("corrected", await (method === "DELETE" ? call(method, `${url}?${new URLSearchParams(Object.entries(change).map(([k, v]) => [k, String(v)]))}`) : call(method, url, change)));
      return true;
    } catch (e) {
      const { status, data, message } = e as ApiError;
      if (status === 409 && data?.affected) setAffected({ ...data.affected, all: path === "storyboard/rewrite", was: again || !data.affected.plans.length ? cost : undefined, again: () => send(method, path, body, data.affected.cost ?? 0, { revision: data.revision ?? revision, discard: data.affected.plans.length > 0 }) });
      else if (status !== 401) { notify(message, true); if (status === 409) emit("storyboard", { film: film.id }); } // relire : le texte saisi reste, un nouvel envoi part de la version à jour
      return false;
    } finally { setBusy(false); }
  };
  return { send, affected, back: () => setAffected(undefined), busy };
}

/** Ce qui sera écarté, plan par plan, avant de confirmer. */
function Discards({ film, affected, action, busy, removed, onBack, onDone }: { removed?: boolean; film: FilmDetail; affected: Affected; action: string; busy: boolean; onBack: () => void; onDone: () => void }) {
  const number = (id: string) => film.plans.findIndex((p) => p.id === id) + 1;
  const { pays, lacks, afford } = useCredits();
  const cost = pays ? affected.cost ?? 0 : 0;
  const later = !film.auto ? "refaites quand tu valideras" : film.paused || film.state === "cancelled" ? "refaites quand tu reprendras le film" : "refaites tout de suite, sans attendre ton accord : ce film est en « Sans arrêt »";
  const nothing = !affected.plans.length, redone = nothing && affected.all && film.plans.some((p) => p.images.length + p.videos.length > 0); // déjà écartées : le nouveau storyboard repart de zéro
  const moved = pays && affected.was !== undefined && affected.was !== cost && !redone;
  return <div className="discards" role="alert">
    {moved && <p className="changed"><Info size={15} aria-hidden /><span>Le prix a changé : {credits(cost)} au lieu de {credits(affected.was!)}. Rien n'a été fait ni payé. Ton texte est toujours là.</span></p>}
    {(!nothing || redone) && <p>{nothing ? "Tout est à refaire à partir du nouveau storyboard." : removed ? "Ces prises partent avec le plan." : `Ces prises ne correspondront plus au texte. Elles seront écartées, puis ${later}.`}</p>}
    {(affected.plans.length > 0 || !!affected.film) && <ul>{affected.plans.map((p) => <li key={p.id}><b>Plan {number(p.id)}</b><span>{[p.images && many(p.images, "image"), p.videos && many(p.videos, "vidéo")].filter(Boolean).join(" et ") || "rien de calculé"}</span></li>)}
      {!!affected.film && <li><b>Film</b><span>le montage ne suivra plus tes choix</span></li>}</ul>}
    {!nothing && <p className="muted">{removed ? "Elles ne seront plus visibles ici. Leurs fichiers restent sur le disque jusqu'à la suppression du film." : "Rien n'est effacé : tu pourras les revoir, mais plus les choisir."}</p>}
    {cost > 0 && !lacks(cost) && (!nothing || redone) && <p>Ces calculs se paient maintenant, en confirmant.</p>}
    <Lacking cost={cost} />
    <footer><button type="button" className="button" data-autofocus autoFocus onClick={onBack}>Revenir au texte</button>
      <button type="button" className={cx("button", nothing ? "primary" : "danger-solid")} disabled={busy} aria-disabled={!!lacks(cost) || undefined} onClick={async () => { if (afford(cost) && await affected.again()) onDone(); }}>{action}{cost > 0 && <Cost value={cost} />}</button></footer>
  </div>;
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const NAMES: Record<string, string> = { summary: "résumé", lines: "répliques", duration: "durée", framing: "cadrage", action: "pose de départ", movements: "mouvements", camera: "caméra", keeps: "ce qui ne change pas", characters: "personnages", objects: "objets", place: "décor",
  name: "nom", role: "rôle", voice: "voix", kind: "type", species: "espèce", age: "âge", hair: "cheveux", eyes: "yeux", outfit: "tenue", mark: "signe distinctif", extra: "autres détails", description: "description", idea: "idée", length: "longueur" };
/** Texte en cours de correction. Seul ce que tu touches est retenu et envoyé ; le reste suit ce qui change ailleurs (autre onglet, Qwen4). */
function useDraft<T extends object>(now: T) {
  const [draft, setDraft] = useState<Partial<T>>({});
  const [seen, setSeen] = useState(now);
  const keys = Object.keys(draft) as (keyof T & string)[];
  const clash = keys.filter((k) => !same(now[k], seen[k]) && !same(now[k], draft[k]));
  return {
    value: { ...now, ...draft }, draft, set: (change: Partial<T>) => setDraft((d) => ({ ...d, ...change })),
    guard: { clash: clash.length ? `Changé ailleurs pendant ta correction : ${clash.map((k) => NAMES[k] ?? k).join(", ")}. Ton texte est toujours là. Enregistre encore pour le garder, ou annule pour garder l'autre.` : "", accept: () => setSeen(now) },
    changes: (clean: Partial<T> = {}) => Object.fromEntries(keys.map((k) => [k, clean[k] ?? draft[k]] as const).filter(([k, v]) => !same(v, now[k]))),
  };
}
/** Pour ce qui remplace ou supprime : prévenir si la cible a changé depuis l'ouverture. */
function useSeen(now: unknown, text: string) {
  const [seen, setSeen] = useState(now);
  return { clash: same(now, seen) ? "" : text, accept: () => setSeen(now) };
}
const textOf = ({ images: _i, videos: _v, pending: _p, error: _e, rewriting: _r, ...text }: Plan) => text;
const rows = (list: string[]) => list.map((x) => x.trim()).filter(Boolean);
const tooMany = (list: string[] | undefined, max: number, what: string) => list && rows(list).length > max ? `${what} : ${max} lignes au plus, tu en as ${rows(list).length}.` : "";

/** Boîte de correction : le formulaire, puis la confirmation à sa place. Le texte saisi reste. */
function CorrectionDialog({ film, title, action, confirm, wide, onClose, submit, children, guard, problem, ready = true, cost = 0 }: {
  film: FilmDetail; title: string; action: string; confirm: string; wide?: boolean; onClose: () => void; children: ReactNode; ready?: boolean; /** payé même si rien n'est écarté */ cost?: number;
  guard: { clash: string; accept: () => void }; problem?: string;
  submit: (send: ReturnType<typeof useCorrection>["send"]) => Promise<boolean>;
}) {
  const { send, affected, back, busy } = useCorrection(film);
  const { lacks, afford } = useCredits();
  const [told, setTold] = useState("");
  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy || problem || !afford(cost)) return;
    setTold(guard.clash);
    if (guard.clash) guard.accept(); // dit une fois ; le prochain envoi est un choix
    else if (await submit(send)) onClose();
  };
  return <Dialog title={affected?.plans.length ? "Des prises seront écartées" : title} wide={wide} firm onClose={onClose}>
    {affected && <Discards key={affected.cost} film={film} affected={affected} action={affected.plans.length ? confirm : action} busy={busy} onBack={back} onDone={onClose} />}
    <form onSubmit={onSubmit} hidden={!!affected}>{children}
      {told && <p className="changed" role="alert"><Info size={15} aria-hidden /><span>{told}</span></p>}{problem && <p className="plan-error" role="alert">{problem}</p>}<Lacking cost={cost} />
      <footer><button type="button" className="button" onClick={onClose}>Annuler</button><button className="button primary" disabled={busy || !ready || !!problem} aria-disabled={!!lacks(cost) || undefined}>{action}{cost > 0 && <Cost value={cost} />}</button></footer></form>
  </Dialog>;
}

const Select = ({ label, value, options, names = {}, onChange }: { label: string; value: string; options: string[]; names?: Record<string, string>; onChange: (v: string) => void }) =>
  <label className="field">{label}<select value={value} onChange={(e) => onChange(e.target.value)}>
    {(options.includes(value) ? options : [value, ...options]).map((o) => <option key={o} value={o}>{names[o] ? `${names[o]} (${o})` : o || "Aucun"}</option>)}</select></label>;
const Area = ({ label, value, onChange, rows = 2, max, note }: { label: string; value: string; onChange: (v: string) => void; rows?: number; max?: number; note?: string }) =>
  <label className="field">{label}<textarea value={value} rows={rows} maxLength={max} onChange={(e) => onChange(e.target.value)} />{note && <small>{note}</small>}</label>;
const Checks = ({ label, all, value, max, onChange }: { label: string; all: { id: string; name: string }[]; value: string[]; max: number; onChange: (v: string[]) => void }) => all.length === 0 ? null :
  <fieldset className="field"><legend>{label} <small>({max} au plus)</small></legend><div className="chips">{all.map((o) => <button key={o.id} type="button" aria-pressed={value.includes(o.id)}
    disabled={!value.includes(o.id) && value.length >= max} onClick={() => onChange(value.includes(o.id) ? value.filter((x) => x !== o.id) : [...value, o.id])}>{o.name}</button>)}</div></fieldset>;

function Fold({ title, children, open: start = false }: { title: string; children: ReactNode; open?: boolean }) {
  const [open, setOpen] = useState(start);
  return <><button type="button" className="fold" aria-expanded={open} onClick={() => setOpen(!open)}><ChevronRight size={15} aria-hidden />{title}</button>{open && children}</>;
}

export function ShotDialog({ film, plan, number, onClose }: { film: FilmDetail; plan: Plan; number: number; onClose: () => void }) {
  const { studio } = useStore();
  const { value: p, draft, set, guard, changes } = useDraft(plan);
  const max = studio.film?.max_movements ?? 3;
  const submit = async (send: ReturnType<typeof useCorrection>["send"]) => {
    const body = changes({ ...(draft.movements && { movements: rows(draft.movements) }), ...(draft.lines && { lines: draft.lines.map((l) => ({ ...l, text: l.text.trim() })).filter((l) => l.text) }) });
    return Object.keys(body).length ? send("PATCH", `shots/${plan.id}`, body) : true;
  };
  const line = (i: number, change: Partial<Plan["lines"][0]>) => set({ lines: p.lines.map((l, n) => n === i ? { ...l, ...change } : l) });
  return <CorrectionDialog film={film} title={`Corriger le plan ${number}`} action="Enregistrer" confirm="Corriger et écarter" wide onClose={onClose} submit={submit} guard={guard} problem={tooMany(draft.movements, max, "Mouvements")}>
    <Area label="Résumé, pour toi" value={p.summary} onChange={(summary) => set({ summary })} note="Ne change ni l'image ni la vidéo." />
    <fieldset className="field lines-field"><legend>Répliques <small>(2 au plus, en français)</small></legend>
      {p.lines.map((l, i) => <div key={i} className="line-edit">
        <select aria-label={`Personnage de la réplique ${i + 1}`} value={l.character} onChange={(e) => line(i, { character: e.target.value })}>{film.characters.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
        <input aria-label={`Réplique ${i + 1}`} value={l.text} onChange={(e) => line(i, { text: e.target.value })} />
        <button type="button" className="icon-button" aria-label={`Retirer la réplique ${i + 1}`} title="Retirer" onClick={() => set({ lines: p.lines.toSpliced(i, 1) })}><X size={16} /></button></div>)}
      {p.lines.length < 2 && film.characters.length > 0 && <button type="button" className="button small" onClick={() => set({ lines: [...p.lines, { character: p.characters[0] ?? film.characters[0].id, text: "" }] })}><Plus size={14} aria-hidden />Ajouter une réplique</button>}
    </fieldset>
    <label className="field duration-field">Durée, en secondes<input type="number" min={2} max={studio.film?.max_seconds ?? 5} step="any" value={p.duration} required onChange={(e) => set({ duration: e.target.valueAsNumber || 0 })} />
      <small>De 2 à 5 s. La changer demande une nouvelle vidéo.</small></label>
    <Fold title="Ce que l'image montre, en anglais"><p className="fold-note">Un changement ici demande de nouvelles images, puis une nouvelle vidéo.</p>
      <div className="two"><Select label="Cadrage" value={p.framing} options={studio.film?.framings ?? []} names={FRAMINGS} onChange={(framing) => set({ framing })} />
        <Select label="Décor" value={p.place} options={film.places.map((x) => x.id)} onChange={(place) => set({ place })} /></div>
      <Area label="Pose de départ" rows={4} value={p.action} onChange={(action) => set({ action })} />
      <Checks label="Personnages à l'image" max={2} all={film.characters} value={p.characters} onChange={(characters) => set({ characters })} />
      <Checks label="Objets à l'image" max={3} all={film.objects.map((o) => ({ id: o.id, name: o.id }))} value={p.objects} onChange={(objects) => set({ objects })} /></Fold>
    <Fold title="Ce qui bouge, en anglais"><p className="fold-note">Un changement ici demande une nouvelle vidéo. Les images restent.</p>
      <Area label="Mouvements" rows={3} value={p.movements.join("\n")} onChange={(v) => set({ movements: v.split("\n") })} note={`Un par ligne, dans l'ordre, ${max} au plus.`} />
      <Select label="Caméra" value={p.camera} options={studio.film?.cameras ?? []} names={CAMERAS} onChange={(camera) => set({ camera })} />
      <Area label="Ce qui ne change pas" value={p.keeps} onChange={(keeps) => set({ keeps })} /></Fold>
  </CorrectionDialog>;
}

const PLUS = " S'il faut aussi refaire des images ou des vidéos, le prix total s'affichera avant de confirmer.";
export function RewriteDialog({ film, plan, number, onClose }: { film: FilmDetail; plan: Plan; number: number; onClose: () => void }) {
  const [instruction, setInstruction] = useState("");
  const cost = useCredits().price("writing");
  const guard = useSeen(textOf(plan), "Ce plan a changé ailleurs depuis que tu as ouvert cette boîte. Clique encore pour le réécrire quand même.");
  return <CorrectionDialog film={film} title={`Réécrire le plan ${number}`} action="Réécrire" confirm="Réécrire et écarter" cost={cost} onClose={onClose} guard={guard}
    submit={(send) => send("POST", `shots/${plan.id}/rewrite`, instruction.trim() ? { instruction: instruction.trim() } : {}, cost)}>
    <p className="muted">Qwen4 réécrit ce plan seul. Les autres ne changent pas.{cost > 0 && PLUS}</p>
    <Area label="Consigne, en français (facultative)" rows={3} max={500} value={instruction} onChange={setInstruction} note="Par exemple : « Plus calme, elle reste assise et regarde la pluie. »" />
  </CorrectionDialog>;
}
export function RewriteAllDialog({ film, onClose }: { film: FilmDetail; onClose: () => void }) {
  const [idea, setIdea] = useState(film.idea);
  const [length, setLength] = useState<Length>(film.length);
  const cost = useCredits().price("writing");
  const guard = useSeen(film.revision, "Le storyboard a changé ailleurs depuis que tu as ouvert cette boîte. Clique encore pour tout réécrire quand même.");
  return <CorrectionDialog film={film} title="Réécrire tout le storyboard" action="Réécrire" confirm="Tout réécrire et écarter" cost={cost} ready={!!idea.trim()} onClose={onClose} guard={guard}
    submit={(send) => send("POST", "storyboard/rewrite", { idea: idea.trim(), length }, cost)}>
    <p className="muted">Tes corrections seront remplacées. L'ancien storyboard reste affiché jusqu'à ce que le nouveau soit écrit.{cost > 0 && PLUS}</p>
    <Area label="Idée" rows={5} max={1000} value={idea} onChange={setIdea} />
    <div className="field">Durée<LengthChoice value={length} onChange={setLength} /></div>
  </CorrectionDialog>;
}
export function LengthChoice({ value, onChange }: { value: Length; onChange: (v: Length) => void }) {
  const { studio } = useStore();
  const { short, normal } = studio.film?.lengths ?? { short: [4, 6], normal: [6, 10] };
  return <Segmented label="Durée" value={value} onChange={onChange} options={[{ id: "short", label: `Court, ${short[0]} à ${short[1]} plans` }, { id: "normal", label: `Normal, ${normal[0]} à ${normal[1]} plans` }]} />;
}
export function DeleteShotDialog({ film, plan, number, onClose }: { film: FilmDetail; plan: Plan; number: number; onClose: () => void }) {
  const { send, affected, back, busy } = useCorrection(film);
  const guard = useSeen(textOf(plan), "Ce plan vient de changer ailleurs. Vérifie-le, puis clique encore pour le supprimer.");
  const [told, setTold] = useState("");
  const remove = async () => { setTold(guard.clash); if (guard.clash) guard.accept(); else if (await send("DELETE", `shots/${plan.id}`)) onClose(); };
  return <Dialog title={affected ? "Des prises seront écartées" : `Supprimer le plan ${number} ?`} onClose={onClose}>
    {affected ? <Discards film={film} affected={affected} removed action="Supprimer et écarter" busy={busy} onBack={back} onDone={onClose} /> : <>
      <p className="muted">« {plan.summary} » quitte le storyboard. Vérifie que les plans voisins s'enchaînent encore.</p>
      {told && <p className="changed" role="alert"><Info size={15} aria-hidden /><span>{told}</span></p>}
      <footer><button type="button" className="button" data-autofocus onClick={onClose}>Annuler</button>
        <button type="button" className="button danger-solid" disabled={busy} onClick={remove}>Supprimer</button></footer></>}
  </Dialog>;
}

type Sheet = { kind: "characters"; item: Role } | { kind: "places" | "objects"; item: Thing };
export function SheetDialog({ film, sheet, onClose }: { film: FilmDetail; sheet: Sheet; onClose: () => void }) {
  const { studio } = useStore();
  const now = (film[sheet.kind] as (Partial<Role> & Thing)[]).find((x) => x.id === sheet.item.id) ?? sheet.item; // la fiche à jour
  const { value: c, draft, set, guard, changes } = useDraft<Partial<Role> & Thing>(now);
  const person = sheet.kind === "characters", old = person && !c.kind; // storyboard ancien, sans fiche
  const field = (key: "hair" | "eyes" | "outfit" | "mark" | "species" | "name" | "role" | "voice", label: string, note?: string) =>
    <label className="field">{label}<input value={c[key] ?? ""} onChange={(e) => set({ [key]: e.target.value })} />{note && <small>{note}</small>}</label>;
  const submit = async (send: ReturnType<typeof useCorrection>["send"]) => {
    const body = changes({ ...(draft.extra && { extra: rows(draft.extra) }), ...(draft.description !== undefined && { description: draft.description.trim() }) });
    return Object.keys(body).length ? send("PUT", `${sheet.kind}/${c.id}`, body) : true;
  };
  const title = person ? `Corriger la fiche de ${sheet.item.name}` : sheet.kind === "places" ? `Corriger le décor « ${c.id} »` : `Corriger l'objet « ${c.id} »`;
  const text = <Area label="Description, en anglais" rows={5} value={c.description} onChange={(description) => set({ description })} note="Ce texte est ajouté mot pour mot aux plans concernés. Le changer refait leurs images." />;
  return <CorrectionDialog film={film} title={title} action="Enregistrer" confirm="Corriger et écarter" wide={person} onClose={onClose} ready={person ? !!c.name?.trim() : !!c.description.trim()}
    submit={submit} guard={guard} problem={tooMany(draft.extra, 3, "Autres détails")}>
    {!person ? text : <>
      {field("name", "Nom")}{field("role", "Rôle, pour toi")}{field("voice", "Voix", "Servira quand le film aura des voix.")}
      {old ? text : <Fold title="Apparence, en anglais" open><p className="fold-note">Un changement ici refait les images de tous les plans où ce personnage apparaît.</p>
        <div className="two"><Select label="Type" value={c.kind ?? ""} options={studio.film?.kinds ?? Object.keys(KINDS)} names={KINDS} onChange={(kind) => set({ kind })} />
          <label className="field">Âge<input type="number" min={0} max={999} value={c.age ?? 0} onChange={(e) => set({ age: Math.round(e.target.valueAsNumber) || 0 })} /><small>0 s'il n'a pas de sens.</small></label></div>
        {field("species", "Espèce", "« none » pour un humain.")}
        <div className="two">{field("hair", "Cheveux ou pelage")}{field("eyes", "Yeux")}</div>
        {field("outfit", "Tenue")}{field("mark", "Signe distinctif")}
        <Area label="Autres détails" value={(c.extra ?? []).join("\n")} onChange={(v) => set({ extra: v.split("\n") })} note="Un par ligne, 3 au plus." /></Fold>}
    </>}
  </CorrectionDialog>;
}

type Box = { kind: "edit" | "rewrite" | "delete"; id: string } | { kind: "all" } | { kind: "sheet"; sheet: Sheet };
export function Storyboard({ film, warnings, clearWarnings }: { film: FilmDetail; warnings: string[]; clearWarnings: () => void }) {
  const [box, setBox] = useState<Box>();
  const close = () => setBox(undefined);
  const writing = film.stage === "storyboard" && (film.state === "queued" || film.state === "running") && !film.plans.some((p) => p.rewriting);
  const total = film.plans.reduce((sum, p) => sum + p.duration, 0);
  const who = (id: string) => film.characters.find((c) => c.id === id)?.name ?? id;
  const at = box && "id" in box ? film.plans.findIndex((p) => p.id === box.id) : -1;
  const plan = film.plans[at];

  return <div className={cx("board", !film.plans.length && "empty")}>
    <section className="board-main">
      <div className="board-head"><div><h2>{film.title && film.title !== film.name ? film.title : "Storyboard"}</h2><p className="facts">{film.plans.length > 0 && [many(film.plans.length, "plan"), secondsLong(total)].map((x) => <span key={x}>{x}</span>)}</p>{film.plans.length > 0 && <p className="muted small-text">Film muet : les répliques se lisent, elles ne s'entendent pas encore.</p>}</div>
        {film.plans.length > 0 && <button type="button" className="button small" disabled={writing} onClick={() => setBox({ kind: "all" })}><Sparkles size={14} aria-hidden />Tout réécrire</button>}</div>
      <Idea text={film.idea} />
      {writing && <p className="writing" role="status">{film.state === "running" ? <LoaderCircle size={16} className="spin" aria-hidden /> : <Clock size={16} aria-hidden />}{film.plans.length ? "Un nouveau storyboard s'écrit. Voici encore l'ancien." : film.state === "running" ? <>Qwen4 écrit l'histoire, les personnages et les plans. {film.live && <Working film={film} />}</> : "Le storyboard s'écrira dès que son tour arrive."}</p>}
      {warnings.length > 0 && <div className="changed" role="alert"><TriangleAlert size={15} aria-hidden /><div>{warnings.map((w) => <p key={w}>{w}</p>)}</div><button type="button" className="icon-button small" aria-label="Fermer l'avertissement" onClick={clearWarnings}><X size={14} /></button></div>}
      {writing && !film.plans.length ? <div className="skeleton plan-skeleton" aria-hidden>{[0, 1, 2, 3].map((i) => <i key={i} />)}</div> :
        <ol className="plans">{film.plans.map((p, i) => <li key={p.id} className={cx("plan", p.rewriting && "rewriting")}>
          <b className="plan-number" aria-hidden>{i + 1}</b>
          <div className="plan-body">
            <h3><span className="sr-only">Plan {i + 1}. </span>{p.summary || p.action}</h3>
            {p.lines.map((l, n) => <p key={n} className="line"><b>{who(l.character)}</b> « {l.text} »</p>)}
            <p className="facts">{[secondsLong(p.duration), FRAMINGS[p.framing] ?? p.framing, p.characters.map(who).join(" et "), p.place].filter(Boolean).map((x, n) => <span key={n}>{x}</span>)}</p>
            {p.rewriting && <p className="working"><LoaderCircle size={15} className="spin" aria-hidden />Qwen4 réécrit ce plan.</p>}
            {p.error && <p className="plan-error">{p.error}</p>}
            <Fold title="Textes envoyés aux modèles, en anglais"><dl className="english"><dt>Cadrage</dt><dd>{p.framing}</dd><dt>Pose de départ</dt><dd>{p.action}</dd>
              {p.movements.length > 0 && <><dt>Mouvements</dt><dd>{p.movements.join(" ")}</dd></>}{p.camera && <><dt>Caméra</dt><dd>{p.camera}</dd></>}{p.keeps && <><dt>Ne change pas</dt><dd>{p.keeps}</dd></>}{p.objects.length > 0 && <><dt>Objets</dt><dd>{p.objects.join(", ")}</dd></>}</dl></Fold>
          </div>
          <div className="plan-actions">
            <button type="button" className="icon-button" disabled={writing || p.rewriting} aria-label={`Corriger le plan ${i + 1}`} title="Corriger" onClick={() => setBox({ kind: "edit", id: p.id })}><Pencil size={16} /></button>
            <button type="button" className="icon-button" disabled={writing || p.rewriting} aria-label={`Réécrire le plan ${i + 1}`} title="Réécrire avec une consigne" onClick={() => setBox({ kind: "rewrite", id: p.id })}><Sparkles size={16} /></button>
            <button type="button" className="icon-button" disabled={writing || p.rewriting || film.plans.length < 2} aria-label={`Supprimer le plan ${i + 1}`} title={film.plans.length < 2 ? "Un film garde au moins un plan" : "Supprimer"} onClick={() => setBox({ kind: "delete", id: p.id })}><Trash2 size={16} /></button>
          </div></li>)}</ol>}
    </section>
    {film.plans.length > 0 && <aside className="sheets" aria-label="Fiches">
      <Sheets title="Personnages" icon={UserRound} items={film.characters.map((c) => ({ id: c.id, name: c.name, text: c.role, english: c.description, open: () => setBox({ kind: "sheet", sheet: { kind: "characters", item: c } }) }))} off={writing} />
      <Sheets title="Décors" icon={MapPin} items={film.places.map((x) => ({ id: x.id, name: x.id, english: x.description, open: () => setBox({ kind: "sheet", sheet: { kind: "places", item: x } }) }))} off={writing} />
      <Sheets title="Objets" icon={Box} items={film.objects.map((x) => ({ id: x.id, name: x.id, english: x.description, open: () => setBox({ kind: "sheet", sheet: { kind: "objects", item: x } }) }))} off={writing} />
    </aside>}
    {box?.kind === "edit" && plan && <ShotDialog film={film} plan={plan} number={at + 1} onClose={close} />}
    {box?.kind === "rewrite" && plan && <RewriteDialog film={film} plan={plan} number={at + 1} onClose={close} />}
    {box?.kind === "delete" && plan && <DeleteShotDialog film={film} plan={plan} number={at + 1} onClose={close} />}
    {box?.kind === "all" && <RewriteAllDialog film={film} onClose={close} />}
    {box?.kind === "sheet" && <SheetDialog film={film} sheet={box.sheet} onClose={close} />}
  </div>;
}

function Idea({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  if (!text) return null;
  return <div className="idea"><p className={cx(!open && "clamped")}><b>Ton idée</b> {text}</p>{text.length > 180 && <button type="button" className="link" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Réduire" : "Lire tout"}</button>}</div>;
}
function Sheets({ title, icon: Icon, items, off }: { title: string; icon: typeof Info; items: { id: string; name: string; text?: string; english: string; open: () => void }[]; off: boolean }) {
  if (!items.length) return null;
  return <section><h2><Icon size={15} aria-hidden />{title}</h2>{items.map((x) => <button key={x.id} type="button" className="sheet" disabled={off} title="Corriger la fiche" onClick={x.open}>
    <b>{x.name}</b>{x.text && <span>{x.text}</span>}<small>{x.english}</small><Pencil size={14} aria-hidden /></button>)}</section>;
}
