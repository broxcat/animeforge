/** Barre de création, la même partout. `compact` : une ligne, agrandie au clic. */
import {
  ArrowUp, Bot, Box, ChevronDown, ChevronRight, Clapperboard, Eraser, Images, ImageIcon, Info, Lightbulb, MessagesSquare, PersonStanding,
  Plus, SlidersHorizontal,
} from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type AnimationEvent } from "react";
import { call, emit, events, many, received, seconds, type Media } from "../api";
import { useFilms } from "../films";
import { DiskFull, useDisk } from "../disk";
import { useStore } from "../store";
import { Cost, Lacking, useCredits } from "./Credits";
import { PromptInput, PromptText, type PromptHandle } from "./PromptInput";
import { Menu, Popover, reveal, Segmented, smooth, Soon } from "./ui";

const TYPES = [
  { id: "image", label: "Image", icon: ImageIcon }, { id: "video", label: "Vidéo", icon: Clapperboard, soon: true },
  { id: "motion", label: "Transfert de mouvement", icon: PersonStanding, soon: true },
  { id: "dialogue", label: "Dialogue", icon: MessagesSquare, soon: true }, { id: "agent", label: "Agent", icon: Bot, soon: true },
];
const FRENCH = /[àâçéèêëîïôûùœ]|\b(une?|le|la|les|des|du|dans|sur|avec|sous|et|aux?|qui|fille|garçon|homme|femme|chat|nuit|ciel|jour)\b/i;

/** Amène le curseur dans la barre de création de la page. */
export const focusBar = () => setTimeout(() => emit("focus-bar"));

