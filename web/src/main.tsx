import { LoaderCircle } from "lucide-react";
import { StrictMode, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { call, emit, events, type ApiError, type Session } from "./api";
import { CleanupNotice } from "./components/Cleanup";
import { Sidebar } from "./components/Sidebar";
import { CertificateNotice, Failure, Messages } from "./components/ui";
import { Canvas } from "./lots/Canvas";
import { FilmsProvider } from "./films";
import { Account } from "./pages/Account";
import { FilmPage } from "./pages/Film";
import { Films } from "./pages/Films";
import { Generate } from "./pages/Generate";
import { Home } from "./pages/Home";
import { Login, LoginOver } from "./pages/Login";
import { Resources } from "./pages/Resources";
import { usePath } from "./router";
import { forgetDrafts, isSignOut, keepOwner, owner, StoreProvider } from "./store";
import "./styles/variables.css";
import "./styles/app.css";

const TITLES: Record<string, string> = { "/generer": "Générer", "/films": "Films", "/canvas": "Canvas", "/ressources": "Ressources", "/compte": "Compte" };

const Wait = () => <LoaderCircle size={24} className="spin" role="status" aria-label="Chargement" />;

function App() {
  const [session, setSession] = useState<Session | null>(); // undefined : pas encore su ; null : personne
  const [lapsed, setLapsed] = useState(false); // session finie pendant que l'app est ouverte
  const [round, setRound] = useState(0); // un autre compte repart d'une app neuve
  const [problem, setProblem] = useState("");
  const known = useRef<Session | null>(null);
  const checking = useRef<Promise<boolean>>(null);
  const path = usePath();

  const check = useCallback(() => checking.current ??= (async () => {
    try {
      const now = await call<Session>("GET", "session", undefined, 15_000);
      keepOwner(now.username);
      if (known.current && known.current.username !== now.username) setRound((n) => n + 1);
      known.current = now;
      if (location.pathname === "/connexion") history.replaceState(null, "", "/");
      setSession(now); setLapsed(false); setProblem("");
      emit("verified");
      return true;
    } catch (error) {
      const { status, message } = error as ApiError;
      if (status !== 401) { setProblem(message); throw error; }
      setProblem("");
      if (known.current) setLapsed(true); else setSession(null);
      return false;
    } finally { checking.current = null; }
  })(), []);
  const leave = useCallback(() => {
    known.current = null;
    history.replaceState(null, "", "/");
    setSession(null); setLapsed(false);
  }, []);
  const signedOut = useCallback(() => { forgetDrafts(); leave(); }, [leave]);
  const entered = useCallback(async () => {
    await checking.current?.catch(() => {}); // une vérification partie avant la connexion répondrait « personne »
    if (!await check()) throw new Error("Le navigateur a refusé le cookie de connexion. Autorise les cookies pour cette adresse.");
  }, [check]);
  const retry = useCallback(() => { check().catch(() => {}); }, [check]);

  useEffect(() => {
    retry();
    const other = (e: StorageEvent) => { if (isSignOut(e) && known.current) leave(); };
    events.addEventListener("signed-out", retry);
    addEventListener("storage", other);
    return () => { events.removeEventListener("signed-out", retry); removeEventListener("storage", other); };
  }, [retry, leave]);
  const out = session === null || lapsed;
  useEffect(() => { // reconnecté dans un autre onglet
    if (!out) return;
    addEventListener("focus", retry);
    return () => removeEventListener("focus", retry);
  }, [out, retry]);
  useEffect(() => { const title = TITLES[path.startsWith("/films/") ? "/films" : path]; document.title = title && session && !lapsed ? `${title} · AnimeForge` : "AnimeForge"; }, [path, session, lapsed]);

  if (session === undefined) return <main className="alone">{problem ? <Failure text={problem} retry={retry} /> : <Wait />}</main>;
  if (!session) return <Login ended={!!owner()} username={owner() ?? ""} onDone={entered} />;
  const page = path === "/films" ? <Films /> : path.startsWith("/films/") ? <FilmPage key={path} id={path.slice(7)} /> : path === "/generer" ? <Generate /> : path === "/ressources" ? <Resources /> : path === "/canvas" ? <Canvas /> : path === "/compte" ? <Account /> : <Home />;
  return <>
    <StoreProvider key={round} lapsed={lapsed} onSignedOut={signedOut} loading={<main className="alone"><Wait /></main>}
      failed={(text, again) => <main className="alone"><Failure text={text} retry={again} /></main>}>
      <FilmsProvider><div className="app"><Sidebar /><CertificateNotice /><CleanupNotice />{page}<Messages /></div></FilmsProvider>
    </StoreProvider>
    {lapsed && <LoginOver username={session.username} remember={session.remember} note="Reconnecte-toi : tout est resté en place." onDone={entered} />}
  </>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
