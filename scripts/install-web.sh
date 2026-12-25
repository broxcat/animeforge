#!/usr/bin/env bash
# Compile l'interface et pose le service animeforge-web. Peut être relancé sans risque.
set -euo pipefail

NODE_VERSION=v26.15.1
NODE_SHA=382e7f8a496c242fcfa2063d23d7904cb5b0629a6cb059e26548f047511e41ae
NODE=/home/forge/node
REPO="$(cd "$(dirname "$0")/.." && pwd)"
UNIT=/etc/systemd/system/animeforge-web.service
PASSWORD=${ANIMEFORGE_PASSWORD_FILE:-$HOME/.config/animeforge/password}

say() { printf '\n== %s\n' "$*"; }
die() { echo "ERREUR : $*" >&2; exit 1; }
[ "$(id -un)" = forge ] || die "à lancer en tant que forge, sans sudo"

say "Node $NODE_VERSION (pour compiler seulement)"
if [ "$("$NODE/bin/node" --version 2>/dev/null)" != $NODE_VERSION ]; then
    [ ! -e "$NODE" ] || die "$NODE existe avec une autre version : déplace-le, puis relance"
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    name=node-$NODE_VERSION-linux-x64
    curl -fsS -o "$work/node.tar.xz" "https://nodejs.org/dist/$NODE_VERSION/$name.tar.xz"
    echo "$NODE_SHA  $work/node.tar.xz" | sha256sum --check --quiet
    tar -xJf "$work/node.tar.xz" -C "$work"
    mv "$work/$name" "$NODE"
fi
export PATH="$NODE/bin:$PATH"
node --version

say "Interface"
cd "$REPO/web"
npm ci --silent --no-audit --no-fund
npm run --silent build

say "Serveur"
cd "$REPO"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install --quiet --disable-pip-version-check -e .

say "Service"
unit=$(cat <<EOF
# Écrit par animeforge/scripts/install-web.sh
[Unit]
Description=Interface web d'AnimeForge
Wants=network-online.target
After=network-online.target comfyui.service
RequiresMountsFor=/srv/projects /srv/models

[Service]
User=forge
WorkingDirectory=$REPO
ExecStart=$REPO/.venv/bin/animeforge serve
Restart=on-failure
RestartSec=5
# 78 : aucun mot de passe choisi. Inutile de réessayer.
RestartPreventExitStatus=78
TimeoutStopSec=90
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
EOF
)
if [ "$(cat $UNIT 2>/dev/null)" != "$unit" ]; then
    sudo tee $UNIT >/dev/null <<<"$unit"
    sudo systemctl daemon-reload
fi
sudo systemctl enable --quiet animeforge-web
if [ ! -s "$PASSWORD" ]; then
    echo "Service posé, mais arrêté. Choisis un mot de passe, puis démarre-le :"
    echo "  $REPO/.venv/bin/animeforge password && sudo systemctl restart animeforge-web"
    exit 0
fi
sudo systemctl restart animeforge-web
for _ in $(seq 30); do
    if curl -s -o /dev/null http://localhost:8080/; then
        echo "Interface : http://$(hostname -I | awk '{print $1}'):8080"
        exit 0
    fi
    sleep 1
done
die "l'interface ne répond pas : journalctl -u animeforge-web -n 50"
