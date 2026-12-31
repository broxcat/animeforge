/** Créations et imports : actions, tuile, état en cours, vue agrandie. */
import {
  ChevronDown, ChevronLeft, ChevronRight, Clock, Dices, Download, Ellipsis, FolderInput, LoaderCircle, Pencil, Pin, PinOff, Play, Quote, RefreshCw, RotateCcw, Star, Trash2,
  TriangleAlert, UserPlus, X,
} from "lucide-react";
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { asked, call, download, emit, fileUrl, many, received, seconds, tell, thumbUrl, titleOf, type Media } from "../api";
import { ahead, useFilms } from "../films";
import { useStore, type MediaList } from "../store";
import { KeepBadge, KeepLine, useKeep } from "./Cleanup";
import { CharacterDialog } from "./CharacterDialog";
import { Cost, credits, useCredits } from "./Credits";
import { focusBar } from "./CreationBar";
import { PromptText } from "./PromptInput";
import { Confirm, cx, Dialog, Menu, Picture, Popover, useModal } from "./ui";

/** Actions sur un média, et boîtes de dialogue à afficher avec. */
export function useMediaActions(after?: { redone?: (m: Media) => void; reused?: () => void }) {
  const { attempt, notify, setDraft, projects, canRender, admin } = useStore();
  const [moving, setMoving] = useState<string[]>();
  const [deleting, setDeleting] = useState<{ ids: string[]; refund: boolean }>();
  const [portrait, setPortrait] = useState<Media>();

  const keep = useKeep();
  const { pays, price, afford, agree } = useCredits(), cost = price("image"); // d'une image de plus
  const [owed, setOwed] = useState<Record<string, number>>({}); // réessais que le serveur fait payer : une image jamais payée
  const redo = (m: Media, same_seed: boolean) => afford(cost) && attempt(async () => {
    const { items } = await call<{ items: Media[] }>("POST", `media/${m.id}/redo`, { same_seed, cost: agree(cost) });
    emit("added", received(items));
    notify(same_seed ? "Même image relancée, avec la même graine." : "Variante lancée, avec une nouvelle graine.");
    after?.redone?.(items[0]);
  });
  const load = (m: Media, seed: number | null) => {
    setDraft({ prompt: m.prompt, model: m.model, resolution: m.resolution, ratio: m.ratio, seed });
    after?.reused?.();
    focusBar();
  };
  const actions = {
    favorite: (m: Media) => attempt(async () => emit("media", received([await call<Media>("PATCH", `media/${m.id}`, { favorite: !m.favorite })]))),
    download: async (ids: string[]) => {
      const slow = setTimeout(() => notify("Le téléchargement se prépare."), 600);
      await attempt(() => download(ids));
      clearTimeout(slow);
    },
    vary: (m: Media) => redo(m, false),
    same: (m: Media) => redo(m, true),
    reuse: (m: Media) => load(m, null),
    edit: (m: Media) => load(m, m.seed),
    cancel: (m: Media) => attempt(() => call("POST", `media/${m.id}/cancel`)),
    owed: (m: Media) => owed[m.id] ?? 0,
    retry: (m: Media) => {
      const cost = owed[m.id] ?? 0; // gratuit, sauf si le serveur a dit le contraire
      return afford(cost) && attempt(() => call("POST", `media/${m.id}/retry${asked(agree(cost))}`).catch(tell((now) => setOwed((all) => ({ ...all, [m.id]: now })))));
    },
    keep: (value: boolean, ids: string[]) => keep(value, ids),
    move: setMoving, remove: (ids: string[], /** en échec : ses crédits reviennent */ refund = false) => setDeleting({ ids, refund: refund && pays }), portrait: setPortrait,
    cost, pays, canRender, canKeep: admin, // sinon, l'action n'est pas montrée
  };
  const dialogs = <>
    {moving && <Dialog title={moving.length > 1 ? `Déplacer ${moving.length} éléments` : "Déplacer vers"} onClose={() => setMoving(undefined)}>
      <div className="move-list">{projects.map((p) => <button key={p.id} type="button" className="project-row" onClick={() => attempt(async () => {
        const { items } = await call<{ items: Media[] }>("POST", "media/move", { ids: moving, project: p.id });
        emit("media", received(items));
        setMoving(undefined);
        notify(`Déplacé dans « ${p.name} ».`);
      })}><Cover project={p} /><span>{p.name}</span></button>)}</div>
    </Dialog>}
    {deleting && <Confirm title={deleting.ids.length > 1 ? `Supprimer ${deleting.ids.length} éléments ?` : deleting.refund ? "Supprimer cet échec ?" : "Supprimer cette image ?"}
      text={deleting.refund ? "Les crédits payés pour cette image te seront rendus. Pour la refaire sans payer, choisis plutôt Réessayer." : "Les fichiers sont effacés du disque. Cette action est définitive."} action="Supprimer" onClose={() => setDeleting(undefined)}
      onConfirm={() => attempt(async () => { await call("POST", "media/delete", { ids: deleting.ids }); emit("removed", deleting.ids); })} />}
    {portrait && <CharacterDialog initial={{ portrait: portrait.id }} onClose={() => setPortrait(undefined)} />}
  </>;
  return { ...actions, dialogs };
}
export type MediaActions = ReturnType<typeof useMediaActions>;

