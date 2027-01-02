"""Le vérificateur d'agrandissement (agrandir.py) accepte une sortie juste et trouve chaque faute volontaire."""

from fractions import Fraction

import pytest
from agrandir import X264, check, ffmpeg, follow, make, numbers, onsets, picture, probe, times

BIG = "scale=-2:480:flags=bicubic"


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    return make(tmp_path_factory.mktemp("agrandir"))


def copy(source, output, video=BIG, *more, before=(), codec=X264):
    """Un agrandissement classique qui garde tout, avec une faute éventuelle.

    Sans `-disposition`, FFmpeg rend « par défaut » un sous-titre qui ne l'était pas : il s'afficherait tout seul."""
    ffmpeg("-copyts", *before, "-i", source, *(more or ("-map", "0", "-c", "copy")), "-filter:v:0", video, "-fps_mode", "passthrough", *(("-disposition:s:0", "0") if source.stem == "complet" else ()), *(("-enc_time_base", "demux") if video == BIG else ()),
           *[part.replace("-c:v", "-c:v:0") for part in codec], output)
    return output


READABLE = ("c16.mp4", "c23976.mp4", "c23976.mkv", "c24.mp4", "c25.mkv", "c25.mov", "variable.mp4", "variable.mkv", "derive.mkv", "retard.mkv", "complet.mkv", "complet.mp4", "affiche.mkv",
            "affiche.mp4", "depart-image.mp4", "depart-image.mkv", "depart-son.mkv", "depart-tout.mkv", "aac23976.mkv", "son-long.mkv", "muet.mkv", "une-image.mp4",
            "anamorphose.mkv", "impaire.mkv", "debout.mp4", "tournee.mp4", "plage-complete.mp4", "bt601.mp4", "dix-bits.mkv", "hdr10.mkv", "deja1080.mp4", "deja2160.mp4")


@pytest.mark.parametrize("name", READABLE)
def test_source_lisible(files, name):
    found = numbers(files[name])
    assert found and found == list(range(len(found)))
    assert check(files[name], files[name]) == []


def test_les_fichiers_sont_ce_qu_ils_disent(files):
    rate = lambda name: Fraction(picture(probe(files[name]))["r_frame_rate"])  # noqa: E731
    assert [rate(n) for n in ("c16.mp4", "c23976.mp4", "c24.mp4", "c25.mov")] == [16, Fraction(24000, 1001), 24, 25]
    for kind in ("mp4", "mkv"):
        at = times(probe(files[f"variable.{kind}"]))
        assert {round(float(b - a) * 24) for a, b in zip(at, at[1:])} >= {1, 2, 3}, kind
    whole = probe(files["complet.mkv"])
    assert [s["codec_type"] for s in whole["streams"]] == ["video", "audio", "audio", "subtitle", "subtitle", "attachment", "attachment"]
    assert len(whole["chapters"]) == 2 and whole["format"]["tags"]["title"] == "Essai « complet »"
    assert times(probe(files["depart-image.mkv"]))[0] >= 0.5 and times(probe(files["depart-tout.mkv"]))[0] >= 5
    assert onsets(files["depart-son.mkv"])[0] == pytest.approx(0.7, abs=0.03)
    assert picture(probe(files["hdr10.mkv"]))["color_transfer"] == "smpte2084"
    assert picture(probe(files["entrelace.mkv"]))["field_order"] in ("tt", "tb", "bt")
    assert picture(probe(files["anamorphose.mkv"]))["sample_aspect_ratio"] == "32:27"
    assert picture(probe(files["tournee.mp4"]))["side_data_list"]


@pytest.mark.parametrize("name", ("c16.mp4", "c23976.mp4", "c23976.mkv", "variable.mkv", "variable.mp4", "derive.mkv", "retard.mkv", "complet.mkv", "aac23976.mkv"))
def test_une_sortie_juste_est_acceptee(files, tmp_path, name):
    output = copy(files[name], tmp_path / f"o.{name[-3:]}")
    assert check(files[name], output, 480, colour=2) == []  # conversion seule, sans modèle
    assert follow(files[name], output) == []


