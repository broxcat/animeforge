/** Agrandir : déposer une vidéo ou prendre un film, puis choisir, essayer, lancer et récupérer. */
import { ChevronDown, Check, ChevronLeft, Cpu, Ellipsis, Film as FilmIcon, LoaderCircle, ImageUpscale, Search, Trash2, TriangleAlert, Upload as UploadIcon } from "lucide-react";
import { useCallback, useDeferredValue, useEffect, useRef, useState } from "react";
import { call, many, weight, type Preparation, type UpscaleDetail, type UpscaleJob, type UpscaleShelf, type UpscaleVideo } from "../api";
import { QueueNotice } from "../components/Queue";
import { JobRow } from "../components/UpscaleJobs";
import { UpscaleSample } from "../components/UpscaleSample";
import { UpscaleSettings, type Choices } from "../components/UpscaleSettings";
import { Sending } from "../components/VoiceClips";
import { Confirm, cx, Dialog, Empty, Failure, Loading, Menu, Picture, Popover } from "../components/ui";
import { go } from "../router";
import { useStore } from "../store";
import { addUploads, useUploads } from "../uploads";
import { active, clock, nameOfModel, percent, perSecond, SIZES, useEstimate, useUpscale, useUpscales, videoLabel } from "../upscales";
import { State } from "./Films";

const VIDEO = (id: string) => `/agrandir/${id}` as const;

/* --- la liste */

export function Upscale() {
  const { admin } = useStore();
  const { shelf, error, reload } = useUpscales();
  const uploads = useUploads().filter((u) => u.voice === null);
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim().toLowerCase());
  const title = useRef<HTMLHeadingElement>(null);
  const settle = useCallback(() => { if (document.activeElement === document.body || !document.activeElement?.isConnected) title.current?.focus(); }, []);
  const sent = new Set(uploads.map((u) => u.clip)); // sa ligne d'envoi le montre déjà
  const videos = (shelf?.videos ?? []).filter((v) => !sent.has(v.id)).sort((a, b) => b.updated - a.updated), found = videos.filter((v) => v.name.toLowerCase().includes(q));
  return <main className="films upscale">
    <header className="voices-head"><div><h1>Agrandir</h1><p className="muted">Une vidéo plus nette, en 1080p, 1440p ou 4K. Même cadence, mêmes pistes son et sous-titres.</p></div>{shelf && <Room shelf={shelf} />}</header>
    {error && shelf && <p className="form-error" role="alert">La liste n'est peut-être plus à jour. {error}</p>}
    {!shelf ? error ? <Failure text={error} retry={reload} /> : <Loading className="film-grid" /> : <>
      <Drop shelf={shelf} />
      {(uploads.length > 0 || videos.length > 0) && <section className="upscale-list" aria-labelledby="videos-title">
        <div className="feed-top"><h2 ref={title} tabIndex={-1} id="videos-title">Mes vidéos ({videos.length + uploads.length})</h2>
          {videos.length > 5 && <label className="search"><input type="search" placeholder="Rechercher" aria-label="Rechercher une vidéo" value={search} onChange={(e) => setSearch(e.target.value)} /><Search size={16} aria-hidden /></label>}</div>
        {uploads.length > 0 && <ul className="upscale-uploads">{uploads.map((u) => <Sending key={u.key} upload={u} settle={settle} reload={reload} />)}</ul>}
        {found.length ? <div className="film-grid">{found.map((v) => <Card key={v.id} video={v} reload={reload} settle={settle} />)}</div>
          : q && <Empty icon={Search} title="Aucun résultat" text="Aucune vidéo ne porte ce nom." />}</section>}
      {!videos.length && !uploads.length && <Empty icon={ImageUpscale} title="Aucune vidéo pour l'instant" text="Dépose un animé, une série ou un film. Tu compareras plusieurs modèles sur quelques secondes avant de lancer." />}
      {admin && shelf.preparation.length > 0 && <Prepare shelf={shelf} reload={reload} />}</>}
  </main>;
}

