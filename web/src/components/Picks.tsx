/** Images clés d'un film : une rangée par plan, et le comparateur pour choisir vite. */
import { Check, ChevronDown, ChevronUp, Clock, Columns3, ImageIcon, Images, Info, LoaderCircle, Pencil, Plus, RotateCcw, TriangleAlert, X } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { many, takeFile, takeThumb, type FilmDetail, type Plan, type Take } from "../api";
import { awaited, chosen, stepOf, toChoose, usable, type FilmActions } from "../films";
import { useBelow, useSaved, useStore } from "../store";
import { chosenBy, TakeDialog, TakeFacts } from "./Clips";
import { Cost, credits, useCredits } from "./Credits";
import { ShotDialog } from "./Storyboard";
import { cx, Empty, Picture, Popover, useModal } from "./ui";

const perImage = (studio: { film?: { takes_per_image: number } }) => studio.film?.takes_per_image ?? 3;
const altOf = (p: Plan, number: number, t: Take) => `Plan ${number}, image ${t.number}${t.chosen ? ", choisie" : ""} : ${p.summary}`;

/** Places des images demandées et pas encore faites. La première montre le calcul en cours. */
function Waiting({ film, plan, count }: { film: FilmDetail; plan: Plan; count: number }) {
  const live = film.live?.kind === "image" && film.live.shot === plan.id ? film.live : null;
  return <>{Array.from({ length: count }, (_, i) => i === 0 && live
    ? <div key={i} className="pick waiting running"><LoaderCircle size={16} className="spin" aria-hidden /><span>{stepOf(live)}</span></div>
    : <div key={i} className="pick waiting"><Clock size={16} aria-hidden /><span>{film.paused ? "En pause" : "En file"}</span></div>)}</>;
}

export function Picks({ film, actions, open }: { film: FilmDetail; actions: FilmActions; open: (plan: string, take?: number) => void }) {
  if (!film.plans.length || (film.stage === "storyboard" && !film.plans.some((p) => p.images.length)))
    return <Empty icon={Images} title="Pas encore d'image" text="Les images viendront quand tu auras validé le storyboard." />;
  return <>
    {film.auto && <p className="muted view-note">Sans arrêt : la première image réussie de chaque plan est prise, sans contrôle de qualité. Tu peux en choisir une autre.</p>}
    <ol className="pick-rows">{film.plans.map((p, i) => <Row key={p.id} film={film} plan={p} number={i + 1} actions={actions} open={open} />)}</ol></>;
}

function Row({ film, plan: p, number, actions, open }: { film: FilmDetail; plan: Plan; number: number; actions: FilmActions; open: (plan: string, take?: number) => void }) {
  const { studio } = useStore();
  const [editing, setEditing] = useState(false);
  const [old, setOld] = useState(false);
  const [info, setInfo] = useState<Take>();
  const good = usable(p, "images"), out = p.images.filter((t) => t.discarded), kept = chosen(p, "images");
  const { pays, takes, lacks, afford, agree } = useCredits();
  const waiting = awaited(film, p, "images", perImage(studio)), again = !!p.error && !waiting;
  // Réessayer ne redemande que les images en échec, déjà payées : c'est gratuit, même à 0 crédit.
  const wanted = pays && again && p.free?.images ? Math.min(p.free.images, 4) : perImage(studio), cost = takes(p, "image", wanted);
  return <li className="pick-row">
    <div className="pick-meta">
      <h2>Plan {number} {kept ? <span className="tag ok" title={chosenBy(kept)}><Check size={13} aria-hidden />{kept.chosen === "auto" ? "Prise d'office" : "Choisie"}</span> : good.length > 0 && <span className="tag you">À choisir</span>}</h2>
      <p title={p.summary}>{p.summary}</p>
      {p.error && <p className="plan-error" role="alert">{p.error}</p>}
      <div className="pick-actions">
        <button type="button" className="button small" disabled={waiting > 0} aria-disabled={!!lacks(cost) || undefined} title={`${many(wanted, "nouvelle image", "nouvelles images")}. Les autres sont gardées.`} onClick={() => afford(cost) && actions.more(film, p.id, "image", wanted, agree(cost))}>
          {again ? <><RotateCcw size={14} aria-hidden />Réessayer</> : <><Plus size={14} aria-hidden />{good.length ? `${wanted} de plus` : `Faire ${wanted} images`}</>}<Cost value={cost} short /></button>
        <button type="button" className="icon-button small" aria-label={`Corriger le plan ${number}`} title="Corriger le plan" onClick={() => setEditing(true)}><Pencil size={15} /></button>
        {out.length > 0 && <button type="button" className="take quiet" aria-expanded={old} onClick={() => setOld(!old)}>{old ? "Cacher les écartées" : many(out.length, "écartée")}</button>}
      </div>
    </div>
    <div className="pick-images">
      {good.map((t) => <button key={t.id} type="button" className={cx("pick", t === kept && "chosen", kept && t !== kept && "aside")} aria-label={`Comparer. ${altOf(p, number, t)}`} onClick={() => open(p.id, t.id)}>
        <Picture src={takeThumb(t.id)} alt="" loading="lazy" width={1248} height={720} /><i className="pick-number" aria-hidden>{t === kept ? <Check size={14} /> : t.number}</i></button>)}
      <Waiting film={film} plan={p} count={waiting} />
      {!good.length && !waiting && <div className="pick waiting"><ImageIcon size={16} aria-hidden /><span>{p.error ? "En échec" : "Aucune image"}</span></div>}
      {old && out.map((t) => <button key={t.id} type="button" className="pick out" aria-label={`Image ${t.number} écartée, voir pourquoi`} onClick={() => setInfo(t)}><img src={takeThumb(t.id)} alt="" loading="lazy" /><span className="pick-out">Écartée</span></button>)}
    </div>
    {editing && <ShotDialog film={film} plan={p} number={number} onClose={() => setEditing(false)} />}
    {info && <TakeDialog take={info} place={`plan ${number}`} onClose={() => setInfo(undefined)} />}
  </li>;
}