WHOLE = ("-map", "0", "-c", "copy")
WRONG = {  # nom : (source, filtre, options, mot attendu)
    "image sautée": ("c24.mkv", BIG + ",select='not(eq(n,30))'", WHOLE, "images :"),
    "image doublée": ("c24.mkv", BIG + ",loop=1:1:30", WHOLE, "images :"),
    "deux images échangées": ("c24.mkv", BIG + ",shuffleframes=1 0", WHOLE, "ordre :"),
    "images mêlées": ("c24.mkv", BIG + ",tmix=2", WHOLE, "ordre :"),
    "première image perdue": ("c23976.mkv", BIG + ",select='gt(n,0)'", WHOLE, "images :"),
    "cadence approchée": ("c23976.mp4", BIG + ",settb=1/24000,setpts=N*1000", (*WHOLE, "-enc_time_base", "1:24000"), "cadence :"),
    "cadence variable aplatie": ("variable.mkv", BIG + ",settb=1/24000,setpts=N*1600", WHOLE, "horodatage :"),
    "un son oublié": ("complet.mkv", BIG, ("-map", "0", "-map", "-0:a:0", "-c", "copy"), "pistes :"),
    "son recompressé": ("complet.mkv", BIG, (*WHOLE, "-c:a:1", "aac"), "contenu changé"),
    "sous-titres oubliés": ("complet.mkv", BIG, ("-map", "0", "-map", "-0:s", "-c", "copy"), "pistes :"),
    "polices oubliées": ("complet.mkv", BIG, ("-map", "0", "-map", "-0:t", "-c", "copy"), "pistes :"),
    "chapitres oubliés": ("complet.mkv", BIG, (*WHOLE, "-map_chapters", "-1"), "chapitres :"),
    "titre perdu": ("complet.mkv", BIG, (*WHOLE, "-metadata", "title="), "titre :"),
    "langue perdue": ("complet.mkv", BIG, (*WHOLE, "-metadata:s:a:0", "language="), "pistes :"),
    "piste par défaut changée": ("complet.mkv", BIG, (*WHOLE, "-disposition:a:0", "default"), "default"),
    "déformée": ("c24.mkv", "scale=900:480,setsar=1", WHOLE, "proportions :"),
    "pixels carrés forcés": ("anamorphose.mkv", BIG + ",setsar=1", WHOLE, "proportions :"),
    "taille fausse": ("c24.mkv", "scale=-2:720", WHOLE, "taille :"),
    "plus clair de 15": ("c24.mkv", BIG + ",lutyuv=y=val+15", WHOLE, "couleurs :"),
    "une image en retard de 12 ms": ("c24.mp4", BIG + ",settb=1/24000,setpts=N*1000+288*eq(N\\,30)", (*WHOLE, "-enc_time_base", "1:24000"), "horodatage :"),
    "retard d'une image effacé": ("retard.mkv", BIG + ",settb=1/24000,setpts=N*1001", (*WHOLE, "-enc_time_base", "1:24000"), "horodatage :"),
    "dérive redressée avec des trous": ("derive.mkv", BIG + ",settb=1/24000,setpts=N*1001+300*eq(N\\,30)", (*WHOLE, "-enc_time_base", "1:24000"), "horodatage :"),
    "nom de police changé": ("complet.mkv", BIG, (*WHOLE, "-metadata:s:t:0", "filename=autre.ttf"), "filename"),
    "type de police changé": ("complet.mkv", BIG, (*WHOLE, "-metadata:s:t:0", "mimetype=text/plain"), "mimetype"),
    "sous-titre forcé perdu": ("complet.mkv", BIG, (*WHOLE, "-disposition:s", "0"), "forced"),
    "couleurs lues en BT.601": ("c24.mkv", "scale=-2:480:in_color_matrix=bt709:out_color_matrix=bt601", WHOLE, "couleurs :"),
}


@pytest.mark.parametrize("fault", WRONG)
def test_chaque_faute_est_trouvee(files, tmp_path, fault):
    name, video, options, word = WRONG[fault]
    found = check(files[name], copy(files[name], tmp_path / f"o.{name[-3:]}", video, *options), 480)
    assert any(word in line for line in found), found