/** Place prise par Agrandir. Sans limite pour l'administrateur : ce qui reste sur le disque. */
function Room({ shelf: { quota, disk } }: { shelf: UpscaleShelf }) {
  const { used_bytes: used, limit_bytes: limit } = quota;
  if (limit === null) return <div className={cx("gauge", !disk.available_bytes && "near")}><p><b>{weight(used)}</b> utilisés</p><small>{disk.available_bytes > 0 ? `${weight(disk.available_bytes)} disponibles sur le disque` : "Plus de place : supprime des vidéos."}</small></div>;
  const part = used / limit, note = part >= 1 ? "Place pleine : supprime des vidéos pour continuer." : part >= .9 ? "Place presque pleine." : disk.available_bytes < limit - used ? `Le disque n'a plus que ${weight(disk.available_bytes)} de libre.` : "";
  return <div className={cx("gauge", note && "near")}><p><b>{weight(used)}</b> sur {weight(limit)}</p>
    <div className="progress" role="meter" aria-label="Place utilisée par Agrandir" aria-valuemin={0} aria-valuemax={limit} aria-valuenow={Math.min(used, limit)} aria-valuetext={`${weight(used)} sur ${weight(limit)}`}><i style={{ width: `${Math.min(100, part * 100)}%` }} /></div>
    {note && <small role="status">{note}</small>}</div>;
}

function Drop({ shelf: { limits, disk, quota, films, videos } }: { shelf: UpscaleShelf }) {
  const { online } = useStore();
  const [over, setOver] = useState(false);
  const [refused, setRefused] = useState<string[]>([]);
  const [choosing, setChoosing] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const room = Math.min(disk.available_bytes, quota.limit_bytes === null ? Infinity : Math.max(0, quota.limit_bytes - quota.used_bytes)), most = Math.min(limits.file_bytes, quota.limit_bytes ?? Infinity);
  const add = (chosen: FileList | null) => {
    const files = [...chosen ?? []], reasons: string[] = [];
    const good = files.filter((f) => {
      const begun = videos.find((v) => v.state === "uploading" && v.name === f.name && v.size === f.size); // sa place est déjà comptée
      const why = !limits.extensions.some((e) => f.name.toLowerCase().endsWith(e)) ? `format refusé, choisis un fichier ${limits.extensions.join(", ")}` : !f.size ? "ce fichier est vide"
        : f.size > most ? `trop gros, ${weight(f.size)} pour ${weight(most)} au plus` : !begun && f.size > room ? `pas assez de place, il fait ${weight(f.size)} et il reste ${weight(room)}` : "";
      if (why) reasons.push(`${f.name} : ${why}.`);
      return !why;
    });
    setRefused(reasons);
    if (good.length) addUploads(null, good.map((file) => ({ file, speakers: null })));
  };
  const latest = useRef(add);
  latest.current = add;
  useEffect(() => { // lâché à côté de la zone, le navigateur ouvrirait la vidéo à la place de la page
    let leave = 0;
    const mine = (e: DragEvent) => e.dataTransfer?.types.includes("Files");
    const drag = (e: DragEvent) => { if (!mine(e)) return; e.preventDefault(); clearTimeout(leave); setOver(true); leave = window.setTimeout(() => setOver(false), 200); };
    const drop = (e: DragEvent) => { if (!mine(e)) return; e.preventDefault(); setOver(false); if (!document.querySelector("dialog[open]")) latest.current(e.dataTransfer!.files); };
    addEventListener("dragover", drag); addEventListener("drop", drop);
    return () => { clearTimeout(leave); removeEventListener("dragover", drag); removeEventListener("drop", drop); };
  }, []);
  return <section className={cx("card drop", over && "over")} aria-labelledby="drop-title">
    <div className="drop-zone"><UploadIcon size={22} aria-hidden />
      <div><h2 id="drop-title">{over ? "Lâche les fichiers ici" : "Dépose une vidéo"}</h2><p className="muted">{limits.extensions.map((e) => e.slice(1).toUpperCase()).join(", ")} · {weight(most)} au plus{room < most && <span className={cx(room < 1e9 && "warn")}> · {room > 0 ? `${weight(room)} disponibles` : "plus de place"}</span>}</p></div>
      <div className="drop-buttons"><button type="button" className="button primary" disabled={!online} onClick={() => input.current?.click()}>Choisir un fichier</button>
        <button type="button" className="button" disabled={!online} onClick={() => setChoosing(true)}><FilmIcon size={15} aria-hidden />Prendre un film du site</button></div>
      <input ref={input} type="file" hidden multiple accept={limits.extensions.join(",")} aria-label="Choisir des vidéos" onChange={(e) => { add(e.target.files); e.target.value = ""; }} /></div>
    <p className="muted small-text">Ta vidéo n'est jamais modifiée : le résultat est un nouveau fichier. Rien ne sort de cette machine.</p>
    {refused.length > 0 && <ul className="drop-refused" role="alert">{refused.map((r) => <li key={r}><TriangleAlert size={14} aria-hidden /><span>{r}</span></li>)}</ul>}
    {choosing && <FilmDialog films={films} onClose={() => setChoosing(false)} />}
  </section>;
}

