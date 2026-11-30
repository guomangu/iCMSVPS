#!/usr/bin/env bash
# ==============================================================================
# 06-wireguard-admin.sh - VPN d'administration (wg-easy, repris d'iVPS),
# activé par défaut via ENABLE_ADMIN_VPN=true. Cockpit/Backrest/MCP ne sont
# accessibles que via ce VPN (ou ADMIN_ALLOWED_IPS).
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

WG_DATA_DIR="${WG_DATA_DIR:-/var/lib/cms-platform/wireguard}"

install_wireguard() {
    if [[ "${ENABLE_ADMIN_VPN:-true}" != "true" ]]; then
        log_warn "ENABLE_ADMIN_VPN=false : VPN d'administration désactivé."
        return 0
    fi

    ensure_dir "$WG_DATA_DIR" 700
    install_file_idempotent "${PROJECT_DIR}/bootstrap/wireguard/modules-load.conf" \
        /etc/modules-load.d/cms-wireguard.conf 644
    install_file_idempotent "${PROJECT_DIR}/bootstrap/wireguard/sysctl.conf" \
        /etc/sysctl.d/99-cms-wireguard.conf 644
    sysctl --system >/dev/null

    local env_file=/etc/cms-platform/wireguard.env
    {
        echo "WG_IMAGE=${WG_IMAGE:-ghcr.io/wg-easy/wg-easy:15}"
        echo "WG_LISTEN_PORT=${WG_LISTEN_PORT:-51820}"
        echo "WG_TUNNEL_CIDR=${WG_TUNNEL_CIDR:-10.8.0.0/24}"
        echo "WG_DNS=${WG_DNS:-1.1.1.1}"
        echo "WG_ALLOWED_IPS=${WG_ALLOWED_IPS:-0.0.0.0/0,::/0}"
        echo "WG_INIT_HOST=${WG_INIT_HOST:-$(curl -s --max-time 5 https://api.ipify.org || true)}"
    } > "$env_file"
    chmod 600 "$env_file"

    local quadlet=/etc/containers/systemd/cms-wireguard.container
    sed -e "s|@WG_IMAGE@|${WG_IMAGE:-ghcr.io/wg-easy/wg-easy:15}|g" \
        -e "s|@WG_ENV_FILE@|${env_file}|g" \
        -e "s|@WG_DATA_DIR@|${WG_DATA_DIR}|g" \
        "${PROJECT_DIR}/bootstrap/wireguard/wg-easy.container.in" > "$quadlet"
    chmod 644 "$quadlet"

    systemctl daemon-reload
    systemctl enable --now cms-wireguard.service
    log_success "VPN d'administration WireGuard actif (UDP ${WG_LISTEN_PORT:-51820})."
}

main() {
    install_wireguard
    log_success "Étape 06 terminée."
}

main "$@"