def test_son_decale(files, tmp_path):
    """50 ms de trop, moins de deux images : trouvé par les paquets et par le son décodé."""
    source, output = files["c24.mkv"], tmp_path / "o.mkv"
    ffmpeg("-i", source, "-itsoffset", "0.05", "-i", source, "-map", "0:v", "-map", "1:a", "-c", "copy", output)
    found = check(source, output)
    assert any("décalé de 50 ms" in line for line in found) and any("décodé" in line for line in found), found


def test_plage_changee(files, tmp_path):
    output = copy(files["plage-complete.mp4"], tmp_path / "o.mp4", BIG + ",scale=out_range=tv")
    assert any("color_range" in line for line in check(files["plage-complete.mp4"], output))


def test_suivi_sans_numero(files, tmp_path):
    """La comparaison des vraies vidéos voit un décalage d'une image et une image de moins."""
    output = copy(files["c24.mkv"], tmp_path / "o.mkv", BIG + ",select='not(eq(n,30))'")
    found = follow(files["c24.mkv"], output)
    assert any("d'avant" in line or "niveaux" in line or "de trop" in line for line in found) and len(found) > 1, found


def test_suivi_decale_d_une_image(files, tmp_path):
    """Autant d'images, mais chacune montre la précédente : seule la comparaison avec l'image d'avant le dit."""
    output = copy(files["c24.mkv"], tmp_path / "o.mkv", BIG + ",tpad=start=1:start_mode=clone,trim=end_frame=" + str(len(numbers(files["c24.mkv"]))))
    found = follow(files["c24.mkv"], output)
    assert sum("d'avant" in line for line in found) > 10 and not any("de trop" in line for line in found), found[:5]


@pytest.mark.parametrize("option, key", [("-color_primaries", "color_primaries"), ("-color_trc", "color_transfer")])
def test_une_etiquette_de_couleur_changee(files, tmp_path, option, key):
    """Seule : les images et les autres étiquettes sont justes."""
    output = copy(files["c24.mkv"], tmp_path / "o.mkv", BIG + f",setparams={option[1:]}=smpte170m", codec=(*X264, option, "smpte170m"))
    assert [line.split(" :")[0] for line in check(files["c24.mkv"], output)] == [key]


def test_rotation_perdue(files, tmp_path):
    output = tmp_path / "o.mp4"
    ffmpeg("-display_rotation", "0", "-i", files["tournee.mp4"], "-map", "0", "-c", "copy", output)
    assert any("rotation :" in line for line in check(files["tournee.mp4"], output))


def test_piece_jointe_changee(files, tmp_path):
    """Même nom, même type, un octet de différence."""
    source, output = files["complet.mkv"], tmp_path / "o.mkv"
    fonts = [s for s in probe(source)["streams"] if s["codec_type"] == "attachment"]
    options = []
    for n, font in enumerate(fonts):
        path = tmp_path / f"police{n}"
        ffmpeg(f"-dump_attachment:{font['index']}", path, "-i", source, "-map", "0:v", "-frames:v", "1", "-f", "null", "-")
        data = bytearray(path.read_bytes())
        data[-1] ^= n == 0
        path.write_bytes(data)
        options += ["-attach", path, f"-metadata:s:t:{n}", f"filename={font['tags']['filename']}", f"-metadata:s:t:{n}", f"mimetype={font['tags']['mimetype']}"]
    ffmpeg("-i", source, "-map", "0", "-map", "-0:t", "-c", "copy", *options, output)
    found = [line for line in check(source, output) if "jointe" in line or "pistes" in line]
    assert len(found) == 1 and "jointe changée" in found[0], found


def test_affiche_devenue_une_video(files, tmp_path):
    source = files["affiche.mp4" if "affiche.mp4" in files else "affiche.mkv"]
    cover = {**probe(source)}
    at = next(s["index"] for s in cover["streams"] if s["disposition"]["attached_pic"])
    output = tmp_path / f"o{source.suffix}"
    found = check(source, copy_plain(source, output, at))
    assert any("attached_pic" in line or "pistes" in line for line in found), found


def copy_plain(source, output, at):
    ffmpeg("-i", source, "-map", "0", "-c", "copy", f"-disposition:{at}", "0", output)
    return output


def test_bips(files):
    assert onsets(files["c24.mkv"]) == pytest.approx([0, 1, 2], abs=0.01)