function FilmDialog({ films, onClose }: { films: UpscaleShelf["films"]; onClose: () => void }) {
  const { attempt } = useStore();
  const [busy, setBusy] = useState("");
  const take = async (film: string) => {
    setBusy(film);
    const v = await attempt(() => call<UpscaleVideo>("POST", "upscales", { film }));
    setBusy("");
    if (v) { onClose(); go(VIDEO(v.id)); }
  };
  return <Dialog title="Prendre un film du site" wide onClose={onClose}>
    {films.length ? <ul className="film-choice">{films.map((f, i) => <li key={f.id}><button type="button" className="menu-item" disabled={!!busy} data-autofocus={i === 0 || undefined} onClick={() => take(f.id)}>
      {busy === f.id ? <LoaderCircle size={18} className="spin" aria-hidden /> : <FilmIcon size={18} aria-hidden />}<span className="menu-text">{f.name || "Film sans nom"}<small>{f.width}×{f.height} · {clock(f.duration_s)}</small></span></button></li>)}</ul>
      : <p className="muted">Aucun film monté et à jour. Termine un film dans Films, il apparaîtra ici.</p>}
    <footer><button type="button" className="button" onClick={onClose}>Fermer</button></footer></Dialog>;
}

const facts = (v: UpscaleVideo) => [v.info && `${v.info.display_width}×${v.info.display_height}`, v.info && clock(v.info.duration_s), weight(v.disk_bytes)].filter(Boolean).join(" · ");

function DeleteVideo({ video: v, onClose, done }: { video: UpscaleVideo; onClose: () => void; done: () => unknown }) {
  const { attempt } = useStore();
  return <Confirm title="Supprimer cette vidéo ?" action="Supprimer la vidéo" onClose={onClose} text={`« ${v.name} » est effacée du serveur avec son essai${v.results ? ` et ${many(v.results, "résultat")}` : ""} : ${weight(v.disk_bytes)} libérés. C'est définitif.${v.origin === "film" ? " Le film, lui, reste dans Films." : " Le fichier sur ton appareil n'est pas touché."}`}
    onConfirm={async () => { const ok = await attempt(() => call("DELETE", `upscales/${v.id}`)); if (!ok) return false; await done(); }} />;
}

