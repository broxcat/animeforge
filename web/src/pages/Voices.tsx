/** Voix : la liste, et en créer une. Administrateur seulement. */
import { AudioLines, HardDrive, Lock, Plus, Search } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { call, many, weight, type ApiError, type Lang, type Voice } from "../api";
import { Minutes } from "../components/VoiceStats";
import { cx, Dialog, Empty, Failure, Loading, Segmented } from "../components/ui";
import { go } from "../router";
import { pending, useUploads } from "../uploads";
import { LANGS, langOf, useVoices } from "../voices";

export const Private = () => <span className="tag"><Lock size={12} aria-hidden />Usage privé</span>;

export function Voices() {
  const { shelf, error, reload } = useVoices();
  const [creating, setCreating] = useState(false);
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim().toLowerCase());
  const voices = shelf?.voices ?? [], found = voices.filter((v) => `${v.name} ${langOf(v.lang)}`.toLowerCase().includes(q));
  const add = <button type="button" className="button primary" onClick={() => setCreating(true)}><Plus size={16} aria-hidden />Nouvelle voix</button>;
  return <main className="voices">
    <header className="voices-head"><div><h1>Voix <Private /></h1><p className="muted">La voix d'un personnage, apprise à partir de tes clips. Rien ne sort de cette machine.</p></div>{voices.length > 0 && add}</header>
    {error && shelf && <p className="form-error" role="alert">La liste n'est peut-être plus à jour. {error}</p>}
    {!shelf ? error ? <Failure text={error} retry={reload} /> : <Loading className="film-grid" />
      : !voices.length ? <Empty icon={AudioLines} title="Aucune voix pour l'instant" text="Crée la voix d'un personnage, puis dépose des extraits vidéo où il parle. L'outil sépare la voix du fond, découpe les phrases, et te demande laquelle est la sienne.">{add}</Empty>
        : <><div className="feed-top"><label className="search"><input type="search" placeholder="Rechercher" aria-label="Rechercher une voix" value={search} onChange={(e) => setSearch(e.target.value)} /><Search size={16} aria-hidden /></label>
          <p className={cx("room", !shelf.disk.available_bytes && "warn")}><HardDrive size={14} aria-hidden />{shelf.disk.available_bytes ? `${weight(shelf.disk.available_bytes)} disponibles pour les dépôts` : "Plus de place pour un dépôt"}</p></div>
          {found.length ? <div className="voice-grid">{found.map((v) => <Card key={v.id} voice={v} />)}</div> : <Empty icon={Search} title="Aucun résultat" text="Aucune voix ne porte ce nom." />}</>}
    {creating && <NewVoice onClose={() => setCreating(false)} />}
  </main>;
}

function Card({ voice: v }: { voice: Voice }) {
  const sending = useUploads().filter((u) => u.voice === v.id && pending(u)).length;
  const asks = [v.clips.question > 0 && many(v.clips.question, "question"), v.doubts > 0 && `${many(v.doubts, "passage")} à écouter`].filter(Boolean).join(" · ");
  const work = [v.clips.running + v.clips.waiting > 0 && `${many(v.clips.running + v.clips.waiting, "clip")} en calcul`, sending > 0 && `${many(sending, "envoi")} en cours`, v.clips.failed > 0 && `${many(v.clips.failed, "clip")} en échec`].filter(Boolean).join(" · ");
  return <a className="voice-card" href={`/voix/${v.id}`} onClick={(e) => { if (e.ctrlKey || e.metaKey) return; e.preventDefault(); go(`/voix/${v.id}`); }}>
    <header><i className="portrait" aria-hidden><AudioLines size={16} /></i><div><b title={v.name}>{v.name}</b><small>{langOf(v.lang)} · {many(v.clips.total, "clip")}</small></div></header>
    <Minutes value={v.clean_minutes} target={v.target_minutes} />
    <div className="voice-news">{asks ? <span><i className="you-dot" aria-hidden />{asks}</span> : <span className="muted">Rien n'attend ta réponse</span>}{work && <small>{work}</small>}</div>
  </a>;
}

function NewVoice({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState("");
  const [lang, setLang] = useState<Lang>("jpn");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const create = async () => {
    setBusy(true); setProblem("");
    try { const v = await call<Voice>("POST", "voices", { name: name.trim(), lang }); onClose(); go(`/voix/${v.id}`); }
    catch (e) { setProblem((e as ApiError).message); setBusy(false); }
  };
  return <Dialog title="Nouvelle voix" firm onClose={onClose}>
    <form onSubmit={(e) => { e.preventDefault(); if (!busy && name.trim()) create(); }}>
      <label className="field">Nom du personnage
        <input value={name} data-autofocus maxLength={60} autoComplete="off" aria-invalid={!!problem || undefined} aria-describedby="voice-problem" onChange={(e) => { setName(e.target.value); setProblem(""); }} />
        <span className="form-error" id="voice-problem" role="alert">{problem}</span></label>
      <div className="field"><span>Langue des clips</span><Segmented<Lang> label="Langue des clips" value={lang} options={LANGS} onChange={(l) => { setLang(l); setProblem(""); }} />
        <small>Elle ne change plus ensuite. Pour la VO et la VF d'un même personnage, crée deux voix.</small></div>
      <footer><button type="button" className="button" onClick={onClose}>Annuler</button><button className="button primary" disabled={busy || !name.trim()}>Créer la voix</button></footer>
    </form></Dialog>;
}
