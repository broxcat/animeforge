/** Briques communes : panneau flottant, menu, boîte de dialogue, états, messages. */
import { ShieldAlert, TriangleAlert, WifiOff, X, type LucideIcon } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type FocusEvent, type ImgHTMLAttributes, type ReactNode, type RefObject } from "react";
import { createPortal, flushSync } from "react-dom";
import { emit, events } from "../api";
import { go, usePath } from "../router";
import { useBase, useStore } from "../store";

export const cx = (...names: (string | false | null | undefined)[]) => names.filter(Boolean).join(" ");
/** Défilement doux, sauf si le système demande moins de mouvement. */
export const smooth = (): ScrollBehavior => matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
export const Soon = ({ text = "À venir" }: { text?: string }) => <span className="soon">{text}</span>;

/** Bouton qui ouvre un panneau flottant, au-dessus ou au-dessous selon la place. */
export function Popover({ button, label, className, children, width = "md", side, disabled, title }: {
  button: ReactNode; label: string; className?: string; width?: "sm" | "md" | "lg"; side?: "right"; disabled?: boolean; title?: string;
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const anchor = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const close = () => { setOpen(false); anchor.current?.focus({ preventScroll: true }); };

  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const a = anchor.current!.getBoundingClientRect(), p = panel.current!, gap = 8, edge = 8;
      const { offsetWidth: w, offsetHeight: h } = p;
      let left = side === "right" ? a.right + gap : a.left;
      let top = side === "right" ? a.bottom - h : a.bottom + gap;
      if (side === "right" && left + w > innerWidth - edge) { left = a.left; top = a.top - h - gap; }
      else if (!side && top + h > innerHeight - edge) top = a.top - h - gap;
      p.style.left = `${Math.max(edge, Math.min(left, innerWidth - w - edge))}px`;
      p.style.top = `${Math.max(edge, Math.min(top, innerHeight - h - edge))}px`;
    };
    place();
    const target = panel.current!.querySelector<HTMLElement>("[data-autofocus], [aria-checked=true], button:not([aria-disabled=true]), input");
    (target ?? panel.current!).focus({ preventScroll: true });
    const outside = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!panel.current?.contains(t) && !anchor.current?.contains(t)) setOpen(false);
    };
    const watcher = new ResizeObserver(place);
    watcher.observe(panel.current!);
    document.addEventListener("pointerdown", outside, true);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      watcher.disconnect();
      document.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, side]);

  const keys = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    if (e.key === "Tab" && !panel.current?.contains(document.activeElement)) setOpen(false);
    const items = [...panel.current!.querySelectorAll<HTMLElement>("[role^=menuitem]")];
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (step && items.length) {
      e.preventDefault();
      const at = items.indexOf(document.activeElement as HTMLElement);
      items[(at + step + items.length) % items.length].focus();
    }
  };
  // Un panneau ouvert depuis une boîte modale doit rester dans cette boîte, sinon il est inerte.
  const host = anchor.current?.closest("dialog") ?? document.body;
  return <>
    <button ref={anchor} type="button" className={className} aria-label={label} title={title ?? label} aria-haspopup="true"
      aria-expanded={open} disabled={disabled} onClick={(e) => { e.stopPropagation(); setOpen(!open); }}>{button}</button>
    {open && createPortal(
      <div ref={panel} className="popover" style={{ width: `var(--pop-${width})` }} tabIndex={-1} onKeyDown={keys} onClick={(e) => e.stopPropagation()}>
        {children(close)}
      </div>, host)}
  </>;
}

export interface Choice { id: string; label: string; icon?: LucideIcon; note?: string; soon?: boolean; danger?: boolean; checked?: boolean; run?: () => void }
export function Menu({ items, close, label }: { items: (Choice | false | undefined | null)[]; close: () => void; label: string }) {
  const radio = items.some((i) => i && i.checked !== undefined);
  return <div role="menu" aria-label={label} className="menu">
    {items.map((item) => item && <button key={item.id} type="button" role={radio ? "menuitemradio" : "menuitem"}
      aria-checked={radio ? !!item.checked : undefined} aria-disabled={item.soon || undefined}
      className={cx("menu-item", item.danger && "danger")}
      onClick={() => { if (item.soon) return; close(); item.run?.(); }}>
      {item.icon && <item.icon size={16} aria-hidden />}
      <span className="menu-text">{item.label}{item.note && <small>{item.note}</small>}</span>
      {item.soon && <Soon />}
    </button>)}
  </div>;
}

