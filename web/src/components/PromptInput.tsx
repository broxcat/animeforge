/** Zone de texte où @ insère un personnage, montré par une étiquette avec miniature. */
import { ImageOff, UserPlus } from "lucide-react";
import { useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, type Ref } from "react";
import { createPortal } from "react-dom";
import { MENTION, thumbUrl, titleOf, type Character } from "../api";
import { go } from "../router";
import { useMedia, useStore } from "../store";
import { cx, Soon } from "./ui";

function chip(id: string, name: string, characters: Character[]) {
  const known = characters.find((c) => c.id === id);
  const node = document.createElement("span");
  node.className = known ? "chip" : "chip missing";
  node.contentEditable = "false";
  node.dataset.id = id;
  node.dataset.name = known?.name ?? name;
  node.title = known?.description ?? "Ce personnage n'existe plus";
  if (known?.portrait) {
    const img = document.createElement("img");
    img.src = thumbUrl(known.portrait);
    img.alt = "";
    node.append(img);
  } else {
    const letter = document.createElement("i");
    letter.textContent = (known?.name ?? name).slice(0, 1).toUpperCase();
    node.append(letter);
  }
  node.append(node.dataset.name);
  return node;
}

function draw(root: HTMLElement, text: string, characters: Character[]) {
  const parts: Node[] = [];
  let at = 0;
  for (const match of text.matchAll(MENTION)) {
    if (match.index > at) parts.push(document.createTextNode(text.slice(at, match.index)));
    parts.push(chip(match[2], match[1], characters));
    at = match.index + match[0].length;
  }
  if (at < text.length) parts.push(document.createTextNode(text.slice(at)));
  root.replaceChildren(...parts);
}

function read(root: Node): string {
  let text = "";
  for (const node of root.childNodes) {
    if (node instanceof HTMLElement) {
      if (node.dataset.id) text += `@[${node.dataset.name}](perso:${node.dataset.id})`;
      else if (node.tagName === "BR") text += node.nextSibling ? "\n" : "";
      else text += (text && !text.endsWith("\n") ? "\n" : "") + read(node);
    } else text += node.nodeValue?.replaceAll("\u00a0", " ") ?? "";
  }
  return text;
}

export function PromptText({ text }: { text: string }) {
  const { characters } = useStore();
  const ref = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => draw(ref.current!, text, characters), [text, characters]);
  return <span ref={ref} className="prompt-text" />;
}

/** Place du curseur, comptée dans le texte. */
function caretIn(root: HTMLElement) {
  const selection = getSelection();
  if (!selection?.focusNode || !root.contains(selection.focusNode)) return null;
  const range = document.createRange();
  range.setStart(root, 0);
  range.setEnd(selection.focusNode, selection.focusOffset);
  return read(range.cloneContents()).length;
}
function placeCaret(root: HTMLElement, at: number) {
  for (const node of root.childNodes) {
    const size = node instanceof HTMLElement ? `@[${node.dataset.name}](perso:${node.dataset.id})`.length : node.nodeValue!.length;
    if (node instanceof Text && at <= size) return getSelection()?.collapse(node, at);
    if (at <= 0) return getSelection()?.collapse(root, [...root.childNodes].indexOf(node));
    at -= size;
  }
}

