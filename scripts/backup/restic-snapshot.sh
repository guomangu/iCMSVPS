#!/usr/bin/env bash
# ==============================================================================
# restic-snapshot.sh - Snapshot Restic chiffré d'un tenant (ou global) vers le
# dépôt Restic (rclone:${RCLONE_REMOTE}:/backups/cms-platform).
# Affiche le snapshot ID en dernière ligne de stdout.
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

RESTIC_PASSWORD_FILE="${RESTIC_PASSWORD_FILE:-/etc/cms-platform/restic.key}"
REPO="rclone:${RCLONE_REMOTE:?RCLONE_REMOTE requis dans .env}:/backups/cms-platform"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/cms-platform}"
TENANT=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --tenant) TENANT="$2"; shift 2 ;;
        *) log_error "Option inconnue: $1"; exit 2 ;;
    esac
done

[[ -f "$RESTIC_PASSWORD_FILE" ]] || { log_error "Clé Restic absente: $RESTIC_PASSWORD_FILE"; exit 1; }
export RESTIC_REPOSITORY="$REPO" RESTIC_PASSWORD_FILE

restic snapshots >/dev/null 2>&1 || restic init >/dev/null

if [[ -n "$TENANT" ]]; then
    uid="${TENANT#tenant_}"
    validate_uid "$uid"
    restic backup --tag "tenant=${TENANT}" "${BACKUP_DIR}/${TENANT}"
else
    restic backup --tag scope=all "$BACKUP_DIR"
fi

# Rétention par défaut : 7 quotidiens, 4 hebdo, 6 mensuels.
restic forget --keep-daily "${RESTIC_KEEP_DAILY:-7}" \
    --keep-weekly "${RESTIC_KEEP_WEEKLY:-4}" --keep-monthly "${RESTIC_KEEP_MONTHLY:-6}" \
    --prune >/dev/null

restic snapshots --latest 1 --json | jq -r '.[0].short_id'