export const Cover = ({ project }: { project: { cover: string | null; name: string } }) => project.cover
  ? <img className="project-cover" src={thumbUrl(project.cover)} alt="" /> : <i className="project-cover" aria-hidden>{project.name.slice(0, 1).toUpperCase()}</i>;

export function MoreMenu({ m, actions, className = "icon-button" }: { m: Media; actions: MediaActions; className?: string }) {
  const made = m.origin === "creation", again = made && actions.canRender, paid = actions.cost > 0 && credits(actions.cost);
  return <Popover className={className} label="Autres actions" button={<Ellipsis size={17} aria-hidden />}>
    {(close) => <Menu label="Actions" close={close} items={[
      again && { id: "vary", label: "Varier", note: ["Nouvelle graine", paid].filter(Boolean).join(" · "), icon: Dices, run: () => actions.vary(m) },
      again && { id: "same", label: "Refaire avec la même graine", note: paid || undefined, icon: RefreshCw, run: () => actions.same(m) },
      made && actions.canKeep && (m.keep ? { id: "keep", label: "Ne plus garder", icon: PinOff, run: () => actions.keep(false, [m.id]) }
        : { id: "keep", label: "Garder", note: "Jamais supprimée automatiquement", icon: Pin, run: () => actions.keep(true, [m.id]) }),
      { id: "download", label: "Télécharger", icon: Download, run: () => actions.download([m.id]) },
      { id: "move", label: "Déplacer vers un projet", icon: FolderInput, run: () => actions.move([m.id]) },
      { id: "portrait", label: "Créer un personnage", note: "Avec cette image comme portrait", icon: UserPlus, run: () => actions.portrait(m) },
      { id: "remove", label: "Supprimer", icon: Trash2, danger: true, run: () => actions.remove([m.id]) },
    ]} />}
  </Popover>;
}

export const FavoriteButton = ({ m, actions, className = "icon-button" }: { m: Media; actions: MediaActions; className?: string }) =>
  <button type="button" className={cx(className, m.favorite && "on")} aria-pressed={m.favorite} aria-label="Favori" title="Favori"
    onClick={(e) => { e.stopPropagation(); actions.favorite(m); }}><Star size={17} fill={m.favorite ? "currentColor" : "none"} aria-hidden /></button>;

function Elapsed({ m }: { m: Media }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 500); return () => clearInterval(t); }, []);
  return <>{seconds((m.live?.elapsed ?? 0) + (performance.now() - (m.receivedAt ?? performance.now())) / 1000)}</>;
}

/** Échec : la cause, coupée si la tuile est petite. La toucher ouvre la tuile. */
function Failed({ m, actions }: { m: Media; actions: MediaActions }) {
  const text = useRef<HTMLParagraphElement>(null);
  const [whole, setWhole] = useState(false);
  const [cut, setCut] = useState(false);
  const owed = actions.owed(m);
  useEffect(() => {
    if (whole) return;
    const watcher = new ResizeObserver(([e]) => setCut(e.target.scrollHeight > e.target.clientHeight + 1));
    watcher.observe(text.current!);
    return () => watcher.disconnect();
  }, [whole, m.error]);
  const toggle = () => setWhole(!whole);
  return <div className={cx("pending failed", whole && "whole")}>
    <TriangleAlert size={20} aria-hidden /><p ref={text} onClick={cut ? toggle : undefined}>{m.error}</p>
    {actions.pays && !owed && <small className="refund-note">Réessayer : gratuit. Supprimer : crédits rendus.</small>}
    <div>{actions.canRender && <button type="button" className="button small" aria-label={owed ? `Réessayer, ${credits(owed)}` : "Réessayer"} title={actions.pays && !owed ? "Réessayer, gratuit" : "Réessayer"} onClick={() => actions.retry(m)}><RotateCcw size={14} aria-hidden /><span>Réessayer</span>{owed > 0 && <Cost value={owed} short />}</button>}
      <button type="button" className="icon-button" aria-label="Supprimer" title={actions.pays ? "Supprimer, crédits rendus" : "Supprimer"} onClick={() => actions.remove([m.id], true)}><Trash2 size={16} /></button>
      {cut && <button type="button" className="icon-button" aria-expanded={whole} aria-label="Lire toute la cause" title="Lire toute la cause" onClick={toggle}><ChevronDown size={16} /></button>}</div>
  </div>;
}