export interface PromptHandle { focus: (at?: number) => void; caret: () => number | null }
export function PromptInput({ value, onChange, onSubmit, placeholder, handle, references }: {
  value: string; onChange: (text: string) => void; onSubmit: () => void; placeholder: string; handle?: Ref<PromptHandle>; references: boolean;
}) {
  const { characters } = useStore();
  const root = useRef<HTMLDivElement>(null);
  const shown = useRef<string | null>(null);
  const drawnWith = useRef(characters);
  const [mention, setMention] = useState<{ query: string; range: Range; x: number; y: number } | null>(null);
  const [active, setActive] = useState(0);

  useLayoutEffect(() => {
    if (shown.current !== value || drawnWith.current !== characters) {
      const node = root.current!, at = document.activeElement === node ? caretIn(node) : null;
      draw(node, value, characters);
      if (at !== null) placeCaret(node, at);
      shown.current = value;
      drawnWith.current = characters;
    }
  }, [value, characters]);
  const focus = useCallback((at?: number) => {
    const node = root.current!;
    node.focus({ preventScroll: true });
    getSelection()?.selectAllChildren(node);
    getSelection()?.collapseToEnd();
    if (at !== undefined) placeCaret(node, at);
  }, []);
  useImperativeHandle(handle, () => ({ focus, caret: () => caretIn(root.current!) }), [focus]);

  const found = mention ? characters.filter((c) => c.name.toLowerCase().includes(mention.query.toLowerCase())).slice(0, 6) : [];

  const look = () => {
    const selection = getSelection();
    const node = selection?.anchorNode;
    if (!selection?.isCollapsed || !(node instanceof Text) || !root.current!.contains(node)) return setMention(null);
    const match = /(?:^|[\s,.;:(])@([\p{L}\p{N}_-]{0,30})$/u.exec(node.data.slice(0, selection.anchorOffset));
    if (!match) return setMention(null);
    const range = document.createRange();
    range.setStart(node, selection.anchorOffset - match[1].length - 1);
    range.setEnd(node, selection.anchorOffset);
    const box = range.getBoundingClientRect();
    setMention((m) => { if (m?.query !== match[1]) setActive(0); return { query: match[1], range, x: box.left, y: box.bottom }; });
  };
  const changed = () => {
    const text = read(root.current!);
    if (!text.trim() && !root.current!.querySelector(".chip")) root.current!.replaceChildren(...(text ? [document.createTextNode(text)] : []));
    shown.current = text;
    onChange(text);
    look();
  };
  const insert = (character: Character) => {
    const { range } = mention!;
    range.deleteContents();
    const space = document.createTextNode(" ");
    range.insertNode(space);
    range.insertNode(chip(character.id, character.name, characters));
    root.current!.focus({ preventScroll: true });
    getSelection()?.collapse(space, 1);
    setMention(null);
    changed();
  };

  return <>
    <div ref={root} className="prompt-input" contentEditable="plaintext-only" suppressContentEditableWarning role="textbox"
      aria-multiline="true" aria-label="Description de l'image" data-placeholder={placeholder} data-empty={value === "" || undefined}
      spellCheck={false} onInput={changed} onClick={look} onBlur={() => setMention(null)}
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); return onSubmit(); }
        if (!mention) return;
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setMention(null); }
        else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && found.length) {
          e.preventDefault();
          setActive((active + (e.key === "ArrowDown" ? 1 : -1) + found.length) % found.length);
        } else if ((e.key === "Enter" || e.key === "Tab") && found[active]) { e.preventDefault(); insert(found[active]); }
      }} />
    {mention && createPortal(<MentionList {...mention} found={found} active={active} insert={insert} none={!characters.length} references={references} />, document.body)}
  </>;
}

function MentionList({ x, y, found, active, insert, none, references }: {
  x: number; y: number; found: Character[]; active: number; insert: (c: Character) => void; none: boolean; references: boolean;
}) {
  const images = useMedia({ status: "done", limit: 4 });
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const p = ref.current!;
    p.style.left = `${Math.max(8, Math.min(x, innerWidth - p.offsetWidth - 8))}px`;
    p.style.top = `${y + p.offsetHeight + 14 > innerHeight ? y - p.offsetHeight - 28 : y + 6}px`;
  });
  // onMouseDown : garder le curseur dans le texte.
  return <div ref={ref} className="popover mentions" role="listbox" aria-label="Références" onMouseDown={(e) => e.preventDefault()}>
    <h3>Personnages</h3>
    {found.map((c, i) => <button key={c.id} type="button" role="option" aria-selected={i === active} className={cx("menu-item", i === active && "active")} onClick={() => insert(c)}>
      <Portrait character={c} /><span className="menu-text">{c.name}<small>{c.description}</small></span></button>)}
    {!found.length && <p className="muted">{none ? "Aucun personnage pour l'instant." : "Aucun personnage à ce nom."}</p>}
    <button type="button" className="menu-item" onClick={() => { sessionStorage.setItem("animeforge.tab", "characters"); go("/ressources"); }}>
      <UserPlus size={16} aria-hidden /><span className="menu-text">Gérer mes personnages</span></button>
    {!references && <>
      <h3>Images <Soon /></h3>
      <p className="muted"><ImageOff size={13} aria-hidden /> Anima ne sait pas partir d'une image.</p>
      <div className="mention-images" aria-hidden>{images.items.map((m) => <img key={m.id} src={thumbUrl(m.id)} alt={titleOf(m)} />)}</div>
    </>}
  </div>;
}

export const Portrait = ({ character, space }: { character: Character; space?: string }) => character.portrait
  ? <img className="portrait" src={thumbUrl(character.portrait, space)} alt="" /> : <i className="portrait" aria-hidden>{character.name.slice(0, 1).toUpperCase()}</i>;
