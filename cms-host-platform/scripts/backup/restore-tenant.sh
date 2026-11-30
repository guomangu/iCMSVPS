#!/usr/bin/env bash
# ==============================================================================
# restore-tenant.sh - Restauration d'un tenant depuis un snapshot Restic :
# arrêt propre de app (db conservée) -> restore en staging -> vérification
# d'intégrité -> bascule atomique de data/html (restorecon -R SELinux !) ->
# réinjection du dump SQL -> redémarrage app -> attente healthcheck.
# Usage : restore-tenant.sh --tenant tenant_10001 --snapshot latest|<id>
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

RESTIC_PASSWORD_FILE="${RESTIC_PASSWORD_FILE:-/etc/cms-platform/restic.key}"
REPO="rclone:${RCLONE_REMOTE:?RCLONE_REMOTE requis}:/backups/cms-platform"
TENANT="" SNAPSHOT="latest"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --tenant) TENANT="$2"; shift 2 ;;
        --snapshot) SNAPSHOT="$2"; shift 2 ;;
        *) log_error "Option inconnue: $1"; exit 2 ;;
    esac
done

[[ -n "$TENANT" ]] || { log_error "--tenant requis"; exit 2; }
local_uid="${TENANT#tenant_}"
validate_uid "$local_uid"
USER_NAME="tenant_${local_uid}"
HOME_T="${TENANTS_ROOT:-/srv/tenants}/${TENANT}"
STAGING="$(mktemp -d /var/tmp/restore-${TENANT}.XXXXXX)"

export RESTIC_REPOSITORY="$REPO" RESTIC_PASSWORD_FILE

cleanup() { rm -rf "$STAGING"; }
trap cleanup EXIT

log_info "Restauration ${TENANT} depuis snapshot ${SNAPSHOT}..."

# 1. Arrêt propre de l'app (la db reste active pour la réinjection SQL).
sudo -u "$USER_NAME" env XDG_RUNTIME_DIR="/run/user/${local_uid}" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${local_uid}/bus" \
    systemctl --user stop cms-app.service 2>/dev/null || true

# 2. Restore Restic en staging + vérification d'intégrité.
restic restore "$SNAPSHOT" --target "$STAGING" --include "/var/backups/cms-platform/${TENANT}" 
restic check --read-data-subset=1/10 >/dev/null
LATEST="${STAGING}/var/backups/cms-platform/${TENANT}"
LATEST="$(ls -1d "${LATEST}"/*/ 2>/dev/null | sort | tail -1)"
[[ -d "$LATEST" ]] || { log_error "Snapshot introuvable dans la cible restaurée."; exit 1; }

# 3. Bascule atomique de data/html (+ restorecon -R pour SELinux).
mv "${HOME_T}/data/html" "${HOME_T}/data/html.old.$$"
mv "${LATEST}/files.tar.zst" "${STAGING}/files.tar.zst"
tar -x --zstd -f "${STAGING}/files.tar.zst" -C "${HOME_T}/data"
mv "${HOME_T}/data/html" "${HOME_T}/data/html.new" 2>/dev/null || true
if [[ -d "${HOME_T}/data/html.new" ]]; then
    rm -rf "${HOME_T}/data/html.old.$$"
    mv "${HOME_T}/data/html.new" "${HOME_T}/data/html"
else
    mv "${HOME_T}/data/html.old.$$" "${HOME_T}/data/html"
fi
restorecon -R "${HOME_T}/data/html"
chown -R "${USER_NAME}:${USER_NAME}" "${HOME_T}/data/html"

# 4. Réinjection du dump SQL à chaud.
DB_ZST="$(ls -1 "${LATEST}"/db.sql.zst 2>/dev/null || true)"
if [[ -n "$DB_ZST" ]]; then
    zstd -dc "$DB_ZST" | sudo -u "$USER_NAME" env XDG_RUNTIME_DIR="/run/user/${local_uid}" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${local_uid}/bus" \
        podman exec -i cms-db sh -c "mariadb wordpress" \
        || zstd -dc "$DB_ZST" | sudo -u "$USER_NAME" env XDG_RUNTIME_DIR="/run/user/${local_uid}" \
            DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${local_uid}/bus" \
            podman exec -i cms-db sh -c "psql -h 127.0.0.1 -U postgres"
fi

# 5. Redémarrage app + attente healthcheck.
sudo -u "$USER_NAME" env XDG_RUNTIME_DIR="/run/user/${local_uid}" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${local_uid}/bus" \
    systemctl --user start cms-app.service
i=0
until sudo -u "$USER_NAME" env XDG_RUNTIME_DIR="/run/user/${local_uid}" \
    podman exec cms-app curl -sf -o /dev/null http://127.0.0.1/ 2>/dev/null; do
    i=$((i + 1)); [[ $i -ge 45 ]] && { log_error "Healthcheck app échoué après restauration."; exit 1; }
    sleep 2
done

log_success "Tenant ${TENANT} restauré (snapshot ${SNAPSHOT})."