/** Ouvre une boîte modale, puis rend le focus à l'élément d'où elle vient. Les messages y passent : dehors, ils seraient cachés et inertes. */
export function useModal(ref: RefObject<HTMLDialogElement | null>) {
  useEffect(() => {
    const d = ref.current!, origin = document.activeElement as HTMLElement | null;
    d.showModal(); emit("modal");
    d.querySelector<HTMLElement>("[data-autofocus]")?.focus();
    return () => { d.close(); emit("modal"); if (origin?.isConnected) origin.focus({ preventScroll: true }); };
  }, [ref]);
}

/** `firm` : un clic à côté ne ferme pas, pour ne pas perdre un texte saisi. */
export function Dialog({ title, children, onClose, wide, firm }: { title: string; children: ReactNode; onClose: () => void; wide?: boolean; firm?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useModal(ref);
  // Un deuxième Échap ferme sans prévenir, même si `onClose` a refusé : la boîte revient.
  const reopen = () => {
    if (!ref.current || ref.current.open) return;
    ref.current.showModal();
    ref.current.querySelector<HTMLElement>("[data-autofocus]")?.focus();
  };
  return createPortal(<dialog ref={ref} className={cx("dialog", wide && "wide")} aria-label={title} onClose={reopen}
    onCancel={(e) => { if (e.target === ref.current) { e.preventDefault(); onClose(); } }}
    onPointerDown={(e) => { if (!firm && e.target === ref.current) onClose(); }}>
    <div className="dialog-body">
      <header><h2>{title}</h2><button type="button" className="icon-button" aria-label="Fermer" onClick={onClose}><X size={18} /></button></header>
      {children}
    </div>
  </dialog>, document.body);
}

/** Reste ouverte si `onConfirm` rend `false` : la raison est dans un message, un nouveau clic est possible. */
export function Confirm({ title, text, action, back = "Annuler", onConfirm, onClose }: {
  title: string; text: string; action: string; back?: string; onConfirm: () => Promise<unknown>; onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  return <Dialog title={title} onClose={onClose}>
    <p className="muted">{text}</p>
    <footer>
      <button type="button" className="button" data-autofocus onClick={onClose}>{back}</button>
      <button type="button" className="button danger-solid" disabled={busy}
        onClick={async () => { setBusy(true); if (await onConfirm() === false) setBusy(false); else onClose(); }}>{action}</button>
    </footer>
  </Dialog>;
}

/** `max` : un nom libre, de cette longueur au plus. Sans lui, 80 signes et pas de crochets. */
export function NameDialog({ title, action, initial = "", max, onSave, onClose }: {
  title: string; action: string; initial?: string; max?: number; onSave: (name: string) => Promise<unknown>; onClose: () => void;
}) {
  const [name, setName] = useState(initial);
  const { attempt } = useStore();
  return <Dialog title={title} onClose={onClose}>
    <form onSubmit={async (e) => { e.preventDefault(); if (await attempt(() => onSave(name.trim()))) onClose(); }}>
      <label className="field">Nom
        <input value={name} data-autofocus maxLength={max ?? 80} pattern={max ? undefined : "[^\\[\\]]+"} title={max ? undefined : "Sans crochets"} required onChange={(e) => setName(e.target.value)} />
      </label>
      <footer>
        <button type="button" className="button" onClick={onClose}>Annuler</button>
        <button className="button primary" disabled={!name.trim()}>{action}</button>
      </footer>
    </form>
  </Dialog>;
}

export function Empty({ icon: Icon, title, text, children }: { icon: LucideIcon; title: string; text?: string; children?: ReactNode }) {
  return <div className="state"><Icon size={28} aria-hidden /><h2>{title}</h2>{text && <p>{text}</p>}{children}</div>;
}
export const Failure = ({ text, retry }: { text: string; retry: () => void }) =>
  <div className="state" role="alert"><TriangleAlert size={28} aria-hidden /><h2>Chargement impossible</h2><p>{text}</p>
    <button type="button" className="button" onClick={retry}>Réessayer</button></div>;
/** Page en chargement : des tuiles vides, à la place des images attendues. */
export const Loading = ({ className = "grid", list }: { className?: string; list?: boolean }) => {
  const tiles = (n: number) => Array.from({ length: n }, (_, i) => <i key={i} aria-hidden />);
  return <div role="status" aria-label="Chargement">
    {list ? <div className="list skeleton"><div className="blocks">{tiles(2)}</div></div> : <div className={cx(className, "skeleton")}>{tiles(12)}</div>}</div>;
};
/** Dans une rangée qui défile, amène en entier ce que le clavier atteint : le navigateur laisse un élément à moitié visible. */
export const reveal = (e: FocusEvent) => { if (e.currentTarget.contains(e.target) && e.target.matches(":focus-visible")) e.target.scrollIntoView({ block: "nearest", inline: "nearest" }); };

/** Image qui apparaît en fondu, une fois chargée. */
export function Picture(props: ImgHTMLAttributes<HTMLImageElement>) {
  const [ready, setReady] = useState(false);
  const done = () => setReady(true);
  return <img {...props} ref={(node) => { if (node?.complete) done(); }} className={cx("picture", ready && "ready")} onLoad={done} onError={done} />;
}

/** En tête de page, dans le flux : elle peut durer des semaines, elle ne doit rien recouvrir. */
export function CertificateNotice() {
  const { certificate } = useStore();
  const path = usePath();
  const [hidden, setHidden] = useState(""); // cause déjà lue
  if (!certificate?.error || certificate.error === hidden || path === "/administration") return null;
  // Le bouton disparaît avec l'alerte : le focus passe au titre de la page.
  const see = () => { flushSync(() => go("/administration")); document.querySelector<HTMLElement>("main h1")?.focus(); };
  return <div className="notice" role="alert"><ShieldAlert size={16} aria-hidden /><span>{certificate.error}</span>
    <button type="button" className="button small" onClick={see}>Voir</button>
    <button type="button" className="icon-button small" aria-label="Fermer l'alerte" onClick={() => setHidden(certificate.error!)}><X size={14} /></button></div>;
}

export function Messages() {
  const { online, toasts, dismiss } = useBase();
  const [host, setHost] = useState<Element>(document.body);
  useEffect(() => {
    const look = () => setHost([...document.querySelectorAll("dialog[open]")].at(-1) ?? document.body);
    look();
    events.addEventListener("modal", look);
    return () => events.removeEventListener("modal", look);
  }, []);
  return createPortal(<div className="messages">
    {!online && <div className="toast lost" role="alert"><WifiOff size={16} aria-hidden />
      <span><b>Connexion perdue.</b> Nouvelle tentative en cours. Les créations continuent sur le serveur.</span></div>}
    {toasts.map((t) => <div key={t.id} className={cx("toast", t.error && "error")} role={t.error ? "alert" : "status"}>
      <span>{t.text}</span><button type="button" className="icon-button small" aria-label="Fermer le message" onClick={() => dismiss(t.id)}><X size={14} /></button>
    </div>)}
  </div>, host);
}

export function Segmented<T extends string>({ value, options, onChange, label, className }: {
  value: T; options: { id: T; label: string; icon?: LucideIcon }[]; onChange: (v: T) => void; label: string; className?: string;
}) {
  return <div className={cx("segmented", className)} role="group" aria-label={label} onFocus={reveal}>
    {options.map((o) => <button key={o.id} type="button" aria-pressed={o.id === value} onClick={() => onChange(o.id)}>
      {o.icon && <o.icon size={15} aria-hidden />}<span>{o.label}</span></button>)}
  </div>;
}

/** Charge la suite quand on approche du bas. */
export function More({ next, more }: { next: string | null; more: (after: string) => Promise<void> }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!next || !ref.current) return;
    const watcher = new IntersectionObserver(([e]) => { if (e.isIntersecting) more(next); }, { rootMargin: "800px" });
    watcher.observe(ref.current);
    return () => watcher.disconnect();
  }, [next, more]);
  return next ? <div ref={ref} className="more" role="status">Chargement de la suite…</div> : null;
}