function Card({ video: v, reload, settle }: { video: UpscaleVideo; reload: () => Promise<void>; settle: () => void }) {
  const [deleting, setDeleting] = useState(false);
  const state = videoLabel(v), j = v.current, part = v.state === "checking" ? (v.progress ?? 0) * 100 : v.state === "uploading" ? percent(v.received, v.size) : j && active(j) ? percent(j.frames_done, j.frames_total) : 0;
  return <article className="upscale-card"><a className="film-card" href={VIDEO(v.id)} onClick={(e) => { if (e.ctrlKey || e.metaKey) return; e.preventDefault(); go(VIDEO(v.id)); }}>
    <div className="film-cover">{v.thumb ? <Picture src={`/api/upscales/${v.id}/thumb`} alt="" loading="lazy" /> : v.state === "refused" ? <TriangleAlert size={26} aria-hidden /> : <ImageUpscale size={26} aria-hidden />}<State tone={state.tone} text={state.text} />
      {part > 0 && <div className="progress" aria-hidden><i style={{ width: `${part}%` }} /></div>}</div>
    <b title={v.name}>{v.name}</b><small>{v.state === "refused" ? v.error : facts(v)}</small></a>
    <Popover className="icon-button" width="sm" label={`Actions pour ${v.name}`} button={<Ellipsis size={17} aria-hidden />}>{(close) => <Menu label="Actions" close={close} items={[{ id: "delete", label: v.state === "refused" ? "Retirer" : "Supprimer", icon: Trash2, danger: true, run: () => setDeleting(true) }]} />}</Popover>
    {deleting && <DeleteVideo video={v} onClose={() => setDeleting(false)} done={async () => { await reload(); settle(); }} />}</article>;
}

/** Administrateur : préparer la carte d'avance, pour que le premier calcul ne l'attende pas. */
function Prepare({ shelf, reload }: { shelf: UpscaleShelf; reload: () => Promise<void> }) {
  const { attempt } = useStore();
  const keys = [...new Set(shelf.preparation.map((p) => `${p.model} ${p.source}`))], rows = keys.map((k) => shelf.preparation.filter((p) => `${p.model} ${p.source}` === k)), left = shelf.preparation.filter((p) => p.state !== "done").length;
  const start = async (p: Preparation) => { await attempt(() => call("POST", "upscales/prepare", { model: p.model, source: p.source, resolution: p.resolution })); await reload(); };
  const words = { todo: "Préparer", queued: "En file", running: "En cours", done: "Prête", failed: "Réessayer" };
  return <details className="card prepare"><summary><Cpu size={16} aria-hidden /><span><b>Préparer la carte d'avance</b><small>{left ? `${many(left, "taille")} à préparer sur ${shelf.preparation.length}` : "Toutes les tailles courantes sont prêtes"}</small></span><ChevronDown size={16} className="prepare-arrow" aria-hidden /></summary>
    <p className="muted small-text">La première vidéo d'une taille attend que la carte se règle. Le faire ici évite cette attente. Le réglage reste après un redémarrage.</p>
    <table><thead><tr><th>Modèle</th><th>Depuis</th><th>Vers</th></tr></thead><tbody>{rows.map((r) => <tr key={r[0].model + r[0].source}><th scope="row">{nameOfModel(shelf.models, r[0].model)}</th><td>{r[0].source.replace("x", "×")}</td>
      <td><div>{r.map((p) => p.state === "todo" || p.state === "failed" ? <button key={p.resolution} type="button" className="button small" title={p.error ?? undefined} aria-label={`${words[p.state]} : ${nameOfModel(shelf.models, p.model)}, ${p.source} vers ${SIZES[p.resolution]}`} onClick={() => start(p)}>{p.state === "failed" && <TriangleAlert size={13} className="bad" aria-hidden />}{SIZES[p.resolution]} : {words[p.state]}</button>
        : <span key={p.resolution} className={cx("tag", p.state === "done" && "ok")}>{p.state === "done" ? <Check size={12} aria-hidden /> : p.state === "running" && <LoaderCircle size={12} className="spin" aria-hidden />}{SIZES[p.resolution]} : {words[p.state]}</span>)}</div>{r.filter((p) => p.error).map((p) => <small key={p.resolution} className="bad-text">{SIZES[p.resolution]} : {p.error}</small>)}</td></tr>)}</tbody></table></details>;
}