export function CreationBar({ compact = false, onCreated }: { compact?: boolean; onCreated?: () => void }) {
  const { studio, gpu, draft, setDraft, project, attempt, online, admin } = useStore();
  const { pays, price, lacks, afford, agree } = useCredits();
  const { queue } = useFilms();
  const { disk, clear } = useDisk(), full = disk?.level === "full";
  const [open, setOpen] = useState(!compact);
  const [busy, setBusy] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const input = useRef<PromptHandle>(null);
  const wantsFocus = useRef(false);
  const before = useRef<DOMRect>(null); // taille d'avant, pour passer de l'une à l'autre en mouvement
  const caret = useRef<{ text: string; at: number }>(null); // place du curseur, rendue à la réouverture
  const line = useRef<HTMLButtonElement>(null);
  const goesBack = useRef(false); // refermée au clavier ou par un envoi : le focus revient sur la ligne

  const model = studio.models.find((m) => m.id === draft.model && m.available) ?? studio.models.find((m) => m.available)!;
  const resolution = draft.resolution in studio.sizes ? draft.resolution : "720p";
  const ratios = studio.sizes[resolution];
  const ratio = draft.ratio in ratios ? draft.ratio : "16:9";
  const [width, height] = ratios[ratio];
  const estimate = draft.count * (model.seconds?.[resolution]?.[ratio] ?? 0) + (gpu.loaded ? 0 : model.load_seconds ?? 0);
  const englishOnly = model.languages?.join() === "en";
  const french = englishOnly && FRENCH.test(draft.prompt);

  const cost = price("image", draft.count), short = !!lacks(cost);
  // Le temps annoncé ne compte pas les demandes déjà en file. Un utilisateur ne sait pas combien les autres en ont : il lit sa place une fois sa demande partie.
  const ahead = admin ? queue.entries.length : 0;
  const waits = queue.error ? ", file arrêtée" : queue.paused ? ", file en pause" : ahead ? `, après ${many(ahead, "demande")} en file` : "";

  const change = (next: boolean) => {
    before.current = root.current!.getBoundingClientRect();
    const at = open ? input.current?.caret() : null;
    if (at != null) caret.current = { text: draft.prompt, at };
    setOpen(next);
  };
  useEffect(() => { if (open === compact) change(!compact); }, [compact]); // eslint-disable-line
  useLayoutEffect(() => {
    const node = root.current!, from = before.current;
    before.current = null;
    if (!from) return;
    delete node.dataset.resizing;
    const to = node.getBoundingClientRect();
    const sizes = { "from-width": from.width, "from-height": from.height, "to-width": to.width, "to-height": to.height, inside: (node.firstElementChild as HTMLElement).offsetWidth };
    for (const [name, size] of Object.entries(sizes)) node.style.setProperty(`--${name}`, `${size}px`);
    node.dataset.resizing = "";
  }, [open]);
  const resized = (e: AnimationEvent) => { if (e.target === e.currentTarget) delete root.current!.dataset.resizing; };
  useEffect(() => {
    if (open && wantsFocus.current) { wantsFocus.current = false; input.current?.focus(caret.current?.text === draft.prompt ? caret.current.at : undefined); }
    if (!open && goesBack.current) { goesBack.current = false; line.current?.focus({ preventScroll: true }); }
  }, [open]); // eslint-disable-line
  const unfold = () => { wantsFocus.current = true; change(true); };
  const fold = () => { goesBack.current = true; change(false); };
  useEffect(() => {
    const onFocus = () => {
      if (open) { root.current?.scrollIntoView({ block: "nearest", behavior: smooth() }); input.current?.focus(); }
      else unfold();
    };
    const { signal, abort } = bind();
    events.addEventListener("focus-bar", onFocus, { signal });
    return abort;
  }, [open]);
  useEffect(() => {
    if (!compact || !open) return;
    const { signal, abort } = bind();
    document.addEventListener("pointerdown", (e) => {
      if (!(e.target as Element).closest(".creation-bar, .popover, dialog, .toast")) change(false);
    }, { signal });
    return abort;
  }); // à chaque affichage : change() retient le texte du moment

  const submit = async () => {
    if (busy || !online) return;
    if (!draft.prompt.trim()) { focusBar(); return; }
    if (!afford(cost)) return;
    setBusy(true);
    if (!await clear()) { setBusy(false); return; }
    const made = await attempt(() => call<{ items: Media[] }>("POST", "creations", {
      project: project.id, prompt: draft.prompt, model: model.id, resolution, ratio, count: draft.count, seed: draft.seed, cost: agree(cost),
    }));
    setBusy(false);
    if (made) { emit("added", received(made.items)); if (compact && open) fold(); onCreated?.(); }
  };
  const plus = <button type="button" className="reference" aria-disabled={!model.references || undefined}
    aria-label="Ajouter une référence (à venir)" title="Anima ne sait pas partir d'une image. À venir avec la vidéo et la retouche.">
    <Plus size={20} aria-hidden /><small>À venir</small></button>;

  if (!open) return <div ref={root} className="creation-bar compact" onAnimationEnd={resized}>
    {plus}
    <button ref={line} type="button" className="compact-text" onClick={unfold}>
      {draft.prompt.trim() ? <PromptText text={draft.prompt} /> : <span className="muted">Décris l'image à créer, en anglais</span>}
    </button>
    <Cost value={cost} short />
    <button type="button" className="round-send" disabled={busy || !online} aria-disabled={short || full || undefined} aria-label="Générer" title={`Générer, environ ${seconds(estimate)}${waits}`} onClick={submit}><ArrowUp size={19} /></button>
  </div>;

  return <div ref={root} className="creation-bar" onAnimationEnd={resized} onKeyDown={(e) => { if (compact && e.key === "Escape") fold(); }}>
    <div className="bar-top">
      {plus}
      <PromptInput handle={input} value={draft.prompt} onChange={(prompt) => setDraft({ prompt })} onSubmit={submit} references={!!model.references}
        placeholder="Décris l'image en anglais : cadrage, action, décor, lumière. @ pour un personnage." />
      <Popover className="icon-button" label="Conseil pour la description" button={<Lightbulb size={17} aria-hidden />}>
        {() => <div className="settings"><h3>Des passants non demandés ?</h3>
          <p className="muted">Pour une image avec un seul personnage, ajoute « solo » au début de la description. Cela retire souvent les passants, sans garantie : 2 images sur 3 lors de nos essais.</p></div>}
      </Popover>
    </div>
    {waits && <p className="language quiet"><Info size={13} aria-hidden />{queue.error || queue.paused ? `La ${waits.slice(2)} : tes images attendront.` : `Tes images passeront${waits.slice(1)}.`}</p>}
    {french && <p className="language" role="status"><Info size={13} aria-hidden />Ce texte semble être en français. Anima le suit mal : écris-le en anglais.</p>}
    <DiskFull /><Lacking cost={cost} />
    <div className="bar-bottom">
      <div className="pills" onFocus={reveal}>
        <Popover className="pill" label="Type de création : Image" button={<><ImageIcon size={15} aria-hidden /><span>Image</span><ChevronDown size={14} aria-hidden /></>}>
          {(close) => <Menu label="Type de création" close={close} items={TYPES.map((t) => ({ ...t, checked: t.id === "image" }))} />}
        </Popover>
        <Popover className="pill" label={`Modèle : ${model.name}`} button={<><Box size={15} aria-hidden /><span>{model.name}</span><ChevronDown size={14} aria-hidden /></>}>
          {(close) => <Menu label="Modèle" close={close} items={studio.models.map((m) => ({
            id: m.id, label: m.name, note: m.kind === "video" ? "Vidéo" : "Images d'anime, rapide", soon: !m.available,
            checked: m.id === model.id, run: () => setDraft({ model: m.id }) }))} />}
        </Popover>
        <Popover className="pill" label="Réglages" width="lg" button={<><SlidersHorizontal size={15} aria-hidden /><span><span className="pill-size">{width}×{height}</span><span className="pill-short">{resolution}</span> · {ratio} · {draft.count}</span><ChevronDown size={14} aria-hidden /></>}>
          {() => <Settings resolution={resolution} ratio={ratio} />}
        </Popover>
        <Popover className="pill dim" label="Mode de référence, à venir" button={<><Images size={15} aria-hidden /><span>Références{!pays && " multiples"}</span><ChevronDown size={14} aria-hidden /></>}>
          {(close) => <Menu label="Mode de référence" close={close} items={[
            { id: "multi", label: "Références multiples", icon: Images, soon: true }, { id: "keys", label: "Images clés", icon: Clapperboard, soon: true }]} />}
        </Popover>
      </div>
      <div className="bar-actions">
        <button type="button" className="icon-button" aria-label="Vider la barre" title="Vider la barre" disabled={!draft.prompt && draft.seed === null}
          onClick={() => { setDraft({ prompt: "", seed: null }); input.current?.focus(); }}><Eraser size={17} /></button>
        <button type="button" className="button primary generate" disabled={busy || !online} aria-disabled={short || full || undefined} title={`Ctrl+Entrée${waits}`} onClick={submit}>
          <span className="estimate">≈ {seconds(estimate)}</span><Cost value={cost} short />Générer</button>
      </div>
    </div>
  </div>;
}

/** Écouteurs retirés d'un seul geste. */
const bind = () => { const c = new AbortController(); return { signal: c.signal, abort: () => c.abort() }; };

function Settings({ resolution, ratio }: { resolution: string; ratio: string }) {
  const { studio, draft, setDraft } = useStore();
  const [advanced, setAdvanced] = useState(draft.seed !== null);
  return <div className="settings">
    <h3>Résolution</h3>
    <Segmented label="Résolution" value={resolution} onChange={(v) => setDraft({ resolution: v })}
      options={Object.keys(studio.sizes).map((id) => ({ id, label: id }))} />
    <h3>Format</h3>
    <div className="ratios" role="group" aria-label="Format">
      {Object.entries(studio.sizes[resolution]).map(([id, [w, h]]) => <button key={id} type="button" aria-pressed={id === ratio} onClick={() => setDraft({ ratio: id })}>
        <i style={{ width: 20 * Math.min(1, w / h), height: 20 * Math.min(1, h / w) }} aria-hidden /><span>{id}</span><small>{w}×{h}</small></button>)}
    </div>
    <h3>Nombre de résultats</h3>
    <Segmented label="Nombre de résultats" value={String(draft.count)} onChange={(v) => setDraft({ count: Number(v) })}
      options={Array.from({ length: studio.max_count }, (_, i) => ({ id: String(i + 1), label: String(i + 1) }))} />
    <button type="button" className="fold" aria-expanded={advanced} onClick={() => setAdvanced(!advanced)}><ChevronRight size={15} aria-hidden />Graine et réglages avancés</button>
    {advanced && <>
      <label className="field">Graine
        <input inputMode="numeric" placeholder="Au hasard" value={draft.seed ?? ""} onChange={(e) => {
          const digits = e.target.value.replace(/\D/g, "").slice(0, 10);
          setDraft({ seed: digits ? Math.min(Number(digits), 2 ** 32 - 1) : null });
        }} />
        <small>La même graine et le même texte redonnent la même image. Les suivantes prennent les graines d'après.</small>
      </label>
      <p className="advanced-soon">Prompt négatif <Soon /></p>
    </>}
  </div>;
}
