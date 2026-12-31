/** Une voix : ses clips, ce qu'il faut écouter, ce qui est retenu, et où elle en est. */
import { ArrowLeft, AudioLines, Ellipsis, LoaderCircle, Pause, Pencil, Trash2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { call, many, type Voice } from "../api";
import { CancelDialog, QueueNotice } from "../components/Queue";
import { ClipsView } from "../components/VoiceClips";
import { DoubtsView, PassagesView } from "../components/VoicePassages";
import { StatsView, Summary } from "../components/VoiceStats";
import { Confirm, Empty, Failure, Menu, NameDialog, Popover, Segmented } from "../components/ui";
import { Elapsed, listen, useFilms } from "../films";
import { go } from "../router";
import { useBelow, useStore } from "../store";
import { dropUploads } from "../uploads";
import { langOf, stopSound, useVoice, useVoices } from "../voices";
import { Private } from "./Voices";

type View = "clips" | "doubts" | "passages" | "stats";

export function VoicePage({ id }: { id: string }) {
  const { attempt, notify } = useStore();
  const { voice, stats, statsError, error, gone, live, reload } = useVoice(id);
  const { shelf } = useVoices();
  const { queue } = useFilms();
  const phone = useBelow(760);
  const [view, setView] = useState<View>("clips");
  const [doing, setDoing] = useState<"rename" | "delete" | "cancel">();
  const close = () => setDoing(undefined);
  useEffect(() => stopSound, []);
  useEffect(() => { stopSound(); }, [view]);
  useEffect(() => listen({ unheard: () => notify("Cet extrait n'est plus disponible. Recharge la voix.", true) }), [notify]);
  const back = <a className="icon-button" href="/voix" aria-label="Revenir aux voix" title="Revenir aux voix" onClick={(e) => { if (e.ctrlKey || e.metaKey) return; e.preventDefault(); go("/voix"); }}><ArrowLeft size={18} /></a>;

  if (gone) return <main className="voices"><Empty icon={AudioLines} title="Cette voix n'existe plus" text="Elle a été supprimée, ou l'adresse est inconnue."><button type="button" className="button" onClick={() => go("/voix")}>Revenir aux voix</button></Empty></main>;
  if (!voice) return <main className="voices">{error ? <Failure text={error} retry={reload} /> : <div className="alone"><LoaderCircle size={24} className="spin" role="status" aria-label="Chargement" /></div>}</main>;
  const questions = voice.clips.filter((c) => c.state === "question").length;
  const held = voice.busy && (queue.error || queue.paused || queue.waiting);
  return <main className="voices">
    <header className="voice-head">{back}<div><h1>{voice.name}</h1><span className="tag">{langOf(voice.lang)}</span><Private />{(live?.step === "review" || live?.step === "drop") && <small className="working">{live.pause ? <Pause size={13} aria-hidden /> : <LoaderCircle size={13} className="spin" aria-hidden />}{live.step === "drop" ? "Un clip supprimé se retire" : "Tes réponses s'enregistrent"}{live.pause ? `. ${live.pause}` : <>, <Elapsed live={live} /></>}</small>}</div>
      {voice.busy && <button type="button" className="button small" aria-label="Annuler les calculs" onClick={() => setDoing("cancel")}><X size={14} aria-hidden /><span>Annuler les calculs</span></button>}
      <Popover className="icon-button" label={`Actions pour ${voice.name}`} button={<Ellipsis size={18} aria-hidden />} width="md">
        {(shut) => <Menu label={`Actions pour ${voice.name}`} close={shut} items={[
          { id: "rename", label: "Renommer", icon: Pencil, run: () => setDoing("rename") },
          { id: "delete", label: "Supprimer la voix", note: voice.busy ? "Annule d'abord ses calculs" : undefined, icon: Trash2, danger: true, run: () => setDoing("delete") }]} />}
      </Popover></header>
    {error && <p className="form-error" role="alert">Cette page n'est peut-être plus à jour. {error}</p>}
    <Summary voice={voice} stats={stats} />
    {held && <QueueNotice resume />}
    <Segmented<View> className="voice-views" label="Vue" value={view} onChange={setView} options={[
      { id: "clips", label: questions ? `Clips (${phone ? questions : many(questions, "question")})` : "Clips" }, { id: "doubts", label: voice.doubts ? `Doutes (${voice.doubts})` : "Doutes" },
      { id: "passages", label: "Passages" }, { id: "stats", label: "Statistiques" }]} />
    {view === "clips" ? <ClipsView voice={voice} shelf={shelf} live={live} reload={reload} held={!!held} />
      : view === "doubts" ? <DoubtsView voice={voice} emotions={shelf?.emotions ?? []} />
        : view === "passages" ? <PassagesView voice={voice} emotions={shelf?.emotions ?? []} /> : <StatsView stats={stats} error={statsError} reload={reload} />}

    {doing === "rename" && <NameDialog title="Renommer la voix" action="Renommer" initial={voice.name} max={60} onClose={close} onSave={async (name) => { const now = await call<Voice>("PATCH", `voices/${id}`, { name }); await reload(); return now; }} />}
    {doing === "cancel" && <CancelDialog entry={{ kind: "voice", name: voice.name, page: true }} onClose={close} onConfirm={() => attempt(async () => { await call("POST", `voices/${id}/cancel`); await reload(); })} />}
    {doing === "delete" && <Confirm title={`Supprimer « ${voice.name} » ?`} action="Supprimer la voix" onClose={close}
      text={`Disparaissent du serveur : ${voice.clips.length ? `${many(voice.clips.length, "clip")} et ${voice.clips.length > 1 ? "leur" : "son"} audio, ` : ""}les passages découpés, tes réponses et émotions, les références et les statistiques. C'est définitif. Les vidéos d'origine, sur ton appareil, ne sont pas touchées.`}
      onConfirm={() => attempt(async () => { await call("DELETE", `voices/${id}`); dropUploads(id); notify(`Voix « ${voice.name} » supprimée.`); go("/voix"); })} />}
  </main>;
}