/* --- une vidéo */

/** Ce qui calcule d'abord, puis ce qui attend, puis le reste. */
const order = (j: UpscaleJob) => j.state === "running" || j.state === "pausing" ? 0 : active(j) ? 1 : 2;

export function UpscalePage({ id }: { id: string }) {
  const { shelf, error: shelfError, reload: refresh } = useUpscales();
  const { video: v, error, gone, reload } = useUpscale(id);
  const [deleting, setDeleting] = useState(false);
  const back = <button type="button" className="icon-button" aria-label="Retour à Agrandir" title="Retour" onClick={() => go("/agrandir")}><ChevronLeft size={20} /></button>;
  if (gone) return <main className="films upscale"><Empty icon={ImageUpscale} title="Vidéo introuvable" text="Elle a été supprimée, ou l'adresse est fausse."><button type="button" className="button" onClick={() => go("/agrandir")}>Revenir à Agrandir</button></Empty></main>;
  if (!v || !shelf) return <main className="films upscale">{error || shelfError ? <Failure text={error || shelfError} retry={() => { reload(); refresh(); }} /> : <LoaderCircle size={24} className="spin" role="status" aria-label="Chargement" />}</main>;
  const i = v.info;
  return <main className="films upscale upscale-page">
    <header className="voice-head">{back}<div><h1 tabIndex={-1}>{v.name}</h1><small>{[i && `${i.display_width}×${i.display_height}`, i && (i.variable_fps ? "cadence variable" : perSecond(i.fps)), i && clock(i.duration_s), i && (i.audio ? many(i.audio, "piste son", "pistes son") : "sans son"), i && i.subtitles > 0 && many(i.subtitles, "sous-titre"), `${weight(v.disk_bytes).replace(" ", "\u00a0")} sur le serveur`].filter(Boolean).join(" · ")}</small></div>
      <Popover className="icon-button" width="sm" label="Actions" button={<Ellipsis size={18} aria-hidden />}>{(close) => <Menu label="Actions" close={close} items={[{ id: "delete", label: "Supprimer la vidéo", icon: Trash2, danger: true, run: () => setDeleting(true) }]} />}</Popover></header>
    {error && <p className="form-error" role="alert">L'écran n'est peut-être plus à jour. {error}</p>}
    {v.warnings.map((w) => <p key={w.text} className="warn-line"><TriangleAlert size={14} aria-hidden /><span>{w.text}</span></p>)}
    {v.state === "ready" && i ? <Ready video={v} shelf={shelf} reload={reload} refresh={refresh} /> : <Arriving video={v} shelf={shelf} reload={reload} remove={() => setDeleting(true)} />}
    {deleting && <DeleteVideo video={v} onClose={() => setDeleting(false)} done={() => go("/agrandir")} />}
  </main>;
}

