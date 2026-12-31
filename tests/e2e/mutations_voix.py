"""Prouve que les essais de la page Voix trouvent de vraies fautes : le code est abîmé dans une COPIE de src/ seul, jamais dans le dépôt.

    python tests/e2e/mutations_voix.py DOSSIER_JETABLE [--src DOSSIER_SRC] [--port 10600] [--seulement a,b]

Un témoin sans mutation réussit d'abord les mêmes essais. Une mutation sans effet sur le fichier, ou que rien ne trouve, fait échouer le script."""

import argparse
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from menage import enough, tidy
from mutations_credits import ROOT, mutate, run

APART, UPLOAD = "test_voix_isolation.py::", "test_voix_depot.py::"
OTHERS, QUEUE = APART + "test_voix_d_un_autre_comme_inexistante", APART + "test_listes_file_et_espace"
WRONG, FULL = UPLOAD + "test_morceaux_faux", UPLOAD + "test_disque_reellement_plein"
MUTATIONS = {
    "a": ("filtre de propriétaire retiré partout", [("voices.py", r"FROM voices WHERE id = \? AND owner = \? AND deleted = 0", "FROM voices WHERE id = ? AND ? != '' AND deleted = 0")], [OTHERS]),
    "b": ("clip d'une autre voix accepté", [("voices.py", r"(SELECT \* FROM voice_clips WHERE id = \? AND )voice = \?( AND deleted = 0\",\s*\(ident, voice\))", r"\1? != ''\2")], [OTHERS]),
    "c": ("liste des passages sans filtre", [("voiceapi.py", r"            voices\.owned\(db, uid\(request\), voice\)\n(            return voices\.passage_page)", r"\1")], [OTHERS]),
    "d": ("jugement d'un passage sans filtre", [("voiceapi.py", r"            voices\.owned\(db, uid\(request\), voice\)\n(            found = voices\.judge)", r"\1")], [OTHERS]),
    "e": ("son d'un passage sans filtre", [("voiceapi.py", r"            voices\.owned\(db, uid\(request\), voice\)\n(            return FileResponse)", r"\1")], [OTHERS]),
    "f": ("annulation sans filtre", [("voices.py", r"(if row is not None:\n            )owned\(db, uid, ident\)", r"\1pass")], [OTHERS]),
    "g": ("nom d'une voix dans la file des autres", [("filmqueue.py", r'film=None, batch=None, voice=None, name=""', "film=None, batch=None, voice=None")], [QUEUE]),
    "h": ("identifiant d'une voix dans la file des autres", [("filmqueue.py", r'film=None, batch=None, voice=None, name=""', 'film=None, batch=None, name=""')], [QUEUE]),
    "i": ("empreinte annoncée jamais comparée", [("voices.py", r'if partial_hash\(path, got\) != clip\["head"\]:', "if False:")], [UPLOAD + "test_autre_contenu_annonce"]),
    "j": ("place d'un morceau jamais vérifiée", [("voices.py", r"if offset != got:", "if False:")], [WRONG]),
    "k": ("réserve ignorée pendant l'envoi", [("voices.py", r'    require_room\(settings, clip\["size"\] - got \+ others\)\n', "")], [UPLOAD + "test_place_perdue_pendant_l_envoi"]),
    "l": ("dépôts ouverts oubliés dans la place", [("voices.py", r"require_room\(settings, size \+ remaining\(db, settings\)\)", "require_room(settings, size)")], [UPLOAD + "test_place_pour_un_depot_pas_pour_deux"]),
    "m": ("morceau gardé à moitié, disque plein", [("voices.py", r"os\.ftruncate\(file, got\)", "pass")], [FULL]),
    "n": ("annulation sans arrêter le calcul", [("studio.py", r"(\*voicejobs\.STEPS\):\n                )self\.cancel\.set\(\)", r"\1pass"), ("studio.py", r"if not voicejobs\.exists\(db, row\):\n", "if False:\n")], [UPLOAD + "test_annuler_arrete_le_calcul"]),
    "o": ("vidéo jamais effacée", [("studio.py", r"voices\.sweep\(db, self\.settings\)  # la vidéo", "pass  # la vidéo")], [UPLOAD + "test_mauvais_fichiers_au_milieu_de_bons"]),
    "p": ("liens suivis", [("voices.py", r'if part == "\.\." or current\.is_symlink\(\):', 'if part == "..":')], [UPLOAD + "test_suppression_sans_suivre_de_lien", UPLOAD + "test_suppression_dossier_parent_devenu_un_lien"]),
    "q": ("réponses comptées seulement une fois écrites", [("voices.py", r"        if said:\n", "        if False:\n")], [APART + "test_statistiques_comptent_avant_l_ecriture"]),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--src", type=Path, default=ROOT / "src")
    parser.add_argument("--port", type=int, default=10600)
    parser.add_argument("--seulement", default="")
    args = parser.parse_args()
    folder, wanted = args.folder.resolve(), set(filter(None, args.seulement.split(",")))
    if folder.is_relative_to(ROOT):
        raise SystemExit("Dossier refusé : la copie mutée ne se fait jamais dans le dépôt.")
    chosen = {k: v for k, v in MUTATIONS.items() if not wanted or k in wanted}
    known = {"temoin": ("aucune mutation", [], sorted({t for _, _, tests in chosen.values() for t in tests}))} | chosen
    enough(folder)
    with tidy([folder / key for key in known]):
        jobs = []
        for number, (key, (_, changes, tests)) in enumerate(known.items()):
            shutil.rmtree(folder / key, ignore_errors=True)
            shutil.copytree(args.src, folder / key / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", "static"))
            config = folder / key / "moteur-voix/config"  # les moteurs simulés y lisent les objectifs
            config.mkdir(parents=True)
            (config / "config.yaml").symlink_to(ROOT / "moteur-voix/config/config.yaml")
            mutate(folder / key / "src", changes)
            jobs.append((folder / key, folder / key / "src", "qualite", [ROOT / "tests/e2e" / t for t in tests], args.port + 3 * number))
        with ThreadPoolExecutor(4) as pool:
            done = dict(zip(known, pool.map(lambda job: run(*job), jobs)))
    wrong = []
    for key, (failed, count) in done.items():
        print(f"({key}) {known[key][0]} : {len(failed)} échec(s) sur {count}")
        for name, message in failed.items():
            print(f"      {name}\n          {message[:200]}")
        if bool(failed) == (key == "temoin") or not count:
            wrong.append(key)
    print("ÉCHEC : " + ", ".join(wrong) if wrong else f"Les {len(chosen)} fautes sont trouvées, et le témoin réussit.")
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