/** Ce que vit une création en attente : la file est commune avec les films. */
function useTurn(m: Media) {
  const { admin } = useStore();
  const { queue } = useFilms();
  if (queue.error) return "File arrêtée";
  if (queue.paused) return "File en pause";
  if (queue.waiting && !admin) return "La file attend";
  if (queue.waiting) return <>Carte occupée<i>, la file réessaie</i></>;
  const before = ahead(queue, (e) => e.batch === m.batch);
  return before > 0 ? `${many(before, "demande")} ${admin ? "avant" : "devant toi"}` : "Son tour arrive";
}

/** Ce qui occupe la place d'une création tant qu'elle n'est pas finie. */
export function Pending({ m, actions }: { m: Media; actions: MediaActions }) {
  const turn = useTurn(m);
  const { queue } = useFilms();
  const busy = !queue.error && !queue.paused && !!queue.waiting;
  if (m.status === "failed") return <Failed m={m} actions={actions} />;
  const live = m.status === "running" ? m.live : undefined;
  const percent = live?.max ? Math.round(100 * live.value / live.max) : 0;
  return <div className={cx("pending", live ? "running" : busy && "busy")}>
    <div className="pending-text">{live ? <LoaderCircle size={16} className="spin" aria-hidden /> : <Clock size={16} aria-hidden />}
      <b title={live?.step}>{live ? live.step : "En attente"}{live && live.max > 0 && live.value < live.max ? ` ${live.value}/${live.max}` : ""}</b>
      <span>{live ? <Elapsed m={m} /> : turn}</span></div>
    {live && <div className="progress" role="progressbar" aria-label="Progression" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${percent}%` }} /></div>}
    {actions.canRender && <button type="button" className="button small" disabled={live?.step === "Annulation"} onClick={() => actions.cancel(m)}>Annuler</button>}
  </div>;
}

/** Tuile d'une grille ou d'un mur. */
export function Tile({ m, actions, onOpen, style, selected, onSelect }: {
  m: Media; actions: MediaActions; onOpen: () => void; style?: React.CSSProperties; selected?: boolean; onSelect?: () => void;
}) {
  if (m.status !== "done") return <article className="tile" style={style}><Pending m={m} actions={actions} />{m.status === "failed" && <KeepBadge m={m} />}</article>;
  return <article className={cx("tile", m.height > m.width && "tall", selected && "selected")} style={style}>
    <button type="button" className="tile-open" aria-label={onSelect ? `Sélectionner : ${titleOf(m)}` : `Agrandir : ${titleOf(m)}`} aria-pressed={onSelect ? !!selected : undefined} onClick={onSelect ?? onOpen}>
      <Picture src={thumbUrl(m.id)} alt={titleOf(m)} loading="lazy" width={m.width} height={m.height} /></button>
    {m.kind === "video" && <Play className="tile-play" size={16} aria-hidden />}
    <KeepBadge m={m} />
    {onSelect ? <i className="check" aria-hidden /> : <div className="tile-over">
      <span className="tile-title">{titleOf(m)}</span>
      <FavoriteButton m={m} actions={actions} className="icon-button glass" />
      <MoreMenu m={m} actions={actions} className="icon-button glass" />
    </div>}
    {m.favorite && <Star className="tile-star" size={14} fill="currentColor" aria-label="Favori" />}
  </article>;
}

/** Texte, type, modèle et format : les mêmes informations dans la liste et la vue agrandie. */
export function Details({ m, children, full }: { m: Media; children?: ReactNode; full?: boolean }) {
  const { studio, projects } = useStore();
  return <Facts m={m} full={full} text={m.prompt ? <PromptText text={m.prompt} /> : m.title} model={studio.models.find((x) => x.id === m.model)?.name ?? m.model}
    project={projects.find((p) => p.id === m.project)?.name}><KeepLine m={m} />{children}</Facts>;
}
/** Les mêmes, sans rien lire du compte connecté : sert aussi à l'espace d'un autre. */
export function Facts({ m, text, model, project, children, full }: { m: Media; text: ReactNode; model: string; project?: string; children?: ReactNode; full?: boolean }) {
  return <div className="details">
    <div className="details-text">{text}</div>
    <p className="facts">{[m.origin === "import" ? "Image importée" : "Image", model, m.ratio, `${m.width}×${m.height}`].filter(Boolean).map((f) => <span key={f}>{f}</span>)}</p>
    {full && <dl>
      {m.seed !== null && <><dt>Graine</dt><dd>{m.seed}</dd></>}
      {m.seconds !== null && <><dt>Temps de calcul</dt><dd>{m.seconds.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} s</dd></>}
      <dt>Projet</dt><dd>{project}</dd>
      <dt>Date</dt><dd>{new Date(m.created * 1000).toLocaleString("fr-FR", { dateStyle: "medium", timeStyle: "short" })}</dd>
    </dl>}
    {children}
  </div>;
}

export function EditButtons({ m, actions }: { m: Media; actions: MediaActions }) {
  if (m.origin !== "creation") return null;
  return <div className="edit-buttons">
    <button type="button" className="button" title="Remet le texte, les réglages et la graine dans la barre" onClick={() => actions.edit(m)}><Pencil size={15} aria-hidden />Modifier</button>
    {m.status === "done" && <button type="button" className="button" title="Nouvelle image, avec une autre graine" onClick={() => actions.vary(m)}><Dices size={15} aria-hidden />Varier<Cost value={actions.cost} short /></button>}
  </div>;
}

export function Viewer({ actions, ...frame }: { list: MediaList; id: string; setId: (id: string | null) => void; actions: MediaActions }) {
  return <ViewerFrame {...frame} tools={(m) => <>
    <FavoriteButton m={m} actions={actions} />
    <button type="button" className="icon-button" aria-label="Télécharger" title="Télécharger" onClick={() => actions.download([m.id])}><Download size={17} /></button>
    <MoreMenu m={m} actions={actions} /></>}>{(m) => <>
    <Details m={m} full />
    {m.origin === "creation" && actions.canRender && <div className="viewer-actions">
      <button type="button" className="button primary" onClick={() => actions.vary(m)}><Dices size={16} aria-hidden />Varier<Cost value={actions.cost} /></button>
      <button type="button" className="button" onClick={() => actions.same(m)}><RefreshCw size={16} aria-hidden />Refaire avec la même graine<Cost value={actions.cost} short /></button>
      <div><button type="button" className="button" title="Texte, réglages et graine" onClick={() => actions.edit(m)}><Pencil size={15} aria-hidden />Modifier</button>
        <button type="button" className="button" title="Texte et réglages, graine au hasard" onClick={() => actions.reuse(m)}><Quote size={15} aria-hidden />Réutiliser</button></div>
    </div>}</>}</ViewerFrame>;
}

/** La vue agrandie sans ses actions : image, voisines, clavier, fermeture. `band` : bandeau gardé au-dessus, `space` : images d'un autre compte. */
export function ViewerFrame({ list: { items, next, more }, id, setId, space, band, tools, children }: {
  list: MediaList; id: string; setId: (id: string | null) => void; space?: string; band?: ReactNode; tools?: (m: Media) => ReactNode; children: (m: Media) => ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const done = items.filter((m) => m.status === "done");
  const at = done.findIndex((m) => m.id === id);
  const lastAt = useRef(at);
  if (at >= 0) lastAt.current = at;
  const m = done[at];
  const step = (n: number) => { const other = done[at + n]; if (other) setId(other.id); };

  useModal(ref);
  useEffect(() => { if (next && at >= done.length - 5) more(next); }, [at, done.length, next, more]);
  useEffect(() => { // image supprimée ou déplacée : passer à sa voisine
    if (at < 0) setId((done[lastAt.current] ?? done[lastAt.current - 1])?.id ?? null);
  }, [at]); // eslint-disable-line
  useEffect(() => { for (const n of [done[at + 1], done[at - 1]]) if (n) new Image().src = fileUrl(n, space); }, [at]); // eslint-disable-line

  return createPortal(<dialog ref={ref} className={cx("viewer", !!band && "banded")} aria-label="Vue agrandie"
    onCancel={(e) => { if (e.target === ref.current) { e.preventDefault(); setId(null); } }}
    onKeyDown={(e) => {
      if ((e.target as Element).closest(".popover, .dialog")) return;
      if (e.key === "ArrowLeft") step(-1);
      if (e.key === "ArrowRight") step(1);
    }}>
    {band}
    {m && <>
      <div className="viewer-stage">
        <img key={m.id} src={fileUrl(m, space)} alt={titleOf(m)} width={m.width} height={m.height} style={{ // la vignette, en attendant l'image
          "--ratio": m.width / m.height, "--natural": `${m.width}px`, backgroundImage: `url("${thumbUrl(m.id, space)}")` } as CSSProperties} />
        <button type="button" className="icon-button glass previous" aria-label="Image précédente" disabled={at === 0} onClick={() => step(-1)}><ChevronLeft size={20} /></button>
        <button type="button" className="icon-button glass next" aria-label="Image suivante" disabled={at === done.length - 1} onClick={() => step(1)}><ChevronRight size={20} /></button>
      </div>
      <aside>
        <header>
          {tools?.(m)}
          <button type="button" className="icon-button close" aria-label="Fermer" title="Fermer" data-autofocus onClick={() => setId(null)}><X size={18} /></button>
        </header>
        {children(m)}
      </aside>
    </>}
  </dialog>, document.body);
}
