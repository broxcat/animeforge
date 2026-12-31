/** Les passages découpés : écouter les douteux un par un, puis relire les retenus et les rejetés. */
import { ArrowLeft, ArrowRight, Check, CircleCheck, Headphones, Pencil, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { call, many, type Passage, type VoiceDetail } from "../api";
import { listen } from "../films";
import { useSaved, useStore } from "../store";
import { clock, Listen, play, stopSound, toggle } from "../voices";
import { cx, Empty, Failure, More, Segmented } from "./ui";

type State = "doubt" | "kept" | "rejected";
interface Page { items: Passage[]; next: string | null; total: number }
const audio = (voice: string, p: Passage) => `/api/voices/${voice}/passages/${p.id}/audio`;
const read = (voice: string, state: State, limit: number, after?: string) => call<Page>("GET", `voices/${voice}/passages?state=${state}&limit=${limit}${after ? `&after=${encodeURIComponent(after)}` : ""}`);
const place = (voice: VoiceDetail, p: Passage) => `${clock(p.start_s)} · ${voice.clips.find((c) => c.id === p.clip)?.name ?? "Extrait ajouté au terminal"}`;
const NoEmotion = () => <p className="muted small-text">Le moteur n'entend pas les émotions : c'est à toi de les indiquer. Sans indication, le passage reste « non précisée ».</p>;

/** `keep` : ce passage reste dans la liste, même si le serveur ne l'y met plus. */
function usePassages(voice: string, state: State, keep: (p: Passage) => boolean) {
  const [page, setPage] = useState<Page>();
  const [error, setError] = useState("");
  const serial = useRef(0), size = useRef(0), keeper = useRef(keep);
  keeper.current = keep;
  size.current = page?.items.length ?? 0;
  const reload = useCallback(async () => {
    const mine = ++serial.current;
    try {
      const now = await read(voice, state, 50);
      while (now.next && now.items.length < size.current) { const more = await read(voice, state, 200, now.next); now.items.push(...more.items); now.next = more.next; } // aussi loin que ce qui était affiché
      if (mine !== serial.current) return;
      const fresh = new Map(now.items.map((p) => [p.id, p]));
      setPage((old) => {
        const stay = (old?.items ?? []).filter((p) => fresh.has(p.id) || keeper.current(p)), known = new Set(stay.map((p) => p.id));
        return { ...now, items: [...stay.map((p) => keeper.current(p) ? p : fresh.get(p.id)!), ...now.items.filter((p) => !known.has(p.id))] };
      });
      setError("");
    } catch (e) { if (mine === serial.current) setError((e as Error).message); }
  }, [voice, state]);
  const more = useCallback(async (after: string) => {
    const mine = serial.current, next = await read(voice, state, 50, after).catch(() => null);
    if (next && mine === serial.current) setPage((old) => { const known = new Set(old!.items.map((p) => p.id)); return { ...next, items: [...old!.items, ...next.items.filter((p) => !known.has(p.id))] }; });
  }, [voice, state]);
  const put = useCallback((p: Passage) => setPage((old) => old && { ...old, items: old.items.map((o) => o.id === p.id ? p : o) }), []);
  const drop = useCallback((id: string) => setPage((old) => old && { ...old, total: old.total - 1, items: old.items.filter((o) => o.id !== id) }), []);
  return { page, error, reload, more, put, drop };
}

/** Un passage à la fois. Une réponse passe au suivant sans attendre le serveur. */
export function DoubtsView({ voice, emotions }: { voice: VoiceDetail; emotions: string[] }) {
  const { attempt } = useStore();
  const { page, error, reload, more, put } = usePassages(voice.id, "doubt", (p) => p.validated !== null);
  const [at, setAt] = useState<string | null>(null); // null : le premier sans réponse
  const [draft, setDraft] = useState<{ id: string; emotion: string | null }>();
  const [chain, setChain] = useSaved("voice-chain", true);
  const root = useRef<HTMLDivElement>(null);
  const tail = useRef<Promise<unknown>>(Promise.resolve()); // une réponse à la fois, dans l'ordre
  useEffect(() => { reload(); }, [reload, voice.doubts]); // redécoupage, réponse d'un autre onglet
  useEffect(() => listen({ reconnected: reload }), [reload]);

  const items = page?.items ?? [], open = items.filter((p) => p.validated === null);
  const current = items.find((p) => p.id === at) ?? open[0], index = current ? items.indexOf(current) : -1;
  const emotion = current && draft?.id === current.id ? draft.emotion : current?.emotion ?? null;
  useEffect(() => { if (page?.next && open.length < 5) more(page.next); }, [page?.next, open.length, more]);

  const focus = () => root.current?.querySelector<HTMLElement>("[data-listen], .state .button")?.focus({ preventScroll: true });
  const show = (p: Passage | undefined, sound: boolean) => { stopSound(); flushSync(() => setAt(p?.id ?? null)); focus(); if (p && sound) play(audio(voice.id, p)); };
  const save = (p: Passage, change: { validated?: boolean; emotion?: string | null }) => {
    put({ ...p, ...change, by: "manual", applied: false });
    tail.current = tail.current.then(async () => {
      const now = await attempt(() => call<Passage>("PATCH", `voices/${voice.id}/passages/${p.id}`, change));
      if (now) return; // l'affichage est déjà à jour
      put(p); setAt(p.id); // refusé : le message dit pourquoi, le passage revient
    });
  };
  const answer = (validated: boolean) => {
    if (!current) return;
    const after = items.slice(index + 1).find((p) => p.validated === null) ?? open.find((p) => p.id !== current.id);
    save(current, validated && emotion !== current.emotion ? { validated, emotion } : { validated });
    show(after, chain);
  };
  const feel = (name: string | null) => {
    if (!current) return;
    if (current.validated === null) setDraft({ id: current.id, emotion: name }); else if (name !== current.emotion) save(current, { emotion: name });
  };
  const step = (by: number) => { const p = items[index + by]; if (p) show(p, false); };

  const keys = useRef<(e: globalThis.KeyboardEvent) => void>(() => {});
  keys.current = (e) => {
    const t = e.target as HTMLElement;
    if (!current || e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open], .popover") || t.matches("input:not([type=checkbox]), select, textarea")) return;
    const key = e.key.toLowerCase();
    if (key === " " ? !t.matches("button, a, input") : ["o", "n", "arrowleft", "arrowright"].includes(key) || /^\d$/.test(key) && +key <= emotions.length) e.preventDefault(); else return;
    if (e.repeat && !key.startsWith("arrow")) return;
    if (key === " ") toggle(audio(voice.id, current));
    else if (key === "o") answer(true); else if (key === "n") answer(false);
    else if (key === "arrowleft") step(-1); else if (key === "arrowright") step(1);
    else feel(key === "0" ? null : emotions[+key - 1]);
  };
  useEffect(() => { const on = (e: globalThis.KeyboardEvent) => keys.current(e); addEventListener("keydown", on); return () => removeEventListener("keydown", on); }, []);

  if (!page) return error ? <Failure text={error} retry={reload} /> : <Waiting />;
  const left = page.next ? voice.doubts : open.length;
  return <div ref={root}>{error && <p className="form-error" role="alert">La liste n'est peut-être plus à jour. {error}</p>}
    {!current ? items.length ? <Empty icon={CircleCheck} title="Tout est écouté" text="Tes réponses s'écrivent dans le jeu de données dès que la file le permet."><button type="button" className="button" onClick={() => show(items.at(-1), false)}><ArrowLeft size={16} aria-hidden />Revoir le dernier</button></Empty>
      : <Empty icon={Headphones} title="Aucun doute à lever" text="Les passages que le moteur n'arrive pas à attribuer s'afficheront ici, à écouter un par un." />
      : <div className="doubts"><section className="card doubt" aria-label="Passage à écouter">
        <header><h2 aria-live="polite">{left ? `Encore ${many(left, "passage")} à écouter` : "Tout est écouté"}</h2>
          <span><button type="button" className="icon-button" aria-label="Passage précédent" title="Précédent (flèche gauche)" disabled={index <= 0} onClick={() => step(-1)}><ArrowLeft size={16} /></button>
            <button type="button" className="icon-button" aria-label="Passage suivant" title="Suivant (flèche droite)" disabled={index >= items.length - 1} onClick={() => step(1)}><ArrowRight size={16} /></button></span></header>
        <Listen key={current.id} big src={audio(voice.id, current)} label="ce passage" duration={current.duration_s} />
        <div className="doubt-about"><b>{place(voice, current)}</b><small>{[current.reason, current.pitch_hz !== null && `hauteur ${Math.round(current.pitch_hz)} Hz`].filter(Boolean).join(" · ")}</small></div>
        <fieldset className="field"><legend>Émotion, facultatif</legend><div className="chips">{emotions.map((name, i) => <button key={name} type="button" aria-pressed={emotion === name} onClick={() => feel(emotion === name ? null : name)}>{name}{i < 9 && <kbd aria-hidden>{i + 1}</kbd>}</button>)}</div></fieldset>
        <NoEmotion />
        <div className="verdict"><button type="button" className={cx("button", current.validated === false && "on")} aria-pressed={current.validated === null ? undefined : !current.validated} onClick={() => answer(false)}><X size={16} aria-hidden />Ce n'est pas lui<kbd aria-hidden>N</kbd></button>
          <button type="button" className={cx("button", current.validated ? "on" : current.validated === null && "primary")} aria-pressed={current.validated === null ? undefined : current.validated} onClick={() => answer(true)}><Check size={16} aria-hidden />C'est lui<kbd aria-hidden>O</kbd></button></div>
        <label className="toggle"><input type="checkbox" checked={chain} onChange={(e) => setChain(e.target.checked)} />Jouer le passage suivant après une réponse</label>
        <p className="compare-keys"><kbd>Espace</kbd> écouter <kbd>←</kbd><kbd>→</kbd> changer de passage <kbd>0</kbd> sans émotion</p>
      </section>
      <nav className="card doubt-list" aria-label="Passages"><ol>{items.map((p) => <li key={p.id}><button type="button" aria-current={p === current || undefined} onClick={() => show(p, false)}>
        {p.validated === null ? <Headphones size={14} aria-label="À écouter" /> : p.validated ? <Check size={14} className="good" aria-label="C'est lui" /> : <X size={14} className="bad" aria-label="Ce n'est pas lui" />}
        <span><b>{place(voice, p)}</b><small>{p.reason}</small></span></button></li>)}</ol><More next={page.next} more={more} /></nav></div>}
  </div>;
}

const Waiting = () => <div className="passages skeleton" role="status" aria-label="Chargement">{[0, 1, 2, 3].map((n) => <i key={n} aria-hidden />)}</div>;

export function PassagesView({ voice, emotions }: { voice: VoiceDetail; emotions: string[] }) {
  const [state, setState] = useState<"kept" | "rejected">("kept");
  return <><Segmented label="Passages" value={state} onChange={(s) => { stopSound(); setState(s); }} options={[{ id: "kept", label: "Retenus" }, { id: "rejected", label: "Rejetés" }]} />
    {state === "kept" && <><NoEmotion /><p className="small-text">Indiquer une émotion confirme aussi que c'est {voice.name} : écoute d'abord. Le passage peut alors servir de référence pour reconnaître cette personne.</p></>}<List key={state} state={state} voice={voice} emotions={emotions} /></>;
}

function List({ voice, state, emotions }: { voice: VoiceDetail; state: "kept" | "rejected"; emotions: string[] }) {
  const { attempt, notify } = useStore();
  const { page, error, reload, more, put, drop } = usePassages(voice.id, state, () => false);
  const [busy, setBusy] = useState<string>();
  const list = useRef<HTMLUListElement>(null);
  useEffect(() => { reload(); }, [reload, voice]); // la voix vient d'être relue : quelque chose a changé
  if (!page) return error ? <Failure text={error} retry={reload} /> : <Waiting />;
  if (!page.items.length) return <Empty icon={Headphones} title={state === "kept" ? "Aucun passage retenu" : "Aucun passage rejeté"} text={state === "kept" ? "Dépose un clip, puis dis qui parle : les passages sûrs arrivent ici." : "Les passages d'une autre personne arrivent ici. Tu peux en repêcher un."} />;
  const save = async (p: Passage, change: { validated?: boolean; emotion?: string | null }) => {
    setBusy(p.id);
    const now = await attempt(() => call<Passage>("PATCH", `voices/${voice.id}/passages/${p.id}`, change));
    setBusy(undefined);
    if (!now) return;
    if (change.validated === undefined) return put(now);
    const at = page.items.indexOf(p);
    flushSync(() => drop(p.id));
    (list.current?.children[Math.min(at, page.items.length - 2)]?.querySelector<HTMLElement>("button"))?.focus();
    notify(change.validated ? "Passage retenu." : "Passage rejeté.");
  };
  return <>{error && <p className="form-error" role="alert">La liste n'est peut-être plus à jour. {error}</p>}
    <p className="muted" role="status">{many(page.total, "passage")}</p>
    <ul ref={list} className="passages">{page.items.map((p) => { const where = place(voice, p); return <li key={p.id}>
      <Listen src={audio(voice.id, p)} label={where} duration={p.duration_s} />
      <div><b title={where}>{where}</b><small>{[p.by === "manual" ? "Ta réponse" : "Trié par le moteur", p.by === "auto" && p.reason, p.pitch_hz !== null && `${Math.round(p.pitch_hz)} Hz`, !p.applied && "pas encore écrit"].filter(Boolean).join(" · ")}</small></div>
      {state === "kept" && <label className="emotion"><Pencil size={13} aria-hidden /><select aria-label={`Émotion : ${where}`} value={p.emotion ?? ""} disabled={busy === p.id} onChange={(e) => save(p, { emotion: e.target.value || null })}>
        <option value="">non précisée</option>{[...emotions, ...p.emotion && !emotions.includes(p.emotion) ? [p.emotion] : []].map((name) => <option key={name}>{name}</option>)}</select></label>}
      <button type="button" className="button small" disabled={busy === p.id} aria-label={`${state === "kept" ? "Ce n'est pas lui" : "C'est lui"} : ${where}`} onClick={() => save(p, { validated: state === "rejected" })}>{state === "kept" ? "Ce n'est pas lui" : "C'est lui"}</button></li>; })}</ul>
    <More next={page.next} more={more} /></>;
}
