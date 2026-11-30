#!/usr/bin/env bash
# ==============================================================================
# setup-backrest.sh - Configuration du dépôt Restic via Rclone
# (rclone:${RCLONE_REMOTE}:/backups/cms-platform) dans la config Backrest,
# rétention par défaut, exclusions strictes (jamais /data/db brut).
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

BACKREST_DATA="${BACKREST_DATA:-/var/lib/cms-platform/backrest}"
RESTIC_PASSWORD_FILE="${RESTIC_PASSWORD_FILE:-/etc/cms-platform/restic.key}"
REPO="rclone:${RCLONE_REMOTE:?RCLONE_REMOTE requis dans .env}:/backups/cms-platform"

main() {
    ensure_dir "$BACKREST_DATA" 700
    [[ -f "$RESTIC_PASSWORD_FILE" ]] || { generate_password 48 > "$RESTIC_PASSWORD_FILE"; chmod 600 "$RESTIC_PASSWORD_FILE"; }

    export RESTIC_REPOSITORY="$REPO" RESTIC_PASSWORD_FILE
    restic snapshots >/dev/null 2>&1 || restic init >/dev/null
    log_success "Dépôt Restic initialisé/vérifié : $REPO"

    cat > "${BACKREST_DATA}/config.json" <<EOF
{
  "version": 3,
  "repos": [
    {
      "id": "cms-platform-main",
      "uri": "${REPO}",
      "passwordFile": "${RESTIC_PASSWORD_FILE}",
      "profile": "default"
    }
  ],
  "defaultRepo": "cms-platform-main",
  "defaultPlan": "cms-platform"
}
EOF
    chmod 600 "${BACKREST_DATA}/config.json"

    cat > "${BACKREST_DATA}/plans.json" <<EOF
[
  {
    "id": "cms-platform",
    "name": "cms-platform",
    "repoId": "cms-platform-main",
    "paths": ["/var/backups/cms-platform"],
    "excludes": ["**/data/db/**"],
    "retention": {"keepDaily": ${RESTIC_KEEP_DAILY:-7}, "keepWeekly": ${RESTIC_KEEP_WEEKLY:-4}, "keepMonthly": ${RESTIC_KEEP_MONTHLY:-6}},
    "schedule": {"type": "cron", "cron": "0 3 * * *"}
  }
]
EOF
    chmod 600 "${BACKREST_DATA}/plans.json"

    systemctl restart cms-backrest.service 2>/dev/null || true
    log_success "Backrest configuré (plan quotidien 03:00 UTC, rétention 7j/4w/6m)."
}

main "$@"
