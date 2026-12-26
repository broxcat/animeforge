#!/usr/bin/env bash
# Compile l'interface et pose le service animeforge-web (HTTPS). Peut être relancé sans risque.
#   install-web.sh                     installer
#   install-web.sh --sans-retour       installer même si le retour à l'ancienne interface n'est pas possible
#   install-web.sh --verifier          compte, certificats et démarrage d'essai seulement, sans toucher au service
#   install-web.sh --preparer-retour   écrire seulement le script du retour à l'ancienne interface
#   install-web.sh --unite             afficher l'unité systemd
# Rien du service n'est touché tant que les vérifications n'ont pas réussi. Voir docs/https.md.
set -euo pipefail

NODE_VERSION=v26.15.1
NODE_SHA=382e7f8a496c242fcfa2063d23d7904cb5b0629a6cb059e26548f047511e41ae
NODE=${ANIMEFORGE_NODE:-/home/forge/node}
REPO="$(cd "$(dirname "$0")/.." && pwd)"
UNIT=/etc/systemd/system/animeforge-web.service
OLD=${ANIMEFORGE_OLD:-/home/forge/animeforge-avant-af29}
ROLLBACK=${ANIMEFORGE_ROLLBACK:-$HOME/retour-animeforge.sh}
MODE=${1:-}
case "$MODE" in ""|--sans-retour|--verifier|--preparer-retour|--unite) ;; *) echo "Option inconnue : $MODE" >&2; exit 2 ;; esac
# Le service ne reçoit pas les variables de ce terminal : l'installation vérifie ce que lui lira.
case "$MODE" in ""|--sans-retour) unset ANIMEFORGE_CONFIG_DIR ANIMEFORGE_ADDRESS ;; esac
ADDRESS=${ANIMEFORGE_ADDRESS:-192.168.0.128}
CA=${ANIMEFORGE_CONFIG_DIR:-$HOME/.config/animeforge}/tls/animeforge-ca.crt

unit_text() {  # unit_text DOSSIER
    cat <<EOF
# Écrit par animeforge/scripts/install-web.sh
[Unit]
Description=Interface web d'AnimeForge
Wants=network-online.target
After=network-online.target comfyui.service
RequiresMountsFor=/srv/projects /srv/models

[Service]
User=forge
WorkingDirectory=$1
ExecStart=$1/.venv/bin/animeforge serve
Restart=on-failure
RestartSec=5
# 78 : compte, mot de passe ou certificat manquant. Inutile de réessayer.
RestartPreventExitStatus=78
TimeoutStopSec=90
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
EOF
}

# Script autonome : le retour marche même si ce dépôt a changé ou si la nouvelle version ne démarre pas.
prepare_rollback() {
    [ -x "$OLD/.venv/bin/animeforge" ] || { echo "Retour impossible : pas de copie figée dans $OLD." >&2; return 1; }
    cat >"$ROLLBACK" <<SCRIPT
#!/usr/bin/env bash
# Remet l'ancienne interface d'AnimeForge (http, port 8080, mot de passe seul). Ne supprime aucune donnée.
set -euo pipefail
[ -x "$OLD/.venv/bin/animeforge" ] || { echo "ERREUR : la copie $OLD n'est plus là." >&2; exit 1; }
if [ ! -s "$HOME/.config/animeforge/password" ]; then
    echo "ERREUR : l'ancien mot de passe ($HOME/.config/animeforge/password) manque : l'ancienne interface" >&2
    echo "ne démarrerait pas. Rien n'a été changé. Recrée-le, puis relance : $OLD/.venv/bin/animeforge password" >&2
    exit 1
fi
sudo tee $UNIT >/dev/null <<'UNIT'
$(unit_text "$OLD")
UNIT
sudo systemctl daemon-reload
sudo systemctl reset-failed animeforge-web 2>/dev/null || true
sudo systemctl enable --quiet animeforge-web
sudo systemctl restart animeforge-web
for _ in \$(seq 30); do
    if curl -s -m 5 -o /dev/null http://localhost:8080/; then
        echo "Ancienne interface en marche : http://$ADDRESS:8080 (ancien mot de passe)."
        exit 0
    fi
    sleep 1
done
echo "ERREUR : l'ancienne interface ne répond pas : journalctl -u animeforge-web -n 50" >&2
exit 1
SCRIPT
    chmod 755 "$ROLLBACK"
    if [ ! -s "$HOME/.config/animeforge/password" ]; then
        echo "Retour impossible pour l'instant : l'ancien mot de passe ($HOME/.config/animeforge/password) manque." >&2
        echo "Recrée-le, puis relance : $OLD/.venv/bin/animeforge password" >&2
        return 1
    fi
    echo "Retour en arrière possible à tout moment : $ROLLBACK"
}

