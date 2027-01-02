/** Les clips d'une voix : en déposer, suivre leur calcul, répondre aux questions. */
import { Ban, Check, CircleCheck, CircleHelp, Clock, FileVideo, LoaderCircle, Pause, RefreshCw, RotateCcw, Trash2, TriangleAlert, Upload as UploadIcon, WifiOff, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { about, call, many, seconds, weight, type ApiError, type Clip, type ClipState, type Question, type VoiceDetail, type VoiceLive, type VoiceShelf } from "../api";
import { Elapsed } from "../films";
import { useStore } from "../store";
import { addUploads, dropUpload, retryUpload, useUploads, type Upload } from "../uploads";
import { Listen, stopSound } from "../voices";
import { Confirm, cx } from "./ui";

const SHOWN = 10; // clips terminés
const ORDER: ClipState[] = ["question", "failed", "running", "uploading", "waiting", "cancelled", "done"];
const STEPS = { analysis: "extraction de l'audio", separation: "séparation de la voix et du fond", speakers: "découpage et personnes" };
const stepText = (step: Clip["step"]) => step && step in STEPS ? `Étape ${Object.keys(STEPS).indexOf(step) + 1} sur 3 : ${STEPS[step as keyof typeof STEPS]}` : "";
const percent = (part: number, whole: number) => whole ? Math.min(100, Math.floor(part / whole * 100)) : 0;

export function ClipsView({ voice, shelf, live, held, reload }: { voice: VoiceDetail; shelf?: VoiceShelf; live: VoiceLive | null; held: boolean; reload: () => Promise<void> }) {
  const uploads = useUploads().filter((u) => u.voice === voice.id);
  const [all, setAll] = useState(false);
  const title = useRef<HTMLHeadingElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const mine = new Set(uploads.map((u) => u.clip)); // sa ligne d'envoi le montre déjà
  const clips = voice.clips.filter((c) => !mine.has(c.id)).sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state) || (a.state === "done" ? b.created - a.created : a.created - b.created));
  const extra = all ? 0 : Math.max(0, clips.filter((c) => c.state === "done").length - SHOWN);
  const shown = extra ? clips.slice(0, -extra) : clips;
  /** La ligne où était le focus a changé ou disparu : question suivante, sinon le titre. */
  const settle = useCallback(() => { if (document.activeElement === document.body || !document.activeElement?.isConnected) (list.current?.querySelector<HTMLElement>(".ask h4") ?? title.current)?.focus(); }, []);
  const showAll = () => { flushSync(() => setAll(true)); list.current?.children[shown.length + uploads.length]?.querySelector<HTMLElement>("h3")?.focus(); };
  return <>
    <Drop voice={voice} shelf={shelf} />
    <section className="clips-list" aria-labelledby="clips-title">
      <h2 ref={title} tabIndex={-1} id="clips-title">Clips{clips.length + uploads.length ? ` (${clips.length + uploads.length})` : ""}</h2>
      {!clips.length && !uploads.length ? <p className="muted">Aucun clip. Dépose un premier extrait où le personnage parle : les calculs commencent dès qu'il est reçu.</p>
        : <ul ref={list}>{uploads.map((u) => <Sending key={`u${u.key}`} upload={u} settle={settle} reload={reload} />)}
          {shown.map((c) => <ClipRow key={c.id} clip={c} voice={voice} live={live?.clip === c.id ? live : null} held={held} reload={reload} settle={settle} />)}</ul>}
      {extra > 0 && <button type="button" className="button" onClick={showAll}>Afficher {extra > 1 ? `les ${extra} autres clips terminés` : "le dernier clip terminé"}</button>}
    </section></>;
}

/* --- déposer */

interface Picked { key: number; file: File; people: string; refusal: string; resumes: Clip | null }
let picks = 0;