/** Avant d'être prête : dépôt, contrôle, refus. */
function Arriving({ video: v, shelf, reload, remove }: { video: UpscaleDetail; shelf: UpscaleShelf; reload: () => Promise<void>; remove: () => void }) {
  const { attempt, notify } = useStore();
  const upload = useUploads().find((u) => u.voice === null && u.clip === v.id);
  const input = useRef<HTMLInputElement>(null);
  if (upload) return <ul className="upscale-uploads"><Sending upload={upload} settle={() => {}} reload={reload} /></ul>;
  if (v.state === "checking") return <Empty icon={ImageUpscale} title="Contrôle du fichier" text="La vidéo est relue en entier avant d'être acceptée : environ une minute pour un épisode de 24 min. Tu peux quitter cette page."><div className="progress" role="progressbar" aria-label="Contrôle du fichier" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.floor((v.progress ?? 0) * 100)}><i style={{ width: `${(v.progress ?? 0) * 100}%` }} /></div></Empty>;
  if (v.state === "refused") return <Empty icon={TriangleAlert} title="Vidéo refusée" text={`${v.error ?? ""} Le fichier a été effacé du serveur, celui de ton appareil n'est pas touché.`}><button type="button" className="button" onClick={remove}>Retirer de la liste</button></Empty>;
  const whole = v.received >= v.size;
  const again = (file?: File) => {
    if (!file) return;
    if (file.size !== v.size || file.name !== v.name) return notify(`Ce n'est pas le même fichier. Choisis « ${v.name} », ${weight(v.size)}.`, true);
    addUploads(null, [{ file, speakers: null }]);
  };
  return <Empty icon={UploadIcon} title={whole ? "Tout est reçu" : `Dépôt interrompu à ${percent(v.received, v.size)} %`} text={whole ? "Il reste à contrôler le fichier." : "Choisis à nouveau le même fichier : l'envoi repart de là. Sans nouvelle pendant 24 h, ce dépôt est effacé."}>
    {whole ? <button type="button" className="button primary" onClick={async () => { await attempt(() => call("POST", `upscales/${v.id}/complete`)); await reload(); }}>Terminer le dépôt</button> : <button type="button" className="button primary" onClick={() => input.current?.click()}>Choisir le fichier</button>}
    <input ref={input} type="file" hidden accept={shelf.limits.extensions.join(",")} aria-label="Reprendre le dépôt" onChange={(e) => { again(e.target.files?.[0]); e.target.value = ""; }} /></Empty>;
}

function Ready({ video: v, shelf, reload, refresh }: { video: UpscaleDetail; shelf: UpscaleShelf; reload: () => Promise<void>; refresh: () => Promise<void> }) {
  const { models } = shelf;
  const [choices, setChoices] = useState<Choices>(() => {
    const first = models.find((m) => m.id === v.current?.model && !m.unavailable) ?? models.find((m) => m.default && !m.unavailable) ?? models.find((m) => !m.unavailable) ?? models[0];
    return { model: first.id, resolution: v.resolutions.find((r) => r.possible)?.id, denoise: v.current?.denoise ?? models.find((m) => m.denoise)?.denoise?.default ?? 0, keep: false };
  });
  const set = (change: Partial<Choices>) => setChoices((c) => ({ ...c, ...change }));
  const denoise = models.find((m) => m.id === choices.model)?.denoise ? choices.denoise : null;
  const { estimate, error, stale, again } = useEstimate(v.id, choices.resolution, denoise, choices.keep);
  const title = useRef<HTMLHeadingElement>(null);
  const settle = useCallback(() => { if (document.activeElement === document.body || !document.activeElement?.isConnected) title.current?.focus(); }, []);
  const renders = [...v.renders].sort((a, b) => order(a) - order(b) || b.created - a.created);
  return <div className="upscale-columns">
    <UpscaleSample video={v} shelf={shelf} estimate={stale ? undefined : estimate} model={choices.model} resolution={choices.resolution} denoise={denoise} keep={choices.keep} onChoose={(model) => set({ model })} reload={reload} refresh={refresh} />
    <UpscaleSettings video={v} models={models} choices={choices} set={set} estimate={estimate} stale={stale} problem={error} again={again} launched={async () => { await reload(); title.current?.focus(); title.current?.scrollIntoView({ block: "center" }); }} />
    <section className="upscale-renders" aria-labelledby="renders-title"><h2 ref={title} tabIndex={-1} id="renders-title">Agrandissements{renders.length > 0 && ` (${renders.length})`}</h2>
      {renders.some((j) => j.state === "queued") && <QueueNotice resume />}
      {renders.length ? <ul>{renders.map((j) => <JobRow key={j.id} job={j} models={models} reload={reload} settle={settle} />)}</ul> : <p className="muted">Rien de lancé pour cette vidéo. Le calcul continue même si tu fermes la page, et chaque morceau fini est gardé.</p>}</section>
  </div>;
}
