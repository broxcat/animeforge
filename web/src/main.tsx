import { LoaderCircle } from "lucide-react";
import { StrictMode, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { ApiError, call } from "./api";
import { Sidebar } from "./components/Sidebar";
import { Failure, Messages } from "./components/ui";
import { Canvas } from "./lots/Canvas";
import { Generate } from "./pages/Generate";
import { Home } from "./pages/Home";
import { Login } from "./pages/Login";
import { Resources } from "./pages/Resources";
import { usePath } from "./router";
import { StoreProvider } from "./store";
import "./styles/variables.css";
import "./styles/app.css";

const TITLES: Record<string, string> = { "/generer": "Générer", "/canvas": "Canvas", "/ressources": "Ressources" };

const Wait = () => <LoaderCircle size={24} className="spin" role="status" aria-label="Chargement" />;

function App() {
  const [access, setAccess] = useState<"unknown" | "in" | "out">("unknown");
  const [problem, setProblem] = useState("");
  const path = usePath();
  const check = useCallback(() => {
    setProblem("");
    call("GET", "session").then(() => setAccess("in"), (e: ApiError) => e.status === 401 ? setAccess("out") : setProblem(e.message));
  }, []);
  const signedOut = useCallback(() => setAccess("out"), []);
  useEffect(check, [check]);
  useEffect(() => { document.title = TITLES[path] && access === "in" ? `${TITLES[path]} · AnimeForge` : "AnimeForge"; }, [path, access]);

  if (problem) return <main className="alone"><Failure text={problem} retry={check} /></main>;
  if (access === "unknown") return <main className="alone"><Wait /></main>;
  if (access === "out") return <Login onDone={() => setAccess("in")} />;
  const page = path === "/generer" ? <Generate /> : path === "/ressources" ? <Resources /> : path === "/canvas" ? <Canvas /> : <Home />;
  return <StoreProvider onSignedOut={signedOut} loading={<main className="alone"><Wait /></main>}
    failed={(text, retry) => <main className="alone"><Failure text={text} retry={retry} /></main>}>
    <div className="app"><Sidebar />{page}<Messages /></div>
  </StoreProvider>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
