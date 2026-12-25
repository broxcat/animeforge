/** Barre de création, la même partout. `compact` : une ligne, agrandie au clic. */
import {
  ArrowUp, Bot, Box, ChevronDown, ChevronRight, Clapperboard, Eraser, Images, ImageIcon, Info, MessagesSquare, PersonStanding, Plus,
  SlidersHorizontal,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { call, emit, events, received, seconds, type Media } from "../api";
import { useStore } from "../store";
import { PromptInput, PromptText, type PromptHandle } from "./PromptInput";
import { cx, Menu, Popover, Segmented, Soon } from "./ui";

const TYPES = [
  { id: "image", label: "Image", icon: ImageIcon }, { id: "video", label: "Vidéo", icon: Clapperboard, soon: true },
  { id: "motion", label: "Transfert de mouvement", icon: PersonStanding, soon: true },
  { id: "dialogue", label: "Dialogue", icon: MessagesSquare, soon: true }, { id: "agent", label: "Agent", icon: Bot, soon: true },
];
const FRENCH = /[àâçéèêëîïôûùœ]|\b(une?|le|la|les|des|du|dans|sur|avec|sous|et|aux?|qui|fille|garçon|homme|femme|chat|nuit|ciel|jour)\b/i;

/** Amène le curseur dans la barre de création de la page. */
export const focusBar = () => setTimeout(() => emit("focus-bar"));

export function CreationBar({ compact = false, onCreated }: { compact?: boolean; onCreated?: () => void }) {
  const { studio, gpu, draft, setDraft, project, attempt, online } = useStore();
  const [open, setOpen] = useState(!compact);
  const [busy, setBusy] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const input = useRef<PromptHandle>(null);
  const wantsFocus = useRef(false);

  const model = studio.models.find((m) => m.id === draft.model && m.available) ?? studio.models.find((m) => m.available)!;
  const resolution = draft.resolution in studio.sizes ? draft.resolution : "720p";
  const ratios = studio.sizes[resolution];
  const ratio = draft.ratio in ratios ? draft.ratio : "16:9";
  const [width, height] = ratios[ratio];
  const estimate = draft.count * (model.seconds?.[resolution] ?? 0) + (gpu.loaded ? 0 : model.load_seconds ?? 0);
  const englishOnly = model.languages?.join() === "en";
  const french = englishOnly && FRENCH.test(draft.prompt);

  useEffect(() => setOpen(!compact), [compact]);
  useEffect(() => { if (open && wantsFocus.current) { wantsFocus.current = false; input.current?.focus(); } }, [open]);
  useEffect(() => {
    const onFocus = () => {
      if (open) { root.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }); input.current?.focus(); }
      else { wantsFocus.current = true; setOpen(true); }
    };
    const { signal, abort } = bind();
    events.addEventListener("focus-bar", onFocus, { signal });
    return abort;
  }, [open]);
  useEffect(() => {
    if (!compact || !open) return;
    const { signal, abort } = bind();
    document.addEventListener("pointerdown", (e) => {
      if (!(e.target as Element).closest(".creation-bar, .popover, dialog, .toast")) setOpen(false);
    }, { signal });
    return abort;
  }, [compact, open]);

  const submit = async () => {
    if (busy || !online) return;
    if (!draft.prompt.trim()) { focusBar(); return; }
    setBusy(true);
    const made = await attempt(() => call<{ items: Media[] }>("POST", "creations", {
      project: project.id, prompt: draft.prompt, model: model.id, resolution, ratio, count: draft.count, seed: draft.seed,
    }));
    setBusy(false);
    if (made) { emit("added", received(made.items)); if (compact) setOpen(false); onCreated?.(); }
  };
  const plus = <button type="button" className="reference" aria-disabled={!model.references || undefined}
    aria-label="Ajouter une référence (à venir)" title="Anima ne sait pas partir d'une image. À venir avec la vidéo et la retouche.">
    <Plus size={20} aria-hidden /><small>À venir</small></button>;

  if (!open) return <div ref={root} className="creation-bar compact">
    {plus}
    <button type="button" className="compact-text" onClick={() => { wantsFocus.current = true; setOpen(true); }}>
      {draft.prompt.trim() ? <PromptText text={draft.prompt} /> : <span className="muted">Décris l'image à créer, en anglais</span>}
    </button>
    <button type="button" className="round-send" disabled={busy || !online} aria-label="Générer" title={`Générer, environ ${seconds(estimate)}`} onClick={submit}><ArrowUp size={19} /></button>
  </div>;

  return <div ref={root} className="creation-bar" onKeyDown={(e) => { if (compact && e.key === "Escape") setOpen(false); }}>
    <div className="bar-top">
      {plus}
      <PromptInput handle={input} value={draft.prompt} onChange={(prompt) => setDraft({ prompt })} onSubmit={submit} references={!!model.references}
        placeholder="Décris l'image en anglais : le cadrage, le personnage, l'action, le décor, la lumière. Tape @ pour citer un personnage." />
    </div>
    {englishOnly && <p className={cx("language", french && "warn")} role={french ? "status" : undefined}><Info size={13} aria-hidden />
      {french ? "Ce texte semble être en français. Anima le suit mal : écris-le en anglais." : "Anima comprend l'anglais, mais suit mal le français."}</p>}
    <div className="bar-bottom">
      <div className="pills">
        <Popover className="pill" label="Type de création : Image" width={260} button={<><ImageIcon size={15} aria-hidden /><span>Image</span><ChevronDown size={14} aria-hidden /></>}>
          {(close) => <Menu label="Type de création" close={close} items={TYPES.map((t) => ({ ...t, checked: t.id === "image" }))} />}
        </Popover>
        <Popover className="pill" label={`Modèle : ${model.name}`} width={260} button={<><Box size={15} aria-hidden /><span>{model.name}</span><ChevronDown size={14} aria-hidden /></>}>
          {(close) => <Menu label="Modèle" close={close} items={studio.models.map((m) => ({
            id: m.id, label: m.name, note: m.kind === "video" ? "Vidéo" : "Images d'anime, rapide", soon: !m.available,
            checked: m.id === model.id, run: () => setDraft({ model: m.id }) }))} />}
        </Popover>
        <Popover className="pill dim" label="Mode de référence, à venir" width={250} button={<><Images size={15} aria-hidden /><span>Références multiples</span><ChevronDown size={14} aria-hidden /></>}>
          {(close) => <Menu label="Mode de référence" close={close} items={[
            { id: "multi", label: "Références multiples", icon: Images, soon: true }, { id: "keys", label: "Images clés", icon: Clapperboard, soon: true }]} />}
        </Popover>
        <Popover className="pill" label="Réglages" width={344} button={<><SlidersHorizontal size={15} aria-hidden /><span>{width}×{height} · {ratio} · {draft.count}</span><ChevronDown size={14} aria-hidden /></>}>
          {() => <Settings resolution={resolution} ratio={ratio} />}
        </Popover>
      </div>
      <div className="bar-actions">
        <button type="button" className="icon-button" aria-label="Vider la barre" title="Vider la barre" disabled={!draft.prompt && draft.seed === null}
          onClick={() => { setDraft({ prompt: "", seed: null }); input.current?.focus(); }}><Eraser size={17} /></button>
        <button type="button" className="button primary generate" disabled={busy || !online} title="Ctrl+Entrée" onClick={submit}>
          <span className="estimate">≈ {seconds(estimate)}</span>Générer</button>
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
      {Object.entries(studio.sizes[resolution]).map(([id, [w, h]]) => <button key={id} type="button" aria-pressed={id === ratio} title={`${w}×${h}`} onClick={() => setDraft({ ratio: id })}>
        <i style={{ width: 20 * Math.min(1, w / h), height: 20 * Math.min(1, h / w) }} aria-hidden />{id}</button>)}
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
