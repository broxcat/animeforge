import { useState } from "react";
import { call, thumbUrl, titleOf, type Character } from "../api";
import { useMedia, useStore } from "../store";
import { Dialog } from "./ui";

export function CharacterDialog({ initial, onClose }: { initial: Partial<Character>; onClose: () => void }) {
  const { attempt } = useStore();
  const [name, setName] = useState(initial.name ?? "");
  const [description, setDescription] = useState(initial.description ?? "");
  const [portrait, setPortrait] = useState(initial.portrait ?? null);
  const images = useMedia({ status: "done", limit: 24 });
  const choices = images.items.map((m) => ({ id: m.id, title: titleOf(m) }));
  if (portrait && !choices.some((c) => c.id === portrait)) choices.unshift({ id: portrait, title: "Portrait actuel" });
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const body = { name: name.trim(), description: description.trim(), portrait };
    if (await attempt(() => initial.id ? call("PUT", `characters/${initial.id}`, body) : call("POST", "characters", body))) onClose();
  };
  return <Dialog wide title={initial.id ? "Modifier le personnage" : "Nouveau personnage"} onClose={onClose}>
    <form onSubmit={save}>
      <label className="field">Nom<input value={name} data-autofocus required maxLength={80} pattern="[^\[\]]+" title="Sans crochets" onChange={(e) => setName(e.target.value)} /></label>
      <label className="field">Description, en anglais
        <textarea value={description} required maxLength={1000} rows={4} onChange={(e) => setDescription(e.target.value)}
          placeholder="a 17 year old girl with short midnight blue hair, amber eyes, a long red scarf" />
        <small>Ce texte remplace @{name.trim() || "nom"} dans chaque création, toujours mot pour mot.</small></label>
      {choices.length > 0 && <fieldset className="portraits"><legend>Portrait, pour le reconnaître dans les listes</legend>
        <div>{choices.map((c) => <button key={c.id} type="button" aria-pressed={c.id === portrait} title={c.title} aria-label={c.title}
          onClick={() => setPortrait(c.id === portrait ? null : c.id)}><img src={thumbUrl(c.id)} alt="" loading="lazy" /></button>)}</div></fieldset>}
      <footer><button type="button" className="button" onClick={onClose}>Annuler</button>
        <button className="button primary" disabled={!name.trim() || !description.trim()}>Enregistrer</button></footer>
    </form>
  </Dialog>;
}
