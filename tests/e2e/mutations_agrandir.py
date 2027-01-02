"""Prouve que les essais d'Agrandir trouvent de vraies fautes, comme mutations_voix.py : dans une copie de src/, témoin d'abord.

    python tests/e2e/mutations_agrandir.py DOSSIER_JETABLE [--src DOSSIER_SRC] [--port 10600] [--seulement a,b]"""

import mutations_voix

FILE, APART, MADE = "test_agrandir_file.py::", "test_agrandir_comptes.py::", "test_agrandir_fichiers.py::"
POOL, R = "test_reserve_hote.py::", "reserve.py"
OTHERS, KILLED = APART + "test_objet_d_un_autre_comme_inexistant", FILE + "test_tue_net_puis_repris"
U, S, M, E = "upscales.py", "studio.py", "engines/upscale_media.py", "engines/upscale.py"
mutations_voix.MUTATIONS = {
    "a": ("vidéo : filtre de compte retiré", [(U, r"FROM upscales WHERE id = \? AND owner = \?", "FROM upscales WHERE id = ? AND ? != ''")], [OTHERS]),
    "b": ("calcul : filtre de compte retiré", [(U, r"j\.kind = 'render' AND v\.owner = \?", "j.kind = 'render' AND ? != ''")], [OTHERS]),
    "c": ("essai : filtre de compte retiré", [(U, r"WHERE s\.id = \? AND v\.owner = \?", "WHERE s.id = ? AND ? != ''")], [OTHERS]),
    "d": ("remboursé même après un calcul", [(U, r"    if not job\[\"started\"\]:\n        give_back\(db, job\)\n    update", "    give_back(db, job)\n    update")], [FILE + "test_annuler"]),
    "e": ("échec jamais remboursé", [(U, r"def fail\(db: Database, job, error: str\):\n    give_back\(db, job\)", "def fail(db: Database, job, error: str):\n    pass")],
          [FILE + "test_echec_rembourse_et_reessai"]),
    "f": ("prix sans compter les minutes", [(U, r"max\(1, math\.ceil\(video_seconds / 60\)\)", "1")], [FILE + "test_annonce_debit_et_prix"]),
    "g": ("la main jamais rendue aux rendus", [(S, r"or filmqueue\.others_wait\(db\)", "or False")], [FILE + "test_un_rendu_passe_entre_deux_morceaux"]),
    "h": ("pause oubliée par le calcul", [(S, r'job\["state"\] == "pausing" or now\["paused"\]', 'now["paused"]')], [FILE + "test_pause_et_reprise"]),
    "i": ("réserve du disque ignorée", [(U, r"if free - needed < reserve:", "if False:")], [FILE + "test_place"]),
    "j": ("place par compte ignorée", [(U, r"if used \+ extra > limit:", "if False:")], [APART + "test_place_par_compte"]),
    "k": ("morceaux toujours refaits", [(E, r"ready = \[path\.exists\(\) and ", "ready = [False and ")], [KILLED + "[assemblage]"]),
    "l": ("morceaux laissés après une annulation", [(S, r"(or outcome == \"cancelled\":\n\s+)upscales\.remove_tree\(self\.settings, upscales\.job_folder\(self\.settings, job\)\)", r"\1pass")],
          [FILE + "test_annuler"]),
    "m": ("fichier abîmé accepté", [(M, r"    if listed\.returncode or listed\.stderr\.strip\(\):\n", "    if False:\n"), (M, r"if process\.returncode or lines or not found:", "if not found:"),
                                    (M, r"    if lost:\n", "    if False:\n"),
                                    (M, r"    if [^\n]*:\n(        raise Damaged\(f\"Fichier coupé)", r"    if False:\n\1")], [MADE + "test_fichier_refuse[abime.mkv]"]),
    "n": ("température dite à un utilisateur", [(U, r'pause if admin else "Pause, la carte refroidit"', "pause")], [FILE + "test_chaleur"]),
    "o": ("dépôt ouvert d'un autre compte repris", [(U, r"WHERE owner = \? AND size = \?", "WHERE ? != '' AND size = ?")], [APART + "test_meme_fichier_depose_par_deux_comptes"]),
    # réserve de l'hôte (AF-44)
    "p": ("refus à 90 % au lieu de 88", [(R, r"WARN, REFUSE = 80\.0, 88\.0", "WARN, REFUSE = 80.0, 90.0")], [POOL + "test_niveau_et_lancement"]),
    "q": ("la place du calcul demandé ne compte pas", [(R, r"pool\.data \+ \(need \+ pending\)", "pool.data + (pending)")], [POOL + "test_le_calcul_demande_fait_passer_le_seuil"]),
    "r": ("les calculs déjà acceptés ne comptent pas", [(R, r"refusal\(settings, need, pending\(db, settings\)\)", "refusal(settings, need)")], [POOL + "test_les_calculs_deja_acceptes_comptent", POOL + "test_un_depot_ouvert_compte"]),
    "s": ("chiffre vieux de 3 h encore cru", [(R, r"5 \* 60, 2 \* 3600", "5 * 60, 3 * 3600")], [POOL + "test_chiffre_douteux"]),
    "t": ("chiffre douteux : tout est permis", [(R, r"return UNKNOWN if need > UNKNOWN_MOST else None", "return None")], [POOL + "test_chiffre_douteux"]),
    "u": ("rien n'est vérifié au départ dans la file", [(R, r"return WAITING if [^\n]*", "return None")], [POOL + "test_attend_au_depart_puis_repart_seul", POOL + "test_les_autres_types_attendent_aussi"]),
    "v": ("un calcul en cours ne s'arrête pas sous 10 Go", [(R, r"KEPT = 10 \* 10\*\*9", "KEPT = 0")], [POOL + "test_reserve_presque_vide_pendant_un_calcul"]),
    "w": ("les métadonnées ne comptent pas", [(R, r"max\(expected, pool\.meta\)", "expected")], [POOL + "test_niveau_et_lancement"]),
}

if __name__ == "__main__":
    mutations_voix.main()