say() { printf '\n== %s\n' "$*"; }
die() { echo "ERREUR : $*" >&2; exit 1; }
[ "$(id -un)" = forge ] || die "à lancer en tant que forge, sans sudo"
if [ "$MODE" = --unite ]; then unit_text "$REPO"; exit 0; fi
if [ "$MODE" = --preparer-retour ]; then prepare_rollback; exit; fi

# Démarre la nouvelle version à côté : moteur simulé, projets jetables, ports libres.
trial() {
    local dir pid https http code=000 redirect=000
    dir=$(mktemp -d)
    read -r https http < <(python3 -c 'import socket
a, b = socket.socket(), socket.socket()
a.bind(("", 0)); b.bind(("", 0))
print(a.getsockname()[1], b.getsockname()[1])')
    ANIMEFORGE_PROJECTS="$dir/projets" ANIMEFORGE_GPU_LOCK="$dir/gpu.lock" "$REPO/.venv/bin/animeforge" serve \
        --simulate --host "$ADDRESS" --https-port "$https" --http-port "$http" >"$dir/journal" 2>&1 &
    pid=$!
    for _ in $(seq 60); do
        code=$(curl -s -m 5 -o /dev/null -w '%{http_code}' --cacert "$CA" "https://$ADDRESS:$https/api/session" || true)
        [ "$code" = 000 ] && kill -0 $pid 2>/dev/null || break
        sleep 0.5
    done
    redirect=$(curl -s -m 5 -o /dev/null -w '%{http_code}' "http://$ADDRESS:$http/" || true)
    kill $pid 2>/dev/null || true
    wait $pid 2>/dev/null || true
    if [ "$code $redirect" != "401 308" ]; then
        tail -n 20 "$dir/journal" >&2
        rm -rf "$dir"
        die "le démarrage d'essai a échoué (HTTPS $code, redirection $redirect). Le service n'a pas été touché."
    fi
    rm -rf "$dir"
    echo "Démarrage d'essai réussi."
}

ports_free() {
    local port pid listeners
    pid=$(systemctl show -p MainPID --value animeforge-web 2>/dev/null || true)
    for port in 8443 8080; do
        listeners=$(ss -ltnpH "sport = :$port")
        [ -z "$listeners" ] || { [ "${pid:-0}" != 0 ] && ! grep -qv "pid=$pid," <<<"$listeners"; } \
            || die "le port $port est déjà pris par un autre programme. Le plus probable : l'essai de l'étape 3 est encore ouvert (Ctrl+C dans son terminal). Sinon « ss -ltnp » montre qui le tient. Puis relance. Le service n'a pas été touché.${1:-}"
    done
}

checks() {
    say "Vérifications (le service n'est pas touché)"
    "$REPO/.venv/bin/animeforge" account show \
        || die "pas de compte : $REPO/.venv/bin/animeforge account create, puis relance. Le service n'a pas été touché."
    "$REPO/.venv/bin/animeforge" cert show >/dev/null \
        || die "pas de certificat : $REPO/.venv/bin/animeforge cert create, puis relance. Le service n'a pas été touché."
    ports_free
    trial
}

if [ "$MODE" = --verifier ]; then checks; exit 0; fi

if ! prepare_rollback; then
    [ "$MODE" = --sans-retour ] \
        || die "pas de retour en arrière possible : rien n'a été changé. Corrige ce qui est dit ci-dessus, ou installe quand même avec : $0 --sans-retour"
    ROLLBACK="(aucun retour préparé)"
fi

say "Serveur"
cd "$REPO"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install --quiet --disable-pip-version-check -e .
checks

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
npm run --silent build || die "l'interface ne se compile pas. Le service n'est pas redémarré ; si la page est cassée : $ROLLBACK"

# Un programme a pu prendre un port pendant la compilation.
ports_free " L'interface vient d'être recompilée : si la page de l'ancienne est cassée, $ROLLBACK"

say "Service"
unit=$(unit_text "$REPO")
if [ "$(cat $UNIT 2>/dev/null)" != "$unit" ]; then
    sudo tee $UNIT >/dev/null <<<"$unit"
    sudo systemctl daemon-reload
fi
sudo systemctl enable --quiet animeforge-web
sudo systemctl reset-failed animeforge-web 2>/dev/null || true
sudo systemctl restart animeforge-web
for _ in $(seq 30); do
    if [ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' --cacert "$CA" "https://$ADDRESS:8443/api/session" || true)" = 401 ] \
        && curl -s -m 5 -o /dev/null --cacert "$CA" --fail "https://$ADDRESS:8443/" \
        && [ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' "http://$ADDRESS:8080/" || true)" = 308 ]; then
        echo "Interface : https://$ADDRESS:8443"
        exit 0
    fi
    sleep 1
done
die "l'interface ne répond pas : journalctl -u animeforge-web -n 50. Pour revenir à l'ancienne : $ROLLBACK"
