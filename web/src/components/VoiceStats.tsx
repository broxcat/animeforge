/** Ce que la voix contient déjà. Une seule teinte : la longueur porte la valeur, toujours écrite à côté. */
import { CircleCheck, Lightbulb } from "lucide-react";
import { many, type VoiceDetail, type VoiceStatistics } from "../api";
import { decimal, minutes } from "../voices";
import { cx, Failure } from "./ui";

const share = (value: number, whole: number) => `${whole > 0 ? Math.min(100, value / whole * 100) : 0}%`;

/** Minutes propres sur l'objectif. */
export function Minutes({ value, target, big }: { value: number; target: number; big?: boolean }) {
  return <div className={cx("minutes", big && "big")}><p><b>{decimal(value)}</b> min propres sur {decimal(target)}{value >= target && <span className="reached"><CircleCheck size={13} aria-hidden />Objectif atteint</span>}</p>
    <div className="progress" aria-hidden><i style={{ width: share(value, target) }} /></div></div>;
}

/** Toujours visible, au-dessus des vues. */
export function Summary({ voice, stats }: { voice: VoiceDetail; stats?: VoiceStatistics }) {
  const { count, needed, missing } = voice.references;
  return <section className="card voice-summary" aria-label="Où en est cette voix">
    <Minutes big value={voice.clean_minutes} target={voice.target_minutes} />
    <div><b>{missing ? `${many(count, "passage")} de référence sur ${needed}` : "Reconnaissance automatique active"}</b>
      <small>{missing ? `Encore ${missing} avant que ${voice.name} soit reconnu tout seul. D'ici là, chaque clip te demande qui c'est.` : `Le moteur cherche ${voice.name} tout seul dans les nouveaux clips.`}</small></div>
    {stats?.advice && <p className="advice"><Lightbulb size={16} aria-hidden /><span>{stats.advice}</span></p>}
  </section>;
}

function Bars({ rows, unit }: { rows: { name: string; value: number; whole: number; target?: number }[]; unit: string }) {
  return <table className="bars"><thead className="sr-only"><tr><th>Nom</th><th>Part</th><th>{unit}</th></tr></thead><tbody>
    {rows.map((r) => <tr key={r.name}><th scope="row">{r.name}</th><td aria-hidden><div className="progress"><i style={{ width: share(r.value, r.whole) }} /></div></td>
      <td>{r.target === undefined ? minutes(r.value) : <>{decimal(r.value)} sur {minutes(r.target)}{r.value >= r.target && <CircleCheck size={13} className="good" role="img" aria-label="Objectif atteint" />}</>}</td></tr>)}
  </tbody></table>;
}

export function StatsView({ stats, error, reload }: { stats?: VoiceStatistics; error: string; reload: () => void }) {
  if (!stats) return error ? <Failure text={error} retry={reload} /> : <div className="stats skeleton" role="status" aria-label="Chargement">{[0, 1, 2, 3].map((n) => <i key={n} aria-hidden />)}</div>;
  const { passages: p, discarded: d } = stats;
  const aimed = stats.emotions.filter((e) => e.target !== null), untold = stats.emotions.filter((e) => e.target === null && e.minutes > 0);
  const measured = stats.pitches.filter((x) => x.name !== "non mesurée"), unknown = stats.pitches.find((x) => x.name === "non mesurée" && x.minutes > 0);
  const highest = Math.max(...measured.map((x) => x.minutes), 0);
  const tiles: [string, string, string?][] = [["Retenus", String(p.kept)], ["À écouter", String(p.doubt)], ["Rejetés", String(p.rejected)], ["Réservés au test", String(p.held_for_test), "Mis de côté, jamais dans les listes"]];
  return <>{error && <p className="form-error" role="alert">Ces chiffres ne sont peut-être plus à jour. {error}</p>}<div className="stats">
    <section className="card" aria-labelledby="s-passages"><h2 id="s-passages">Passages</h2><dl className="tiles">{tiles.map(([label, value, note]) => <div key={label}><dt>{label}</dt><dd>{value}</dd>{note && <small>{note}</small>}</div>)}</dl></section>
    <section className="card" aria-labelledby="s-discarded"><h2 id="s-discarded">Parole écartée</h2><dl className="tiles"><div><dt>Rejetée</dt><dd>{minutes(d.rejected_minutes)}</dd><small>Une autre personne, ou un son inutilisable</small></div><div><dt>Trop courte</dt><dd>{minutes(d.too_short_minutes)}</dd><small>Phrases trop brèves pour servir</small></div></dl></section>
    <section className="card" aria-labelledby="s-emotions"><h2 id="s-emotions">Émotions</h2>
      <Bars unit="Minutes sur l'objectif" rows={aimed.map((e) => ({ name: e.name, value: e.minutes, whole: e.target!, target: e.target! }))} />
      {untold.map((e) => <p key={e.name} className="muted small-text">{minutes(e.minutes)} sans émotion indiquée.</p>)}
      <p className="muted small-text">C'est toi qui indiques les émotions, dans Doutes ou Passages : le moteur ne les entend pas.</p></section>
    <section className="card" aria-labelledby="s-pitches"><h2 id="s-pitches">Hauteur de la voix</h2>
      <Bars unit="Minutes" rows={measured.map((x) => ({ name: x.name, value: x.minutes, whole: highest }))} />
      {unknown && <p className="muted small-text">{minutes(unknown.minutes)} dont la hauteur n'a pas pu être mesurée.</p>}
      <p className="muted small-text">Mesurée sur les passages retenus.</p></section>
  </div></>;
}
