#!/usr/bin/env bash
# Installe ComfyUI et PyTorch ROCm, puis le service systemd. Peut être relancé sans risque :
# ce qui est déjà en place est gardé, et le service ne redémarre que si quelque chose a changé.
set -euo pipefail

COMFY_TAG=v0.50.0
COMFY_COMMIT=908b255d84823bcd8449ce149bdd1ef3706a6490
TORCH=2.14.1 TORCHVISION=0.29.1 TORCHAUDIO=2.11.0
ROCM_INDEX=https://download.pytorch.org/whl/rocm7.2 # docs/installation.md de ComfyUI v0.50.0
COMFY=/home/forge/ComfyUI
BASE=/srv/models/comfyui
NEEDED_GB=25 # pic pendant l'installation de PyTorch
URL=http://127.0.0.1:8188/api/system_stats
UNIT=/etc/systemd/system/comfyui.service
LOCK="$(cd "$(dirname "$0")" && pwd)/comfyui-constraints.txt"
PY=$COMFY/venv/bin/python

say() { printf '\n== %s\n' "$*"; }
die() { echo "ERREUR : $*" >&2; exit 1; }
changed=0

say "Vérifications"
[ "$(id -un)" = forge ] || die "à lancer en tant que forge, sans sudo"
for device in /dev/kfd /dev/dri/renderD128; do
    [ -r $device ] && [ -w $device ] || die "forge n'a pas accès à $device"
done
[ -w /srv/models ] || die "/srv/models n'est pas accessible en écriture"
echo "utilisateur forge, GPU accessible"

if ! dpkg -s libatomic1 >/dev/null 2>&1; then # PyTorch ROCm en a besoin
    sudo apt-get update -qq
    sudo apt-get install -y -qq libatomic1 >/dev/null
fi

say "ComfyUI $COMFY_TAG"
if [ ! -e "$COMFY" ]; then
    git clone --quiet --branch $COMFY_TAG --depth 1 https://github.com/Comfy-Org/ComfyUI.git "$COMFY" \
        -c advice.detachedHead=false
    changed=1
fi
[ -f "$COMFY/main.py" ] && [ -d "$COMFY/.git" ] || die "$COMFY existe mais n'est pas un dépôt ComfyUI"
if [ "$(git -C "$COMFY" rev-parse HEAD)" != $COMFY_COMMIT ]; then
    [ -z "$(git -C "$COMFY" status --porcelain --untracked-files=no)" ] || die "$COMFY contient des modifications"
    git -C "$COMFY" fetch --quiet --depth 1 origin tag $COMFY_TAG
    git -C "$COMFY" -c advice.detachedHead=false checkout --quiet $COMFY_TAG
    changed=1
fi
[ "$(git -C "$COMFY" rev-parse HEAD)" = $COMFY_COMMIT ] || die "le commit ne correspond pas à $COMFY_TAG"
echo "commit $COMFY_COMMIT"

say "PyTorch $TORCH, ROCm 7.2"
[ -x "$PY" ] || python3 -m venv "$COMFY/venv"
packages() { "$PY" -m pip freeze --disable-pip-version-check; }
before=$(packages)
if ! grep -qx "torch==$TORCH+rocm7.2" <<<"$before"; then
    free=$(df --output=avail -BG "$COMFY" | tail -1 | tr -dc 0-9)
    [ "$free" -ge $NEEDED_GB ] || die "$free Go libres, il en faut $NEEDED_GB"
fi
pip_install() { "$PY" -m pip install --disable-pip-version-check --no-cache-dir --quiet "$@"; }
pip_install --index-url $ROCM_INDEX torch==$TORCH torchvision==$TORCHVISION torchaudio==$TORCHAUDIO
constraints=()
[ -f "$LOCK" ] && constraints=(-c "$LOCK")
# PyTorch ROCm est déjà là : la version figée empêche pip de le remplacer par la version CUDA.
pip_install -r "$COMFY/requirements.txt" "${constraints[@]}" --extra-index-url $ROCM_INDEX
after=$(packages)
grep -qx "torch==$TORCH+rocm7.2" <<<"$after" || die "PyTorch ROCm a été remplacé"
if [ "$before" != "$after" ]; then changed=1; fi
"$PY" -m pip check --disable-pip-version-check
"$PY" - <<'PYTHON'
import torch
assert torch.cuda.is_available(), "PyTorch ne voit pas le GPU"
a = torch.randn(2048, 2048, device="cuda")
error = ((a @ a).cpu() - a.cpu() @ a.cpu()).abs().max().item()
assert error < 0.05, f"calcul faux : écart {error}"
print(torch.__version__, "|", torch.cuda.get_device_name(0), "| écart GPU/CPU", f"{error:.1e}")
PYTHON

say "Dossiers et service"
mkdir -p "$BASE"/{models,input,output,temp,user,custom_nodes}
unit=$(cat <<EOF
# Écrit par animeforge/scripts/install-comfyui.sh
[Unit]
Description=ComfyUI (AnimeForge)
After=network.target
RequiresMountsFor=$BASE

[Service]
User=forge
WorkingDirectory=$COMFY
# Les gros blocs sont rendus au système dès leur libération. Sinon, la libc garde plus de 20 Go après une vidéo.
Environment=MALLOC_MMAP_THRESHOLD_=1048576 MALLOC_TRIM_THRESHOLD_=1048576
ExecStart=$PY main.py --listen 127.0.0.1 --port 8188 --base-directory $BASE --offline
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
)
if [ "$(cat $UNIT 2>/dev/null)" != "$unit" ]; then
    sudo tee $UNIT >/dev/null <<<"$unit"
    sudo systemctl daemon-reload
    changed=1
fi
sudo systemctl enable --quiet comfyui
if [ $changed = 1 ]; then
    sudo systemctl restart comfyui
else
    echo "rien n'a changé, service laissé en l'état"
    sudo systemctl start comfyui
fi
for _ in $(seq 60); do
    if stats=$(curl -sf $URL); then
        echo "$stats"
        exit 0
    fi
    sleep 2
done
die "ComfyUI ne répond pas : journalctl -u comfyui -n 50"
