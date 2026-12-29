/** Projets : créer, renommer, supprimer, et les montrer en cartes. Sert à Générer, à Ressources et à l'espace d'un autre compte. */
import { Images } from "lucide-react";
import { useState, type ReactNode } from "react";
import { call, many, thumbUrl, type Project } from "../api";
import { useStore } from "../store";
import { Confirm, NameDialog } from "./ui";

/** Boîtes de dialogue d'un projet. `made` : projet créé, `gone` : projet supprimé. */
export function useProjectDialogs({ made, gone }: { made?: (p: Project) => void; gone?: (id: string) => void }) {
  const { reloadProjects, attempt } = useStore();
  const [dialog, setDialog] = useState<{ kind: "new" | "rename" | "delete"; target?: Project }>();
  const close = () => setDialog(undefined);
  const target = dialog?.target;
  const dialogs = <>
    {dialog?.kind === "new" && <NameDialog title="Nouveau projet" action="Créer" onClose={close} onSave={async (name) => {
      const project = await call<Project>("POST", "projects", { name }); await reloadProjects(); made?.(project); return project; }} />}
    {dialog?.kind === "rename" && target && <NameDialog title="Renommer le projet" action="Renommer" initial={target.name} onClose={close} onSave={async (name) => {
      const project = await call("PATCH", `projects/${target.id}`, { name }); await reloadProjects(); return project; }} />}
    {dialog?.kind === "delete" && target && <Confirm title={`Supprimer « ${target.name} » ?`} action="Supprimer le projet" onClose={close}
      text={`${target.count ? `Ses ${target.count} éléments sont effacés du disque` : "Le projet est effacé"}${target.film ? ", ainsi que son film et toutes ses prises" : target.shots ? ", ainsi que son film rendu dans le terminal" : ""}. Cette action est définitive.`}
      onConfirm={() => attempt(async () => { await call("DELETE", `projects/${target.id}`); gone?.(target.id); await reloadProjects(); })} />}
  </>;
  return { create: () => setDialog({ kind: "new" }), rename: (p: Project) => setDialog({ kind: "rename", target: p }), remove: (p: Project) => setDialog({ kind: "delete", target: p }), dialogs };
}

export const ProjectCards = ({ projects, open, space, menu }: { projects: Project[]; open: (id: string) => void; space?: string; menu?: (p: Project) => ReactNode }) =>
  <div className="project-wall">{projects.map((p) => <article key={p.id}><button type="button" onClick={() => open(p.id)}>
    {p.cover ? <img src={thumbUrl(p.cover, space)} alt="" /> : <i aria-hidden><Images size={24} /></i>}<b>{p.name}</b>
    <small>{many(p.count, "élément")}{space && (p.film || p.shots > 0) && " · film non affiché ici"}</small></button>{menu?.(p)}</article>)}</div>;