/** Comparateur : les images d'un plan au même endroit, au clavier comme à la souris. */
export function Compare({ film, start, actions, onClose }: { film: FilmDetail; start: { plan: string; take?: number }; actions: FilmActions; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null), stage = useRef<HTMLDivElement>(null), rail = useRef<HTMLDivElement>(null);
  const narrow = useBelow(760);
  const { studio } = useStore();
  const [wide, setWide] = useSaved("compare-side", false);
  const side = wide || narrow; // sur téléphone, les images se suivent en pleine largeur
  const [planId, setPlanId] = useState(start.plan);
  const [takeId, setTakeId] = useState(start.take);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  // Le choix s'affiche et le plan suivant arrive sans attendre le serveur ; les envois partent l'un après l'autre.
  const [sent, setSent] = useState<Record<string, number>>({});
  const line = useRef<Promise<unknown>>(Promise.resolve());
  const mineOf = (p: Plan) => usable(p, "images").find((t) => t.id === sent[p.id]) ?? chosen(p, "images");
  useModal(ref);

  const at = Math.max(0, film.plans.findIndex((p) => p.id === planId)), plan = film.plans[at];
  const good = usable(plan, "images"), kept = mineOf(plan);
  const take = good.find((t) => t.id === takeId) ?? kept ?? good[0];
  const left = toChoose(film.plans).filter((p) => !sent[p.id]);
  const ready = film.state === "waiting" && film.stage === "images" && left.length === 0 && !Object.keys(sent).length;
  const waiting = awaited(film, plan, "images", perImage(studio));
  const show = (p: Plan | undefined) => { if (p) { setPlanId(p.id); setTakeId(undefined); stage.current?.scrollTo(0, 0); } };
  const step = (n: number) => { if (take) setTakeId(good[(good.indexOf(take) + n + good.length) % good.length].id); };
  const back = () => stage.current?.focus({ preventScroll: true });
  // Après les images, changer de choix peut coûter une vidéo : le dire avant.
  const [dearer, setDearer] = useState<Record<number, number>>({}); // coût demandé par le serveur, au-delà de celui affiché
  const costly = !!take && dearer[take.id] > 0 || !!take && take !== kept && (film.stage === "videos" || film.stage === "film") && !usable(plan, "videos").some((v) => v.source === take.id);
  const { pays, takes, lacks, afford, agree } = useCredits();
  const moreCost = takes(plan, "image", perImage(studio)), videoCost = costly ? Math.max(takes(plan, "video", 1), dearer[take.id] ?? 0) : 0;
  const due = pays ? film.approval_cost ?? 0 : 0;
  const settled = !!take && (take.id === sent[plan.id] || (!sent[plan.id] && take.chosen === "user"));

  const choose = () => {
    if (!take || busy) return;
    if (!settled && film.auto && !afford(videoCost)) return; // sans arrêt : la vidéo se paie au choix
    if (!settled) {
      const from = plan.id, id = take.id, cost = agree(videoCost);
      setSent((all) => ({ ...all, [from]: id }));
      line.current = line.current.then(async () => {
        const done = await actions.choose(film, id, cost, (now) => setDearer((all) => ({ ...all, [id]: now })));
        setSent((all) => { if (all[from] !== id) return all; const { [from]: _, ...rest } = all; return rest; });
        if (!done) { setPlanId(from); setTakeId(id); } // refusé : revenir au plan, le message dit pourquoi
      });
    }
    const others = left.filter((p) => p.id !== plan.id);
    show(others.find((p) => film.plans.indexOf(p) > at) ?? others[0]); // le prochain sans choix ; au dernier, on reste
    back();
  };
  const keys = (e: React.KeyboardEvent) => {
    const target = e.target as HTMLElement;
    if (e.ctrlKey || e.metaKey || e.altKey || target.closest(".popover, .dialog")) return;
    const act = (run: () => void) => { e.preventDefault(); run(); };
    if (e.key === "ArrowLeft") act(() => step(-1));
    else if (e.key === "ArrowRight") act(() => step(1));
    else if (e.key === "ArrowUp") act(() => show(film.plans[at - 1]));
    else if (e.key === "ArrowDown") act(() => show(film.plans[at + 1]));
    else if (e.key === "Enter" && !e.repeat && (!target.closest("button, a") || target.closest(".candidate"))) act(choose);
    else if (e.key.toLowerCase() === "c" && !narrow) act(() => setWide(!wide));
    else if (/^[1-9]$/.test(e.key) && good[Number(e.key) - 1]) act(() => setTakeId(good[Number(e.key) - 1].id));
  };
  useEffect(() => { rail.current?.querySelector("[aria-current]")?.scrollIntoView({ block: "nearest", inline: "nearest" }); }, [planId]);
  useLayoutEffect(() => { if (narrow) stage.current?.querySelector("[aria-pressed=true]")?.scrollIntoView({ block: "nearest" }); }, [take?.id, narrow]);
  useEffect(() => { // les images du plan suivant, d'avance
    for (const p of [film.plans[at + 1], left.find((p) => p.id !== plan.id)]) if (p) for (const t of usable(p, "images")) new Image().src = takeFile(t.id);
  }, [at]); // eslint-disable-line

  const who = (id: string) => film.characters.find((c) => c.id === id)?.name ?? id;
  return createPortal(<dialog ref={ref} className="compare" aria-label="Choisir les images" onKeyDown={keys}
    onCancel={(e) => { if (e.target === ref.current) { e.preventDefault(); onClose(); } }}>
    <header>
      <div><h2>Plan {at + 1} sur {film.plans.length}</h2><span className={cx("tag", left.length ? "you" : "ok")} role="status">{left.length ? `${many(left.length, "plan")} à choisir` : <><Check size={13} aria-hidden />Tout est choisi</>}</span></div>
      <div>{!narrow && <button type="button" className={cx("button small", wide && "on")} aria-pressed={wide} title="Touche C" onClick={() => { setWide(!wide); back(); }}><Columns3 size={15} aria-hidden />Côte à côte</button>}
        <button type="button" className="icon-button" aria-label="Fermer" title="Fermer" onClick={onClose}><X size={18} /></button></div>
    </header>
    <nav ref={rail} className="compare-rail" aria-label="Plans">{film.plans.map((p, i) => { const mine = mineOf(p), some = usable(p, "images")[0], todo = !mine && some;
      return <button key={p.id} type="button" aria-current={p.id === plan.id || undefined} aria-label={`Plan ${i + 1}, ${mine ? "choisie" : some ? "à choisir" : "pas d'image"}`} onClick={() => { show(p); back(); }}>
        {mine || some ? <img src={takeThumb((mine ?? some)!.id)} alt="" className={cx(todo && "todo")} /> : <i aria-hidden><ImageIcon size={16} /></i>}
        <span>{i + 1}</span>{mine ? <Check size={14} className="good" aria-hidden /> : todo ? <i className="you-dot" aria-hidden /> : p.error && !awaited(film, p, "images", perImage(studio)) ? <TriangleAlert size={14} className="bad" aria-hidden /> : <Clock size={14} aria-hidden />}</button>; })}</nav>
    <div ref={stage} className={cx("compare-stage", side && "side")} tabIndex={-1} data-autofocus style={{ "--count": Math.min(3, Math.max(1, good.length)) } as React.CSSProperties}>
      {!good.length && <Empty icon={waiting ? Clock : plan.error ? TriangleAlert : ImageIcon} title={waiting ? "Images en file" : plan.error ? "Ce plan a échoué" : "Aucune image"} text={waiting ? "Elles apparaîtront ici dès qu'elles seront dessinées." : plan.error ?? "Demande des images pour ce plan."} />}
      {side ? good.map((t) => <button key={t.id} type="button" className={cx("candidate big", t === kept && "chosen")} aria-pressed={t === take} aria-label={altOf(plan, at + 1, t)} onClick={() => setTakeId(t.id)} onDoubleClick={choose}>
        <img src={takeFile(t.id)} alt="" width={1248} height={720} /><i className="pick-number" aria-hidden>{t === kept ? <Check size={14} /> : t.number}</i></button>)
        : good.map((t) => <img key={t.id} src={takeFile(t.id)} alt={t === take ? altOf(plan, at + 1, t) : ""} aria-hidden={t !== take} className={cx("layer", t === take && "shown")} style={{ backgroundImage: `url("${takeThumb(t.id)}")` }} />)}
    </div>
    {!side && <div className="candidates" role="group" aria-label="Images de ce plan">{good.map((t) => <button key={t.id} type="button" className={cx("candidate", t === kept && "chosen")} aria-pressed={t === take} aria-label={altOf(plan, at + 1, t)} onClick={() => setTakeId(t.id)}>
      <img src={takeThumb(t.id)} alt="" /><i className="pick-number" aria-hidden>{t === kept ? <Check size={14} /> : t.number}</i></button>)}<Waiting film={film} plan={plan} count={waiting} /></div>}
    <footer>
      <div className="compare-text"><p>{plan.summary}</p><p className="muted compare-lines">{plan.lines.map((l) => `${who(l.character)} : « ${l.text} »`).join(" ")}</p>
        {costly ? <p className="warn-text"><Info size={13} aria-hidden />Ce plan aura besoin d'une nouvelle vidéo{videoCost > 0 && ` : ${credits(videoCost)}, ${film.auto ? "payés dès ton choix" : "à payer quand tu valideras"}`}.</p> : !narrow && <p className="compare-keys"><kbd>←</kbd><kbd>→</kbd> image <kbd>↑</kbd><kbd>↓</kbd> plan <kbd>Entrée</kbd> choisir <kbd>C</kbd> côte à côte</p>}</div>
      <div className="compare-actions">
        {narrow && <><button type="button" className="icon-button" aria-label="Plan précédent" disabled={at === 0} onClick={() => show(film.plans[at - 1])}><ChevronUp size={18} /></button>
          <button type="button" className="icon-button" aria-label="Plan suivant" disabled={at === film.plans.length - 1} onClick={() => show(film.plans[at + 1])}><ChevronDown size={18} /></button></>}
        {take && <Popover className="icon-button" label="Détails de l'image" width="lg" button={<Info size={17} aria-hidden />}>{() => <TakeFacts take={take} />}</Popover>}
        <button type="button" className="icon-button" aria-label="Corriger ce plan" title="Corriger ce plan" onClick={() => setEditing(true)}><Pencil size={16} /></button>
        <button type="button" className="button" disabled={waiting > 0} aria-disabled={!!lacks(moreCost) || undefined} title="Les images actuelles sont gardées" onClick={async () => { if (afford(moreCost)) await actions.more(film, plan.id, "image", perImage(studio), agree(moreCost)); back(); }}><Plus size={15} aria-hidden />{waiting ? "En file" : <>{perImage(studio)} de plus<Cost value={moreCost} short /></>}</button>
        {take && !(ready && settled) && <button type="button" className={cx("button", !ready && "primary")} disabled={busy} onClick={(e) => { if (e.detail < 2) choose(); }}><Check size={16} aria-hidden />{!settled ? "Choisir" : left.length ? "Plan suivant" : "Choisie"}</button>}
        {ready && <button type="button" className="button primary approve" disabled={busy} aria-disabled={!!lacks(due) || undefined} onClick={async () => { if (!afford(due)) return; setBusy(true); if (await actions.approve(film, agree(due))) onClose(); else setBusy(false); }}><Check size={16} aria-hidden />Valider et lancer les vidéos{due > 0 && <Cost value={due} />}</button>}
      </div>
    </footer>
    {editing && <ShotDialog key={plan.id} film={film} plan={plan} number={at + 1} onClose={() => { setEditing(false); back(); }} />}
  </dialog>, document.body);
}