function Drop({ voice, shelf }: { voice: VoiceDetail; shelf?: VoiceShelf }) {
  const { online } = useStore();
  const [files, setFiles] = useState<Picked[]>([]);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const limits = shelf?.limits, room = shelf?.disk.available_bytes ?? 0;
  const refusal = (f: File) => !limits ? "" : !limits.extensions.some((e) => f.name.toLowerCase().endsWith(e)) ? `Format refusé : choisis un fichier ${limits.extensions.join(", ")}.`
    : !f.size ? "Ce fichier est vide." : f.size > limits.file_bytes ? `Trop gros : ${weight(f.size)}, pour ${weight(limits.file_bytes)} au plus. Découpe-le.` : "";
  const add = (chosen: FileList | null) => {
    const fresh = [...chosen ?? []].filter((f) => !files.some((p) => p.file.name === f.name && p.file.size === f.size));
    setFiles([...files, ...fresh.map((file) => ({ key: ++picks, file, people: "", refusal: refusal(file), resumes: voice.clips.find((c) => c.state === "uploading" && c.name === file.name && c.size === file.size) ?? null }))]);
  };
  const latest = useRef(add);
  latest.current = add;
  useEffect(() => { // lâché à côté de la zone, le navigateur ouvrirait la vidéo à la place de la page
    let leave = 0;
    const drag = (e: DragEvent) => { if (!e.dataTransfer?.types.includes("Files")) return; e.preventDefault(); clearTimeout(leave); setOver(true); leave = window.setTimeout(() => setOver(false), 200); };
    const drop = (e: DragEvent) => { if (!e.dataTransfer?.types.includes("Files")) return; e.preventDefault(); setOver(false); if (!document.querySelector("dialog[open]")) latest.current(e.dataTransfer.files); };
    addEventListener("dragover", drag); addEventListener("drop", drop);
    return () => { clearTimeout(leave); removeEventListener("dragover", drag); removeEventListener("drop", drop); };
  }, []);
  const good = files.filter((p) => !p.refusal), total = good.reduce((sum, p) => sum + p.file.size - (p.resumes?.received ?? 0), 0);
  const wrong = (p: Picked) => p.people !== "" && !(/^\d+$/.test(p.people) && +p.people >= 1 && +p.people <= 20);
  const send = () => {
    addUploads(voice.id, good.map((p) => ({ file: p.file, speakers: p.people && !p.resumes ? +p.people : null })));
    flushSync(() => setFiles([]));
    button.current?.focus({ preventScroll: true });
  };
  return <section className={cx("card drop", over && "over")} aria-labelledby="drop-title">
    <div className="drop-zone"><UploadIcon size={22} aria-hidden />
      <div><h2 id="drop-title">{over ? "Lâche les fichiers ici" : "Dépose des clips vidéo"}</h2>
        {limits && <p className="muted">{limits.extensions.map((e) => e.slice(1).toUpperCase()).join(", ")} · {weight(limits.file_bytes)} et {Math.round(limits.clip_seconds / 60)} min au plus par clip · <span className={cx(room < 1e9 && "warn")}>{room ? `${weight(room)} disponibles` : "plus de place : supprime des voix ou des créations"}</span></p>}</div>
      <button ref={button} type="button" className={cx("button", !files.length && "primary")} disabled={!limits} onClick={() => input.current?.click()}>Choisir des fichiers</button>
      <input ref={input} type="file" hidden multiple accept={limits?.extensions.join(",")} aria-label="Choisir des clips" onChange={(e) => { add(e.target.files); e.target.value = ""; }} /></div>
    <p className="muted small-text"><b>Garde l'original.</b> La vidéo est effacée du serveur dès que son audio en est extrait.</p>
    {files.length > 0 && <form className="picked" onSubmit={(e) => { e.preventDefault(); if (good.length && !good.some(wrong)) send(); }}>
      <p id="people-help">Nombre de personnes, si tu le sais : compte celles qui disent au moins une phrase d'environ 3 s. Sinon laisse vide, la question te sera posée si besoin.</p>
      <ul>{files.map((p) => <li key={p.key} className={cx(p.refusal && "refused")}>
        {p.refusal ? <TriangleAlert size={18} className="bad" aria-hidden /> : <FileVideo size={18} aria-hidden />}
        <div><b>{p.file.name}</b><small>{weight(p.file.size)}{p.resumes && ` · Reprend à ${percent(p.resumes.received, p.resumes.size)} %`}</small>
          {p.refusal ? <small className="bad-text">{p.refusal}</small> : p.file.size - (p.resumes?.received ?? 0) > room && <small className="warn">Pas assez de place pour ce fichier en ce moment.</small>}
          {wrong(p) && <small className="bad-text" role="alert">De 1 à 20 personnes, ou rien.</small>}</div>
        {!p.refusal && !p.resumes && <label className="people"><span>Personnes</span><input inputMode="numeric" value={p.people} maxLength={2} placeholder="?" aria-describedby="people-help" aria-invalid={wrong(p) || undefined} aria-label={`Nombre de personnes dans ${p.file.name}, facultatif`}
          onChange={(e) => setFiles(files.map((o) => o.key === p.key ? { ...o, people: e.target.value.trim() } : o))} /></label>}
        <button type="button" className="icon-button" aria-label={`Retirer ${p.file.name}`} title="Retirer" onClick={() => { flushSync(() => setFiles(files.filter((o) => o.key !== p.key))); button.current?.focus({ preventScroll: true }); }}><X size={16} /></button></li>)}</ul>
      {good.length > 1 && total > room && good.every((p) => p.file.size <= room) && <p className="warn small-text">Ces fichiers font {weight(total)} en tout, plus que la place disponible. Ils partent un par un, et chaque vidéo est effacée une fois son audio extrait : les derniers devront peut-être attendre.</p>}
      <footer><button type="button" className="button" onClick={() => { flushSync(() => setFiles([])); button.current?.focus(); }}>Tout retirer</button>
        <button className="button primary" disabled={!good.length || good.some(wrong) || !online}>{good.length > 1 ? `Envoyer ${good.length} clips` : "Envoyer le clip"}</button></footer>
    </form>}
  </section>;
}

