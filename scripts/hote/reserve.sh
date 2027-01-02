#!/bin/sh
# AF-44 : à lancer en root SUR L'HÔTE Proxmox (pas dans le container), chaque heure (animeforge-reserve.timer).
# Rend à la réserve la place libérée par le container, lit son remplissage réel et l'écrit dans le container,
# où AnimeForge le lit. Au moindre échec : rien n'est écrit, l'ancien chiffre vieillit et le site devient prudent.
# « --essai » : lit lvs, essaie « pct exec », affiche ce qui serait écrit ; ni fstrim ni écriture. Commencer par là.
# NON VÉRIFIÉ dans la documentation officielle : le « -- » de « pct exec ».
# Réglages : CTID (400), POOL (pve/data), DEST (/var/lib/animeforge/reserve.json).
# NON ESSAYÉ sur un vrai hôte : essayé seulement avec de faux pct et lvs (tests/test_reserve.py).
set -eu
export LC_ALL=C
CTID=${CTID:-400}
POOL=${POOL:-pve/data}
DEST=${DEST:-/var/lib/animeforge/reserve.json}
LOCK=${LOCK:-/run/animeforge-reserve.lock}

die() { echo "animeforge-reserve : $*" >&2; exit 1; }

trial=
case "${1:-}" in
    "") ;;
    --essai) trial=1 ;;
    *) die "option inconnue : $1 (seule : --essai)" ;;
esac

exec 9>"$LOCK" || die "verrou impossible : $LOCK"
flock -n 9 || die "un autre passage est en cours : rien fait"

# La place d'abord : le chiffre lu ensuite en tient compte. Un échec n'empêche pas de lire le chiffre.
status=0
if [ -z "$trial" ]; then
    pct fstrim "$CTID" || { echo "animeforge-reserve : « pct fstrim $CTID » a échoué" >&2; status=1; }
fi

now=$(date +%s)
found=$(lvs --noheadings --units b --nosuffix --separator , -o lv_size,data_percent,metadata_percent "$POOL") \
    || die "« lvs $POOL » a échoué : aucun chiffre écrit"
found=$(printf '%s' "$found" | tr -d ' ')
# Une réserve, une ligne : à plusieurs, on ne choisit pas.
[ "$(printf '%s\n' "$found" | wc -l)" -eq 1 ] || die "lvs a répondu plusieurs lignes : « $found » : aucun chiffre écrit"
printf '%s\n' "$found" | grep -Eqx '[0-9]+,[0-9]+(\.[0-9]+)?,[0-9]+(\.[0-9]+)?' \
    || die "réponse de lvs inattendue : « $found » : aucun chiffre écrit"
IFS=, read -r size data meta <<END
$found
END
# Des bornes aussi : un volume qui n'est pas une réserve répondrait autre chose.
awk -v s="$size" -v d="$data" -v m="$meta" 'BEGIN { exit !(s > 0 && d <= 100 && m <= 100) }' \
    || die "chiffres de lvs hors bornes : « $found » : aucun chiffre écrit"

line=$(printf '{"version":1,"time":%s,"size_bytes":%s,"data_percent":%s,"meta_percent":%s}' \
    "$now" "$size" "$data" "$meta")

# Sans effet : si cette forme de « pct exec » ne marche pas, on s'arrête avant d'écrire quoi que ce soit.
pct exec "$CTID" -- true || die "« pct exec $CTID -- true » a échoué (container arrêté, ou syntaxe refusée) : rien n'est écrit"
if [ -n "$trial" ]; then
    echo "animeforge-reserve, essai : rien n'est écrit. Écrirait dans $DEST du container $CTID :"
    echo "$line"
    exit 0
fi

file=$(mktemp) || die "fichier temporaire impossible"
trap 'rm -f "$file"' EXIT
printf '%s\n' "$line" > "$file"

# Posé à côté puis renommé : le site ne lit jamais un fichier à moitié écrit.
pct exec "$CTID" -- mkdir -p "$(dirname "$DEST")" || die "dossier impossible dans le container $CTID"
pct push "$CTID" "$file" "$DEST.new" --perms 0644 || die "« pct push » a échoué (container $CTID arrêté ?)"
pct exec "$CTID" -- mv -f "$DEST.new" "$DEST" || die "renommage impossible dans le container $CTID"
echo "animeforge-reserve : réserve remplie à $data % (métadonnées $meta %)"
exit "$status"
