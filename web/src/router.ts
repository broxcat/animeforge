import { useSyncExternalStore } from "react";

export type Path = "/" | "/generer" | "/canvas" | "/films" | `/films/${string}` | "/agrandir" | `/agrandir/${string}` | "/voix" | `/voix/${string}` | "/ressources" | "/compte" | "/administration" | `/espace/${string}`;
const listen = (update: () => void) => {
  window.addEventListener("popstate", update);
  return () => window.removeEventListener("popstate", update);
};
export const usePath = () => useSyncExternalStore(listen, () => location.pathname);
export function go(path: Path) {
  if (location.pathname !== path) {
    history.pushState(null, "", path);
    window.scrollTo(0, 0);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }
}
