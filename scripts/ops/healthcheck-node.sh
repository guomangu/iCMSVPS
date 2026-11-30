#!/usr/bin/env bash
# ==============================================================================
# healthcheck-node.sh - Vérifie tous les invariants du nœud et affiche le
# récapitulatif des URLs. Code de sortie non nul si un check échoue.
# Avec --alert : envoie une alerte concise vers ALERT_WEBHOOK_URL (optionnel,
# anti-spam via fichier d'état dans /run) uniquement en cas de changement
# d'état. Sans ALERT_WEBHOOK_URL, journalise proprement dans journald.
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

ALERT_MODE=0
for arg in "$@"; do
    [[ "$arg" == "--alert" ]] && ALERT_MODE=1
done

FAILURES=0

check() {
    local label="$1"
    shift
    if "$@" >/dev/null 2>&1; then
        log_success "$label"
    else
        log_error "ÉCHEC: $label"
        FAILURES=$((FAILURES + 1))
    fi
}

maybe_alert() {
    local msg="$1"
    if [[ "$ALERT_MODE" != "1" ]]; then
        return 0
    fi
    if [[ -z "${ALERT_WEBHOOK_URL:-}" ]]; then
        logger -t cms-healthcheck "$msg"
        return 0
    fi
    local state_file=/run/cms-healthcheck.state
    local state="${FAILURES}"
    local prev=""
    [[ -f "$state_file" ]] && prev="$(cat "$state_file")"
    if [[ "$prev" == "$state" ]]; then
        return 0
    fi
    echo "$state" > "$state_file"
    curl -sf --max-time 10 -X POST "$ALERT_WEBHOOK_URL" \
        -H 'Content-Type: application/json' \
        -d "{\"text\":\"[cms-platform] ${msg}\"}" >/dev/null 2>&1 \
        || logger -t cms-healthcheck "webhook injoignable, alerte journalisée: $msg"
}

check "SELinux Enforcing" bash -c "[[ \$(getenforce) == Enforcing ]]"
check "fcontext /srv/tenants (équivalence /home)" \
    bash -c "semanage fcontext -l | grep -q '^${TENANTS_ROOT:-/srv/tenants} '"
check "Montage Btrfs /srv/tenants" mountpoint -q "${TENANTS_ROOT:-/srv/tenants}"
check "Quotas Btrfs actifs" btrfs quota show "${TENANTS_ROOT:-/srv/tenants}"
check "cgroups v2 délégués" grep -q "Delegate=" /etc/systemd/system/user@.service.d/cms-platform.conf
check "storage.conf overlay + shared store" \
    bash -c "grep -q 'driver = \"overlay\"' /etc/containers/storage.conf && grep -q additionalimagestores /etc/containers/storage.conf"
check "firewalld actif" systemctl is-active firewalld
check "Table nft cms_tenant_isolation" nft list table inet cms_tenant_isolation
check "Service cms-tenant-isolation actif" systemctl is-active cms-tenant-isolation.service
check "Caddy actif" systemctl is-active caddy.service
check "Caddy Admin API 127.0.0.1:2019" curl -sf http://127.0.0.1:2019/config/
check "Control Plane /health" curl -sf http://127.0.0.1:8000/health
check "Worker cms-worker actif" systemctl is-active cms-worker.service
check "MCP 127.0.0.1:8001 (loopback)" bash -c "ss -tln | grep -q '127.0.0.1:8001'"
check "Backrest 127.0.0.1:9898 (loopback)" bash -c "ss -tln | grep -q '${BACKREST_BIND:-127.0.0.1:9898}'"
check "fail2ban actif (banaction nftables)" systemctl is-active fail2ban.service
check "Cockpit socket" systemctl is-active cockpit.socket
check "dnf-automatic.timer" systemctl is-active dnf-automatic.timer
if [[ "${ENABLE_ADMIN_VPN:-true}" == "true" ]]; then
    check "WireGuard admin actif" systemctl is-active cms-wireguard.service
fi
check "FOSSBilling (user fossbilling)" \
    bash -c "sudo -u ${FOSSBILLING_USER:-fossbilling} env XDG_RUNTIME_DIR=/run/user/\$(id -u ${FOSSBILLING_USER:-fossbilling}) systemctl --user is-active fossbilling-app.service"
check "Aucun conteneur client en root" \
    bash -c "! podman ps --format '{{.Names}}' 2>/dev/null | grep -q '^cms-'"

# --- Espace disque Btrfs (échec si < 10 % libre) -------------------------------
btrfs_free_pct() {
    btrfs filesystem usage "${TENANTS_ROOT:-/srv/tenants}" 2>/dev/null \
        | awk '/Free \(estimated\):/{f=1} f&&/Device size:/{} f{print; exit}' \
        | grep -oE '[0-9]+%' | tr -d '%'
}
FREE_PCT="$(btrfs_free_pct || true)"
if [[ -z "${FREE_PCT:-}" ]]; then
    FREE_PCT="$(btrfs filesystem usage "${TENANTS_ROOT:-/srv/tenants}" 2>/dev/null | awk '/Free \(estimated\)/{getline; print}' | grep -oE '[0-9]+(\.[0-9]+)?' | head -1)"
fi
if [[ -n "${FREE_PCT:-}" && "${FREE_PCT%.*}" -lt 10 ]]; then
    check "Espace Btrfs suffisant (${FREE_PCT}% libre)" false
else
    check "Espace Btrfs suffisant (${FREE_PCT:-?}%)" true
fi

# --- Fraîcheur du dernier snapshot Restic (échec si > 26 h) ----------------------
restic_age_hours() {
    if [[ -z "${RCLONE_REMOTE:-}" || ! -f "${RESTIC_PASSWORD_FILE:-/etc/cms-platform/restic.key}" ]]; then
        echo "999"
        return
    fi
    local t
    t="$(RESTIC_REPOSITORY="rclone:${RCLONE_REMOTE}:/backups/cms-platform" \
        RESTIC_PASSWORD_FILE="${RESTIC_PASSWORD_FILE:-/etc/cms-platform/restic.key}" \
        restic snapshots --latest 1 --json 2>/dev/null | jq -r '.[0].time // empty')"
    [[ -n "$t" ]] || { echo "999"; return; }
    echo "$(( ($(date -u +%s) - $(date -u -d "$t" +%s)) / 3600 ))"
}
RESTIC_AGE="$(restic_age_hours)"
if [[ "$RESTIC_AGE" -gt 26 ]]; then
    check "Dernier snapshot Restic récent (< 26 h, âge: ${RESTIC_AGE} h)" false
else
    check "Dernier snapshot Restic récent (< 26 h, âge: ${RESTIC_AGE} h)" true
fi

echo
log_info "=== Récapitulatif des URLs ==="
domain="${ROOT_DOMAIN:-votre-domaine}"
echo "  - Billing (FOSSBilling) : https://billing.${domain}"
echo "  - API Control Plane     : https://api.${domain}/docs (Bearer)"
echo "  - Sites tenants         : https://<slug>.${domain}"
echo "  - Admin (VPN WireGuard) : Cockpit :9090, Backrest :9898, MCP :8001"

if [[ "$FAILURES" -gt 0 ]]; then
    log_error "${FAILURES} vérification(s) en échec."
    maybe_alert "DEGRADED: ${FAILURES} échec(s) de healthcheck sur $(hostname)"
    exit 1
fi
log_success "Tous les contrôles sont au vert."
maybe_alert "OK: nœud $(hostname), tous les contrôles au vert"
