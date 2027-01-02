import { LoaderCircle } from "lucide-react";
import { StrictMode, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { call, emit, events, type ApiError, type Session } from "./api";
import { CleanupNotice } from "./components/Cleanup";
import { Sidebar } from "./components/Sidebar";
import { CertificateNotice, Failure, Messages } from "./components/ui";
import { Canvas } from "./lots/Canvas";
import { DiskNotice, DiskProvider } from "./disk";
import { FilmsProvider } from "./films";
import { Account } from "./pages/Account";
import { Administration } from "./pages/Administration";
import { Upscale, UpscalePage } from "./pages/Upscale";
import { FilmPage } from "./pages/Film";
import { Films } from "./pages/Films";
import { Generate } from "./pages/Generate";
import { Home } from "./pages/Home";
import { Login, LoginOver } from "./pages/Login";
import { VoicePage } from "./pages/Voice";
import { Voices } from "./pages/Voices";
import { Resources } from "./pages/Resources";
import { closeSpace, SpacePage } from "./pages/Space";
import { FirstPassword } from "./pages/FirstPassword";
import { usePath } from "./router";
import { forget, forgetTab, isGone, keepOwner, owner, QuietProvider, StoreProvider, useStore } from "./store";
import { dropUploads } from "./uploads";
import "./styles/variables.css";
import "./styles/app.css";

const TITLES: Record<string, string> = { "/generer": "Générer", "/films": "Films", "/agrandir": "Agrandir", "/voix": "Voix", "/canvas": "Canvas", "/ressources": "Ressources", "/compte": "Compte", "/administration": "Administration" };

const Wait = () => <LoaderCircle size={24} className="spin" role="status" aria-label="Chargement" />;

/** Les adresses d'un utilisateur : toutes celles-ci dès qu'il peut créer, les deux dernières avant. */
const USER_PATHS = ["/", "/generer", "/films", "/agrandir", "/ressources", "/compte"];

/** L'app ouverte. L'arbre reste le même quand la création s'ouvre en direct : rien de saisi n'est perdu. */
function Inside({ username }: { username: string }) {
  const { admin, canRender, notify } = useStore();
  const path = usePath();
  const allowed = admin || (canRender ? USER_PATHS.includes(path) || path.startsWith("/films/") || path.startsWith("/agrandir/") : USER_PATHS.slice(-2).includes(path));
  useEffect(() => {
    if (!allowed) { history.replaceState(null, "", canRender ? "/" : "/ressources"); dispatchEvent(new PopStateEvent("popstate")); }
  }, [allowed, canRender]);
  const before = useRef(canRender);
  useEffect(() => {
    if (canRender && !before.current) notify("La création est ouverte pour ton compte : Générer et Films sont dans la barre.");
    before.current = canRender;
  }, [canRender, notify]);
  const page = path === "/compte" ? <Account /> : path === "/administration" && admin ? <Administration username={username} /> : path === "/ressources" || !canRender ? <Resources /> : path === "/films" ? <Films /> : path.startsWith("/films/") ? <FilmPage key={path} id={path.slice(7)} />
    : path === "/agrandir" ? <Upscale /> : path.startsWith("/agrandir/") ? <UpscalePage key={path} id={path.slice(10)} />
    : admin && path === "/voix" ? <Voices /> : admin && path.startsWith("/voix/") ? <VoicePage key={path} id={path.slice(6)} />
    : path === "/generer" ? <Generate /> : path === "/canvas" && admin ? <Canvas /> : <Home />;
  return <FilmsProvider><DiskProvider><div className="app"><Sidebar />{admin && <CertificateNotice />}{admin && <CleanupNotice />}<DiskNotice />{page}<Messages /></div></DiskProvider></FilmsProvider>;
}

function App() {
  const [session, setSession] = useState<Session | null>(); // undefined : pas encore su ; null : personne
  const [lapsed, setLapsed] = useState(false); // session finie pendant que l'app est ouverte
  const [gone, setGone] = useState(false); // déconnexion : la page se recharge
  const [problem, setProblem] = useState("");
  const known = useRef<Session | null>(null);
  const checking = useRef<Promise<boolean>>(null);
  const path = usePath();

  /** Déconnexion, ou autre compte : l'app se ferme puis la page se recharge, pour que rien du compte précédent ne reste en mémoire. */
  const leave = useCallback(() => {
    known.current = null;
    dropUploads(); // sinon le navigateur demanderait de rester
    setGone(true);
    location.replace("/");
  }, []);
  const check = useCallback(() => checking.current ??= (async () => {
    try {
      const now = await call<Session>("GET", "session", undefined, 15_000);
      if (!now.uid) throw new Error("Le serveur et la page n'ont pas la même version. Redémarre le service, puis recharge la page."); // sans uid, deux comptes seraient confondus
      keepOwner(now);
      if (known.current && known.current.uid !== now.uid) { leave(); return true; }
      known.current = now;
      if (location.pathname === "/connexion") history.replaceState(null, "", "/");
      setSession(now); setLapsed(false); setProblem("");
      emit("verified");
      return true;
    } catch (error) {
      const { status, message } = error as ApiError;
      if (status !== 401) { setProblem(message); throw error; }
      setProblem("");
      // Par-dessus l'app, qui garde ce qui est écrit. L'écran de première connexion n'a rien à garder.
      if (known.current && !known.current.must_change_password) setLapsed(true); else { known.current = null; setSession(null); }
      return false;
    } finally { checking.current = null; }
  })(), [leave]);
  const signedOut = useCallback(() => { forget(); leave(); }, [leave]);
  const entered = useCallback(async () => {
    await checking.current?.catch(() => {}); // une vérification partie avant la connexion répondrait « personne »
    if (!await check()) throw new Error("Le navigateur a refusé le cookie de connexion. Autorise les cookies pour cette adresse.");
  }, [check]);
  const retry = useCallback(() => { check().catch(() => {}); }, [check]);

  useEffect(() => {
    retry();
    const other = (e: StorageEvent) => { if (known.current && isGone(e, known.current.uid)) { forgetTab(); leave(); } };
    events.addEventListener("signed-out", retry);
    addEventListener("storage", other);
    return () => { events.removeEventListener("signed-out", retry); removeEventListener("storage", other); };
  }, [retry, leave]);
  const out = session === null || lapsed;
  const choosing = !!session?.must_change_password;
  useEffect(() => { // reconnecté, ou mot de passe choisi, dans un autre onglet
    if (!out && !choosing) return;
    addEventListener("focus", retry);
    return () => removeEventListener("focus", retry);
  }, [out, choosing, retry]);
  const user = !!session && !choosing && !session.admin;
  const visited = path.startsWith("/espace/") ? path.slice(8) : "";
  useEffect(() => { if (visited) return () => closeSpace(visited); }, [visited]); // « Précédent » ferme l'espace, comme « Quitter »
  useEffect(() => {
    const title = path.startsWith("/espace/") ? "Espace d'un compte" : TITLES[path.startsWith("/films/") ? "/films" : path.startsWith("/voix/") ? "/voix" : path.startsWith("/agrandir/") ? "/agrandir" : path];
    document.title = title && session && !choosing && !lapsed ? `${title} · AnimeForge` : "AnimeForge";
  }, [path, session, user, choosing, lapsed]);

  if (gone) return <main className="alone"><Wait /></main>;
  if (session === undefined) return <main className="alone">{problem ? <Failure text={problem} retry={retry} /> : <Wait />}</main>;
  if (!session) return <Login ended={!!owner()} username={owner() ?? ""} onDone={entered} />;
  if (choosing) return <FirstPassword username={session.username} onDone={entered} onSignedOut={signedOut} />;
  const over = lapsed && <LoginOver username={session.username} remember={session.remember} note="Reconnecte-toi : tout est resté en place." onDone={entered} />;
  if (visited && !user) return <>
    <QuietProvider lapsed={lapsed} onSignedOut={signedOut}><SpacePage key={visited} uid={visited} admin={session.username} /><Messages /></QuietProvider>
    {over}
  </>;
  return <>
    <StoreProvider session={session} lapsed={lapsed} onSignedOut={signedOut} loading={<main className="alone"><Wait /></main>}
      failed={(text, again) => <main className="alone"><Failure text={text} retry={again} /></main>}>
      <Inside username={session.username} />
    </StoreProvider>
    {over}
  </>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