/* --- envoyer */

const Row = ({ icon, tone, name, facts, children, actions, id }: { icon: ReactNode; tone?: string; name: string; facts: (string | number | false | null | undefined)[]; children?: ReactNode; actions?: ReactNode; id?: string }) =>
  <li className={cx("clip-row", tone)} data-clip={id}><i className="queue-icon" aria-hidden>{icon}</i>
    <div className="clip-main"><h3 tabIndex={-1}>{name}</h3><small>{facts.filter(Boolean).join(" · ")}</small>{children}</div>
    {actions && <span className="clip-actions">{actions}</span>}</li>;

/** Sert aussi aux vidéos à agrandir (`voice` null). */
export function Sending({ upload: u, settle, reload }: { upload: Upload; settle: () => void; reload: () => Promise<void> }) {
  const { attempt } = useStore();
  const [asking, setAsking] = useState(false);
  const { size } = u.file, spent = (performance.now() - u.since) / 1000, speed = spent > 3 ? (u.sent - u.from) / spent : 0;
  const text = { waiting: "Attend son tour", reading: "Lecture du fichier", sending: `Envoi : ${percent(u.sent, size)} %`, checking: "Contrôle du fichier par le serveur, une minute au plus pour un gros clip", cut: "Connexion coupée. L'envoi reprend tout seul dès qu'elle revient.",
    session: "Session finie. L'envoi reprend quand tu es reconnecté.", full: u.error, refused: u.error }[u.phase];
  const drop = async () => {
    flushSync(() => dropUpload(u.key));
    if (u.clip && u.phase !== "refused") await attempt(() => call("DELETE", u.voice === null ? `upscales/${u.clip}` : `voices/${u.voice}/clips/${u.clip}`).catch((e: ApiError) => { if (e.status !== 404) throw e; }));
    await reload(); settle();
  };
  const bad = u.phase === "refused" || u.phase === "full";
  return <Row name={u.file.name} tone={bad ? "failed" : u.phase === "sending" ? "running" : ""} facts={[weight(size), u.speakers && many(u.speakers, "personne"), u.phase === "sending" && speed > 0 && u.sent < size && `encore ${about((size - u.sent) / speed)}`]}
    icon={bad ? <TriangleAlert size={17} /> : u.phase === "cut" ? <WifiOff size={17} /> : u.phase === "waiting" || u.phase === "session" ? <Clock size={17} /> : <LoaderCircle size={17} className="spin" />}
    actions={<>{u.phase === "full" && <button type="button" className="button small" onClick={() => retryUpload(u.key)}><RefreshCw size={14} aria-hidden />Réessayer</button>}
      <button type="button" className="icon-button" aria-label={`${u.phase === "refused" ? "Retirer" : "Arrêter l'envoi"} : ${u.file.name}`} title={u.phase === "refused" ? "Retirer" : "Arrêter l'envoi"} onClick={() => u.phase === "refused" || !u.sent ? drop() : setAsking(true)}><X size={16} /></button></>}>
    <p className={cx("clip-state", bad && "bad-text")} role={bad ? "alert" : undefined}>{text}</p>
    {(u.sent > 0 || u.phase === "sending") && !["refused", "checking"].includes(u.phase) && <div className="progress" role="progressbar" aria-label={`Envoi de ${u.file.name}`} aria-valuenow={percent(u.sent, size)} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${percent(u.sent, size)}%` }} /></div>}
    {asking && <Confirm title="Arrêter cet envoi ?" back="Continuer l'envoi" action="Arrêter et effacer" onClose={() => setAsking(false)} onConfirm={drop} text={`Les ${weight(u.sent)} déjà reçus de « ${u.file.name} » sont effacés du serveur. Le fichier sur ton appareil n'est pas touché.`} />}
  </Row>;
}

/* --- suivre */

function ClipRow({ clip: c, voice, live, held, reload, settle }: { clip: Clip; voice: VoiceDetail; live: VoiceLive | null; held: boolean; reload: () => Promise<void>; settle: () => void }) {
  const { attempt, notify } = useStore();
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState<"redo" | "delete">();
  const input = useRef<HTMLInputElement>(null);
  const path = `voices/${voice.id}/clips/${c.id}`, can = (a: Clip["actions"][number]) => c.actions.includes(a);
  const act = async (method: string, route: string) => { setBusy(true); await attempt(() => call(method, route, undefined, 600_000)); await reload(); setBusy(false); settle(); };
  const cut = c.state === "uploading" && c.received < c.size;
  const again = (file?: File) => {
    if (!file) return;
    if (file.size !== c.size) return notify(`Ce n'est pas le même fichier : celui du dépôt fait ${weight(c.size)}, celui-ci ${weight(file.size)}. Choisis « ${c.name} ».`, true);
    addUploads(voice.id, [{ file, speakers: null }]);
  };
  const now = live && live.step === c.step ? live : null;
  const state = { uploading: cut ? `Dépôt interrompu à ${percent(c.received, c.size)} %. Choisis à nouveau le même fichier : l'envoi repart de là.` : "Tout est reçu, mais pas encore contrôlé.",
    waiting: `${held ? "En attente, la file ne tourne pas" : "Dans la file"}. ${stepText(c.step)}`, running: stepText(c.step), question: "", failed: c.error ?? "Ce clip a échoué.", cancelled: "Calculs annulés. Ce qui était fini est gardé.",
    done: c.result ? `${many(c.result.accepted, "passage retenu", "passages retenus")}, ${many(c.result.doubts, "douteux", "douteux")}, ${many(c.result.rejected, "rejeté")}` : "Terminé" }[c.state];
  const Icon = now?.pause ? Pause : { uploading: FileVideo, waiting: Clock, running: LoaderCircle, question: CircleHelp, failed: TriangleAlert, cancelled: Ban, done: CircleCheck }[c.state];
  return <Row id={c.id} name={c.name} tone={c.state} icon={<Icon size={17} className={cx(c.state === "running" && !now?.pause && "spin")} />}
    facts={[c.duration_s !== null && seconds(c.duration_s), weight(c.size), c.speakers && many(c.speakers, "personne"), c.recognized && (c.recognized === "auto" ? "reconnu tout seul" : "indiqué par toi")]}
    actions={(cut || c.actions.length > 0) && <>
      {cut && <><button type="button" className="button small" onClick={() => input.current?.click()}><UploadIcon size={14} aria-hidden />Choisir le fichier</button>
        <input ref={input} type="file" hidden accept=".mp4,.mkv,.mov" aria-label={`Reprendre le dépôt de ${c.name}`} onChange={(e) => { again(e.target.files?.[0]); e.target.value = ""; }} /></>}
      {can("complete") && <button type="button" className="button small" disabled={busy} onClick={() => act("POST", `${path}/complete`)}>{busy ? <LoaderCircle size={14} className="spin" aria-hidden /> : <Check size={14} aria-hidden />}Terminer le dépôt</button>}
      {can("retry") && <button type="button" className="button small" disabled={busy} onClick={() => act("POST", `${path}/retry`)}><RefreshCw size={14} aria-hidden />Relancer</button>}
      {can("redo") && <button type="button" className="icon-button" aria-label={`Refaire ${c.name}`} title={voice.busy ? "Refaire : attends la fin des calculs, ou annule-les" : "Refaire"} disabled={voice.busy || busy} onClick={() => setAsking("redo")}><RotateCcw size={16} /></button>}
      {can("delete") && <button type="button" className="icon-button" aria-label={`Supprimer ${c.name}`} title="Supprimer" disabled={busy} onClick={() => setAsking("delete")}><Trash2 size={16} /></button>}</>}>
    {state && <p className={cx("clip-state", c.state === "failed" && "bad-text")}>{state}{now && (now.pause ? <>. {now.pause}</> : <>, <Elapsed live={now} /></>)}</p>}
    {now && now.max > 0 && <div className="progress" role="progressbar" aria-label={stepText(c.step)} aria-valuenow={percent(now.value, now.max)} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${percent(now.value, now.max)}%` }} /></div>}
    {c.result?.warnings.map((w) => <p key={w} className="clip-warning"><TriangleAlert size={13} aria-hidden /><span>{w}</span></p>)}
    {c.question && <Ask key={c.question.id} clip={c} question={c.question} voice={voice} reload={reload} settle={settle} />}
    {asking === "redo" && <Confirm title="Refaire ce clip ?" action="Refaire le clip" onClose={() => setAsking(undefined)} onConfirm={() => act("POST", `${path}/redo`)}
      text={`La personne choisie dans « ${c.name} » est oubliée, avec les références qui en viennent. Les clips reconnus tout seuls après lui sont recalculés aussi. Tes réponses sur les passages sont gardées.`} />}
    {asking === "delete" && <Confirm title="Supprimer ce clip ?" action="Supprimer le clip" onClose={() => setAsking(undefined)} onConfirm={() => act("DELETE", path)}
      text={`« ${c.name} » et ce qui en a été tiré sont effacés du serveur. C'est définitif. La vidéo d'origine, sur ton appareil, n'est pas touchée.`} />}
  </Row>;
}

/* --- répondre */

const LANGUAGES: Record<string, string> = { jpn: "Japonais", fra: "Français", fre: "Français", eng: "Anglais" };

function Ask({ clip, question: q, voice, reload, settle }: { clip: Clip; question: Question; voice: VoiceDetail; reload: () => Promise<void>; settle: () => void }) {
  const { attempt } = useStore();
  const [busy, setBusy] = useState(false);
  const [count, setCount] = useState("");
  const url = (n: number, choice?: string) => `/api/voices/${voice.id}/clips/${clip.id}/audio?example=${n}${choice === undefined ? "" : `&choice=${encodeURIComponent(choice)}`}`;
  const answer = async (body: Record<string, unknown>) => {
    setBusy(true); stopSound();
    await attempt(() => call("POST", `voices/${voice.id}/clips/${clip.id}/answer`, { question: q.id, ...body }));
    await reload(); // refusée aussi : la question a pu changer
    setBusy(false); settle();
  };
  const valid = /^\d+$/.test(count) && +count >= 1 && +count <= (q.max ?? 20);
  const { missing } = voice.references;
  if (q.kind === "speakers") return <form className="ask" onSubmit={(e) => { e.preventDefault(); if (valid && !busy) answer({ speakers: +count }); }}>
    <h4 tabIndex={-1}>Combien de personnes parlent dans ce clip ?</h4>
    <p className="muted">Compte seulement celles qui disent au moins une phrase d'environ 3 s, {voice.name} compris. Un mot ou un cri isolé ne compte pas.</p>
    {q.examples.length > 0 && <div className="excerpts">{q.examples.map((x, i) => <Listen key={x.n} src={url(x.n)} label={`extrait ${i + 1} du clip`} duration={x.duration_s} />)}</div>}
    <div className="count"><label className="field">Personnes{q.max ? `, de 1 à ${q.max}` : ""}<input inputMode="numeric" value={count} maxLength={2} aria-invalid={count !== "" && !valid || undefined} onChange={(e) => setCount(e.target.value.trim())} /></label>
      <button className="button primary" disabled={!valid || busy}>Valider</button></div></form>;
  if (q.kind === "track") return <div className="ask"><h4 tabIndex={-1}>Quelle piste audio utiliser ?</h4>
    <p className="muted">Ce fichier en contient {q.choices.length}. Prends celle où l'on entend la bonne langue.</p>
    <ul>{q.choices.map((o, i) => { const name = `Piste ${i + 1}`; return <li key={o.value}><div><b>{name}{` : ${LANGUAGES[o.language ?? ""] ?? (o.language && o.language !== "und" ? o.language : "langue inconnue")}`}</b><small>{[o.title, o.channel_layout, o.codec?.toUpperCase()].filter(Boolean).join(" · ")}</small>
      <div className="excerpts">{o.examples.map((x, n) => <Listen key={x.n} src={url(x.n, o.value)} label={`${name}, extrait ${n + 1}`} duration={x.duration_s} />)}</div></div>
      <button type="button" className="button" disabled={busy} aria-label={`Utiliser la ${name.toLowerCase()}`} onClick={() => answer({ track: o.value })}>Utiliser</button></li>; })}</ul></div>;
  return <div className="ask"><h4 tabIndex={-1}>Laquelle de ces personnes est {voice.name} ?</h4>
    <p className="muted">Écoute un ou deux extraits de chacune.{missing > 0 && ` Il manque ${many(missing, "passage")} de référence avant la reconnaissance automatique : d'ici là, chaque clip pose cette question.`}</p>
    <ul>{q.choices.map((o, i) => { const name = `Personne ${i + 1}`; return <li key={o.value}><div><b>{name}</b><small>{[o.passages !== undefined && many(o.passages, "passage"), o.speech_s !== undefined && `${seconds(o.speech_s)} de parole`].filter(Boolean).join(" · ")}</small>
      <div className="excerpts">{o.examples.map((x, n) => <Listen key={x.n} src={url(x.n, o.value)} label={`${name}, extrait ${n + 1}`} duration={x.duration_s} />)}</div></div>
      <button type="button" className="button" disabled={busy} aria-label={`C'est lui : ${name.toLowerCase()}`} onClick={() => answer({ target: o.value })}>C'est lui</button></li>; })}</ul>
    <button type="button" className="button" disabled={busy} onClick={() => answer({ target: "none" })}>Personne de ce clip</button></div>;
}
