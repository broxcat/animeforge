#!/usr/bin/env bash
# Installe le moteur d'agrandissement (AF-35) : son environnement Python et les huit fichiers de Real-ESRGAN.
# Peut être relancé sans risque. Ne touche ni au site, ni à ComfyUI, ni à aucun service.
#
#     scripts/install-upscale.sh [--depuis DOSSIER]    DOSSIER : fichiers .pth déjà téléchargés, copiés s'ils sont conformes
#
# L'environnement ne contient aucun paquet : il lit ceux de ComfyUI (torch, numpy, spandrel) sans jamais y écrire.
# Une mise à jour de PyTorch dans ComfyUI change donc aussi ce moteur : relancer ce script, qui vérifie les versions.
# ANIMEFORGE_UPSCALE_DIR et ANIMEFORGE_UPSCALE_MODELS changent les deux dossiers.
set -euo pipefail

ROOT=${ANIMEFORGE_UPSCALE_DIR:-/home/forge/realesrgan}
MODELS=${ANIMEFORGE_UPSCALE_MODELS:-/srv/models/realesrgan}
PACKAGES=/home/forge/ComfyUI/venv/lib/python3.12/site-packages
TORCH=2.14.1+rocm7.2 SPANDREL=0.4.2
URL=https://github.com/xinntao/Real-ESRGAN/releases/download
KEEP_GB=30 # toujours libres sur /srv/models
# fichier, version, octets, SHA-256 : 170 Mo en tout
FILES="realesr-animevideov3.pth v0.2.5.0 2504012 b8a8376811077954d82ca3fcf476f1ac3da3e8a68a4f4d71363008000a18b75d
RealESRGAN_x4plus_anime_6B.pth v0.2.2.4 17938799 f872d837d3c90ed2e05227bed711af5671a6fd1c9f7d7e91c911a61f155e99da
RealESRGANv2-animevideo-xsx2.pth v0.2.3.0 2419014 27985aa2198711ecd72f9bb274ec7b164e018fc9ce2933daaa7c7ab36a2bd3fe
RealESRGANv2-animevideo-xsx4.pth v0.2.3.0 2502086 5e04b111c16d5b40deb8f8062d09fdff72fa80281fb9607be23b62650c08daff
realesr-general-x4v3.pth v0.2.5.0 4885111 8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292
realesr-general-wdn-x4v3.pth v0.2.5.0 4885111 1641f8c4464b9f097c9fdda5589273713f67cf59f3d909e0bd688f0cee269dca
RealESRGAN_x4plus.pth v0.1.0 67040989 4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1
RealESRGAN_x2plus.pth v0.2.1 67061725 49fafd45f8fd7aa8d31ab2a22d14d91b536c34494a5cfe31eb5d89c2fa266abb"

say() { printf '\n== %s\n' "$*"; }
die() { echo "ERREUR : $*" >&2; exit 1; }
from=
[ "${1:-}" != --depuis ] || { from=${2:?dossier attendu}; shift 2; }
[ $# = 0 ] || die "option inconnue : $1"
[ "$(id -un)" = forge ] || die "à lancer en tant que forge, sans sudo"
[ -d "$PACKAGES" ] || die "ComfyUI n'est pas installé : scripts/install-comfyui.sh d'abord"

say "Environnement $ROOT/env"
mkdir -p "$ROOT/miopen"
[ -x "$ROOT/env/bin/python" ] || python3.12 -m venv --without-pip "$ROOT/env"
echo "$PACKAGES" > "$ROOT/env/lib/python3.12/site-packages/comfyui-lecture-seule.pth"
"$ROOT/env/bin/python" -B -s - "$TORCH" "$SPANDREL" <<'PY' || die "versions inattendues"
import sys
from importlib.metadata import version
found, wanted = [version("torch"), version("spandrel")], sys.argv[1:]
print("torch", found[0], ", spandrel", found[1])
if found != wanted:
    sys.exit(f"attendu : torch {wanted[0]}, spandrel {wanted[1]}. Mesurer à nouveau avant de changer ces versions.")
PY

say "Modèles $MODELS"
mkdir -p "$MODELS"
good() { [ -f "$1" ] && echo "$2  $1" | sha256sum --check --status; }
while read -r name tag size digest; do
    if good "$MODELS/$name" "$digest"; then echo "déjà là : $name"; continue; fi
    free=$(df --output=avail -BG "$MODELS" | tail -1 | tr -dc 0-9)
    [ "$free" -gt $KEEP_GB ] || die "$free Go libres : il doit en rester $KEEP_GB"
    part="$MODELS/$name.part"
    if [ -n "$from" ] && good "$from/$name" "$digest"; then
        cp "$from/$name" "$part"
    else # jamais plus que la taille attendue : curl coupe au-delà
        curl --fail --silent --show-error --location --proto '=https' --max-time 900 --max-filesize "$size" \
            --output "$part" "$URL/$tag/$name" || { rm -f "$part"; die "téléchargement impossible : $name"; }
    fi
    good "$part" "$digest" || { rm -f "$part"; die "empreinte refusée : $name"; }
    mv "$part" "$MODELS/$name"
    echo "conforme : $name"
done <<<"$FILES"

say "Fini"
cat <<'TEXTE'
Le site voit le moteur dès sa prochaine demande. La carte se prépare au premier lancement de chaque taille, une seule
fois. Cela peut se faire d'avance, site au calme. Durées mesurées (AF-35), par famille de modèles :
                                             832x480   1280x720   1920x1080
  animevideov3, v2-xsx4, general                4 s        8 s        22 s
  v2-xsx2                                       2 s        3 s         9 s
  x2plus                                       19 s      1 min     2 min 20
  x4plus, x4plus-anime                     1 min 40      5 min       12 min
Tout préparer : 23 minutes environ. Sans x4plus ni x4plus-anime : 5 minutes. Un rendu demandé entre-temps passe devant.
TEXTE
