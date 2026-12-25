/** Lot C : plan infini, nœuds reliés, barre d'actions, barre de création sous le nœud choisi, panneau Agent. */
import { Workflow } from "lucide-react";
import { Empty, Soon } from "../components/ui";
import { go } from "../router";

export const Canvas = () => <main className="canvas-soon">
  <Empty icon={Workflow} title="Canvas" text="Un plan infini pour relier tes images, tes plans et ton histoire. Il arrivera avec l'Agent."><Soon />
    <button type="button" className="button" onClick={() => go("/generer")}>Revenir à Générer</button></Empty></main>;
