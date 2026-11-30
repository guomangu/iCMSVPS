#!/usr/bin/env bash
# ==============================================================================
# healthcheck-node.sh - Vérifie tous les invariants du nœud et affiche le
# récapitulatif des URLs. Code de sortie non nul si un check échoue.
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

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

check "SELinux Enforcing" bash -c "[[ \$(getenforce) == Enforcing ]]"
check "fcontext /srv/tenants (équivalence /home)" \
    bash -c "semanage fcontext -l | grep -q '^${TENANTS_ROOT:-/srv/tenants} '"
check "Montage Btrfs /srv/tenants" mountpoint -q "${TENANTS_ROOT:-/srv/tenants}"
check "Quotas Btrfs actifs" btrfs quota show "${TENANTS_ROOT:-/srv/tenants}"
check "cgroups v2 délégués" grep -q "Delegate=" /etc/systemd/system/user@.service.d/cms-host-platform.conf
check "storage.conf overlay + shared store" \
    bash -c "grep -q 'driver = \"overlay\"' /etc/containers/storage.conf && grep -q additionalimagestores /etc/containers/storage.conf"
check "firewalld actif" systemctl is-active firewalld
check "Table nft cms_tenant_isolation" nft list table inet cms_tenant_isolation
check "Service cms-tenant-isolation actif" systemctl is-active cms-tenant-isolation.service
check "Caddy actif" systemctl is-active caddy.service
check "Caddy Admin API 127.0.0.1:2019" curl -sf http://127.0.0.1:2019/config/
check "Control Plane /health" curl -sf http://127.0.0.1:8000/health
check "MCP 127.0.0.1:8001 (loopback)" bash -c "ss -tln | grep -q '127.0.0.1:8001'"
check "Backrest 127.0.0.1:9898 (loopback)" bash -c "ss -tln | grep -q '${BACKREST_BIND:-127.0.0.1:9898}'"
check "Cockpit socket" systemctl is-active cockpit.socket
check "dnf-automatic.timer" systemctl is-active dnf-automatic.timer
if [[ "${ENABLE_ADMIN_VPN:-true}" == "true" ]]; then
    check "WireGuard admin actif" systemctl is-active cms-wireguard.service
fi
check "FOSSBilling (user fossbilling)" \
    bash -c "sudo -u ${FOSSBILLING_USER:-fossbilling} env XDG_RUNTIME_DIR=/run/user/\$(id -u ${FOSSBILLING_USER:-fossbilling}) systemctl --user is-active fossbilling-app.service"
check "Aucun conteneur client en root" \
    bash -c "! podman ps --format '{{.Names}}' 2>/dev/null | grep -q '^cms-'"

echo
log_info "=== Récapitulatif des URLs ==="
domain="${ROOT_DOMAIN:-votre-domaine}"
echo "  - Billing (FOSSBilling) : https://billing.${domain}"
echo "  - API Control Plane     : https://api.${domain}/docs (Bearer)"
echo "  - Sites tenants         : https://<slug>.${domain}"
echo "  - Admin (VPN WireGuard) : Cockpit :9090, Backrest :9898, MCP :8001"

if [[ "$FAILURES" -gt 0 ]]; then
    log_error "${FAILURES} vérification(s) en échec."
    exit 1
fi
log_success "Tous les contrôles sont au vert."
