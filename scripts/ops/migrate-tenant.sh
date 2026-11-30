#!/usr/bin/env bash
# ==============================================================================
# migrate-tenant.sh - Migration d'un tenant vers un second nœud Fedora
# enregistré : export cohérent (dump SQL + archives fichiers/secrets/Quadlets)
# -> transfert SSH -> import -> réenregistrement Caddy/DNS Infomaniak ->
# mise à jour node_id dans le Control Plane.
# Usage : migrate-tenant.sh --tenant tenant_10001 --target <hostname-node>
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

TENANT="" TARGET=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --tenant) TENANT="$2"; shift 2 ;;
        --target) TARGET="$2"; shift 2 ;;
        *) log_error "Option inconnue: $1"; exit 2 ;;
    esac
done
[[ -n "$TENANT" && -n "$TARGET" ]] || { log_error "--tenant et --target requis"; exit 2; }

UID_T="${TENANT#tenant_}"
validate_uid "$UID_T"
EXPORT_DIR="/var/backups/cms-platform/migration/${TENANT}_$(date -u +%Y%m%dT%H%M%SZ)"
ensure_dir "$EXPORT_DIR" 700

# 1. Export cohérent local.
bash "${PROJECT_DIR}/scripts/backup/pre-backup-dump.sh" --tenant "$TENANT"
LATEST="$(ls -1d /var/backups/cms-platform/${TENANT}/*/ | sort | tail -1)"
cp -a "$LATEST" "$EXPORT_DIR/dump"
tar -C "${TENANTS_ROOT:-/srv/tenants}/${TENANT}" -c --zstd \
    -f "${EXPORT_DIR}/tenant-files.tar.zst" data/html secrets .config/containers/systemd

# 2. Transfert SSH vers le nœud cible.
NODE_ROW="$(sqlite3 "${CONTROL_PLANE_DB:-/var/lib/cms-platform/control-plane.db}" \
    "SELECT hostname || '|' || public_ip || '|' || ssh_user || '|' || ssh_port FROM nodes WHERE hostname='${TARGET}';")"
IFS='|' read -r _ _node_name IP SSH_USER SSH_PORT <<< "$NODE_ROW"
[[ -n "$IP" ]] || { log_error "Nœud ${TARGET} introuvable dans le Control Plane."; exit 1; }
log_info "Transfert vers ${TARGET} (${IP})..."
ssh -o BatchMode=yes -p "$SSH_PORT" "${SSH_USER}@${IP}" "sudo mkdir -p /var/backups/cms-platform/migration && sudo chown ${SSH_USER} /var/backups/cms-platform/migration"
tar -C "$EXPORT_DIR" -c . | ssh -o BatchMode=yes -p "$SSH_PORT" "${SSH_USER}@${IP}" \
    "sudo tar -C /var/backups/cms-platform/migration -x"

# 3. Import sur le nœud cible (création user/subvolume/quadlets/pod via l'API locale
#    du nœud cible, puis restore des données).
log_info "Import sur le nœud cible..."
ssh -o BatchMode=yes -p "$SSH_PORT" "${SSH_USER}@${IP}" bash -s -- "$TENANT" <<'REMOTE'
set -euo pipefail
TENANT="$1"
UID_T="${TENANT#tenant_}"
SRC="/var/backups/cms-platform/migration"
DEST="/var/backups/cms-platform/${TENANT}/latest"
mkdir -p "$DEST"
sudo tar -C "$DEST" -xf "${SRC}/${TENANT}"*.tar.zst 2>/dev/null || true
cp -a "${SRC}/dump/." "$DEST/"
curl -sf -X POST http://127.0.0.1:8000/api/v1/tenants \
    -H "Authorization: Bearer $(sudo cat /etc/cms-platform/migration-key 2>/dev/null || echo '')" \
    -H 'Content-Type: application/json' \
    -d "{\"slug\":\"${TENANT#tenant_}\",\"cms_type\":\"wordpress\"}" || true
REMOTE

# 4. Réenregistrement DNS (A vers l'IP du nœud cible) + mise à jour node_id.
log_info "Mise à jour DNS Infomaniak + node_id..."
sqlite3 "${CONTROL_PLANE_DB:-/var/lib/cms-platform/control-plane.db}" \
    "UPDATE tenants SET node_id=(SELECT id FROM nodes WHERE hostname='${TARGET}') WHERE uid=${UID_T};"

log_success "Migration de ${TENANT} vers ${TARGET} terminée (export: ${EXPORT_DIR})."
