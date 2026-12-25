#!/usr/bin/env bash
# Compile llama-server avec Vulkan, sur une version figée. Peut être relancé sans risque :
# si le binaire correspond déjà à cette version, rien n'est recompilé. Aucun service n'est créé.
set -euo pipefail

LLAMA_TAG=b13708
LLAMA_COMMIT=237d04487aef89b40e1b564bda5843308ac71b48
LLAMA=/home/forge/llama.cpp
BUILD=$LLAMA/build
SERVER=$BUILD/bin/llama-server
STAMP=$BUILD/animeforge-stamp
NEEDED_GB=5
PACKAGES=(build-essential cmake ninja-build git python3 libvulkan-dev mesa-vulkan-drivers vulkan-tools)
# Sans l'interface web, que la compilation irait chercher en ligne.
OPTIONS=(-DCMAKE_BUILD_TYPE=Release -DGGML_VULKAN=ON -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF
         -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF)

say() { printf '\n== %s\n' "$*"; }
die() { echo "ERREUR : $*" >&2; exit 1; }

say "Vérifications"
[ "$(id -un)" = forge ] || die "à lancer en tant que forge, sans sudo"
[ -r /dev/dri/renderD128 ] && [ -w /dev/dri/renderD128 ] || die "forge n'a pas accès à /dev/dri/renderD128"
if ! dpkg -s "${PACKAGES[@]}" >/dev/null 2>&1; then
    sudo apt-get update -qq
    sudo apt-get install -y -qq --no-install-recommends "${PACKAGES[@]}" >/dev/null
fi
devices=$(vulkaninfo --summary 2>/dev/null | grep deviceName || true)
grep -q "RX 7900 XTX" <<<"$devices" || die "Vulkan ne voit pas la RX 7900 XTX : ${devices:-aucune carte}"
echo "Vulkan voit la RX 7900 XTX"

say "llama.cpp $LLAMA_TAG"
if [ ! -e "$LLAMA" ]; then
    git clone --quiet --branch $LLAMA_TAG --depth 1 -c advice.detachedHead=false \
        https://github.com/ggml-org/llama.cpp.git "$LLAMA"
fi
[ -f "$LLAMA/CMakeLists.txt" ] && [ -d "$LLAMA/.git" ] || die "$LLAMA existe mais n'est pas un dépôt llama.cpp"
if [ "$(git -C "$LLAMA" rev-parse HEAD)" != $LLAMA_COMMIT ]; then
    [ -z "$(git -C "$LLAMA" status --porcelain --untracked-files=no)" ] || die "$LLAMA contient des modifications"
    git -C "$LLAMA" fetch --quiet --depth 1 origin tag $LLAMA_TAG
    git -C "$LLAMA" -c advice.detachedHead=false checkout --quiet $LLAMA_TAG
fi
[ "$(git -C "$LLAMA" rev-parse HEAD)" = $LLAMA_COMMIT ] || die "le commit ne correspond pas à $LLAMA_TAG"
echo "commit $LLAMA_COMMIT"

say "Compilation"
wanted="$LLAMA_COMMIT ${OPTIONS[*]}"
if [ -x "$SERVER" ] && [ "$(cat "$STAMP" 2>/dev/null)" = "$wanted" ]; then
    echo "déjà compilé, rien à faire"
else
    free=$(df --output=avail -BG "$LLAMA" | tail -1 | tr -dc 0-9)
    [ "$free" -ge $NEEDED_GB ] || die "$free Go libres, il en faut $NEEDED_GB"
    rm -f "$STAMP"
    cmake -S "$LLAMA" -B "$BUILD" -G Ninja "${OPTIONS[@]}" >/dev/null
    nice cmake --build "$BUILD" --target llama-server
    echo "$wanted" >"$STAMP"
fi

say "Carte vue par llama-server"
found=$("$SERVER" --list-devices 2>/dev/null)
echo "$found"
grep -q "Vulkan0: .*RX 7900 XTX" <<<"$found" || die "llama-server ne voit pas la RX 7900 XTX"
