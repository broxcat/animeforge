/** L'espace d'un autre compte, vu par l'administrateur : page à part, lecture seule, 15 minutes. Aucun événement en direct n'y entre. */
import { ChevronLeft, Eye, Images, LoaderCircle, LockKeyhole, Search, Timer, TriangleAlert, Upload, Users, WandSparkles } from "lucide-react";
import { useCallback, useDeferredValue, useEffect, useRef, useState, type ReactNode } from "react";
import { call, events, many, plain, thumbUrl, titleOf, weight, type ApiError, type SpaceView } from "../api";
import { VisitDialog } from "../components/Accounts";
import { Facts, ViewerFrame } from "../components/media";
import { ProjectCards } from "../components/Projects";
import { Portrait } from "../components/PromptInput";
import { cx, Empty, Failure, Loading, More, Picture, Segmented } from "../components/ui";
import { go } from "../router";
import { useBase, useMedia, type Query } from "../store";

let opened = ""; // l'espace que le serveur garde ouvert pour cette page
const shut = (uid: string) => call("DELETE", `accounts/${uid}/space`);
/** La page est quittée sans « Quitter » : fermer quand même. En cas d'échec, le serveur ferme au bout des 15 minutes. */
export function closeSpace(uid: string) { if (opened === uid) { opened = ""; shut(uid).catch(() => {}); } }

type Tab = "creations" | "imports" | "projects" | "characters";
const TABS: { id: Tab; label: string }[] = [{ id: "projects", label: "Projets" }, { id: "creations", label: "Créations" }, { id: "imports", label: "Imports" }, { id: "characters", label: "Personnages" }];

export function SpacePage({ uid, admin }: { uid: string; admin: string }) {
  const { notify } = useBase();
  const [view, setView] = useState<SpaceView>();
  const [ends, setEnds] = useState(0);
  const [closed, setClosed] = useState(""); // pourquoi rien n'est montré
  const [problem, setProblem] = useState("");
  const [asking, setAsking] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const name = useRef("ce compte");
  const serial = useRef(0);
  const close = useCallback((why: string) => { serial.current++; opened = ""; setView(undefined); setClosed(why); }, []);
  const load = useCallback(async () => {
    const mine = ++serial.current;
    setProblem("");
    try {
      const now = await call<SpaceView>("GET", `spaces/${uid}`);
      if (mine !== serial.current) return;
      name.current = now.username;
      opened = uid;
      setView(now); setEnds(Date.now() + (now.left ?? 0) * 1000); setClosed("");
    } catch (error) {
      if (mine !== serial.current) return;
      const { status, message } = error as ApiError;
      if (status === 403 || status === 404) close(status === 403 ? `${message} Ton mot de passe l'ouvre pour 15 minutes.` : message); else setProblem(message);
    }
  }, [uid, close]);
  const over = useCallback(() => close("Les 15 minutes sont passées."), [close]);
  useEffect(() => {
    load();
    // Fermé ailleurs, ou serveur redémarré : relu chaque minute, au retour sur la page et après une reconnexion.
    const back = () => { if (document.visibilityState === "visible" && opened) load(); };
    const timer = setInterval(back, 60_000);
    events.addEventListener("verified", load);
    document.addEventListener("visibilitychange", back);
    return () => { serial.current++; clearInterval(timer); events.removeEventListener("verified", load); document.removeEventListener("visibilitychange", back); };
  }, [load]);
  const quit = async () => {
    setLeaving(true);
    try { await shut(uid); } catch (error) {
      const { status, message } = error as ApiError;
      if (status !== 403 && status !== 404) { setLeaving(false); return notify(`L'espace est encore ouvert. ${message}`, true); }
    }
    opened = "";
    go("/administration");
  };

  if (closed) return <main className="alone"><div className="state"><LockKeyhole size={28} aria-hidden /><h1>Espace fermé</h1><p role="status">{closed}</p>
    <div className="state-actions"><button type="button" className="button" onClick={() => go("/administration")}>Revenir à Administration</button>
      <button type="button" className="button primary" onClick={() => setAsking(true)}>Rouvrir</button></div></div>
    {asking && <VisitDialog uid={uid} name={name.current} admin={admin} onClose={() => setAsking(false)} done={async () => { await load(); setAsking(false); }}
      gone={() => { setAsking(false); setClosed("Ce compte n'existe plus."); }} />}</main>;
  if (!view) return <main className="alone">{problem ? <Failure text={problem} retry={load} /> : <LoaderCircle size={24} className="spin" role="status" aria-label="Chargement" />}</main>;
  const band = <div className="space-band" role="region" aria-label="Lecture seule"><Eye size={17} aria-hidden /><p>Tu regardes l'espace de <b>{view.username}</b>, lecture seule</p>
    <Remaining ends={ends} over={over} /><button type="button" className="button small" disabled={leaving} onClick={quit}>Quitter</button></div>;
  return <div className="space-page">{band}<Content view={view} band={band} stale={load} /></div>;
}

function Remaining({ ends, over }: { ends: number; over: () => void }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 500); return () => clearInterval(timer); }, []);
  const left = Math.max(0, Math.ceil((ends - now) / 1000)), done = now >= ends;
  useEffect(() => { if (done) over(); }, [done, over]);
  return <><span role="timer" aria-label="Temps restant" className={cx("space-left", left <= 60 && "late")}><Timer size={14} aria-hidden />{Math.floor(left / 60)}:{String(left % 60).padStart(2, "0")}</span>
    <span className="sr-only" role="status">{left <= 60 && "L'espace se ferme dans une minute."}</span></>;
}

function Content({ view, band, stale }: { view: SpaceView; band: ReactNode; stale: () => void }) {
  const [tab, setTab] = useState<Tab>("projects");
  const [inside, setInside] = useState<string>();
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());
  const like = (text: string) => text.toLowerCase().includes(q.toLowerCase());
  const folder = tab === "projects" ? view.projects.find((p) => p.id === inside) : undefined;
  const projects = view.projects.filter((p) => like(p.name)), characters = view.characters.filter((c) => like(`${c.name} ${c.description}`));
  const none = <Empty icon={Search} title="Aucun résultat" text="Essaie un autre mot." />;
  return <main className="resources">
    <h1>Espace de {view.username}</h1>
    <p className="space-facts muted">{many(view.projects.length, "projet")} · {many(view.characters.length, "personnage")} · {weight(view.used_bytes)}</p>
    <div className="feed-top">
      <Segmented<Tab> label="Espace" value={tab} options={TABS} onChange={(t) => { setTab(t); setInside(undefined); }} />
      <label className="search"><input type="search" placeholder="Rechercher" aria-label="Rechercher" value={search} onChange={(e) => setSearch(e.target.value)} /><Search size={16} aria-hidden /></label>
    </div>
    {folder && <div className="folder"><button type="button" className="icon-button" aria-label="Tous les projets" title="Tous les projets" onClick={() => setInside(undefined)}><ChevronLeft size={18} /></button><h2>{folder.name}</h2></div>}
    {tab === "characters" ? !view.characters.length ? <Empty icon={Users} title="Aucun personnage" /> : !characters.length ? none
      : <div className="characters">{characters.map((c) => <article key={c.id} className="character read"><Portrait character={c} space={view.uid} /><span><b>{c.name}</b><small>{c.description}</small></span></article>)}</div>
      : tab === "projects" && !folder ? projects.length ? <ProjectCards projects={projects} space={view.uid} open={setInside} /> : view.projects.length ? none : <Empty icon={Images} title="Aucun projet" />
        : <Grid key={tab + inside} view={view} band={band} stale={stale} q={q} query={folder ? { project: folder.id } : { origin: tab === "imports" ? "import" : "creation" }}
          empty={folder ? <Empty icon={Images} title="Ce projet est vide" /> : tab === "imports" ? <Empty icon={Upload} title="Aucun import" /> : <Empty icon={WandSparkles} title="Aucune création" />} />}
  </main>;
}

function Grid({ view, band, stale, q, query, empty }: { view: SpaceView; band: ReactNode; stale: () => void; q: string; query: Query; empty: ReactNode }) {
  const list = useMedia({ ...query, q }, view.uid);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => { if (list.error) stale(); }, [list.error, stale]); // fermé entre-temps ? la page le dit à la place
  if (list.error) return <Failure text={list.error} retry={list.reload} />;
  if (list.loading) return <Loading />;
  if (!list.items.length) return q ? <Empty icon={Search} title="Aucun résultat" text="Essaie un autre mot." /> : empty;
  return <><div className="grid contain">{list.items.map((m) => <article key={m.id} className={cx("tile", m.height > m.width && "tall")}>
    {m.status !== "done" ? <div className={cx("pending", m.status === "failed" && "failed")}>{m.status === "failed" ? <><TriangleAlert size={20} aria-hidden /><p>{m.error ?? "En échec"}</p></> : <b>Pas encore terminée</b>}</div>
      : <button type="button" className="tile-open" aria-label={`Agrandir : ${titleOf(m)}`} onClick={() => setOpen(m.id)}>
        <Picture src={thumbUrl(m.id, view.uid)} alt={titleOf(m)} loading="lazy" width={m.width} height={m.height} /></button>}</article>)}</div>
    <More next={list.next} more={list.more} />
    {open && <ViewerFrame list={list} id={open} setId={setOpen} space={view.uid} band={band}>{(m) =>
      <Facts m={m} full text={plain(m.prompt) || m.title} model={m.model} project={view.projects.find((p) => p.id === m.project)?.name} />}</ViewerFrame>}</>;
}
