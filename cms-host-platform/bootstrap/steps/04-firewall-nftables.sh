#!/usr/bin/env bash
# ==============================================================================
# 04-firewall-nftables.sh - firewalld (22/80/443 + WireGuard) + table nftables
# dédiée cms_tenant_isolation (JAMAIS de flush ruleset, After=firewalld).
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

configure_firewalld() {
    systemctl enable --now firewalld
    local ports=("22/tcp" "80/tcp" "443/tcp")
    if [[ "${ENABLE_ADMIN_VPN:-true}" == "true" ]]; then
        ports+=("${WG_LISTEN_PORT:-51820}/udp")
    fi
    local p
    for p in "${ports[@]}"; do
        firewall-cmd --permanent --add-port="$p" >/dev/null 2>&1 || true
    done
    if [[ -n "${ADMIN_ALLOWED_IPS:-}" ]]; then
        firewall-cmd --permanent --add-rich-rule="rule family=ipv4 port port=9090 protocol=tcp accept" \
            >/dev/null 2>&1 || true
        local ip
        IFS=',' read -ra IPS <<< "$ADMIN_ALLOWED_IPS"
        for ip in "${IPS[@]}"; do
            ip="$(echo "$ip" | xargs)"
            [[ -n "$ip" ]] && firewall-cmd --permanent \
                --add-rich-rule="rule family=ipv4 source address=${ip} port port=9090 protocol=tcp accept" \
                >/dev/null 2>&1 || true
        done
    fi
    firewall-cmd --reload
    log_success "firewalld configuré (22/80/443${ENABLE_ADMIN_VPN:+ + WG udp})."
}

install_nft_isolation() {
    local block_submission="${BLOCK_SMTP_SUBMISSION:-false}"
    local nft_file="${PROJECT_DIR}/bootstrap/firewall/tenant-isolation.nft"
    local rendered=/etc/cms-platform/tenant-isolation.nft
    local host_ip smtp_rule
    host_ip="$(get_env_or_default NODE_PUBLIC_IP "$(curl -s --max-time 5 https://api.ipify.org || echo 127.0.0.1)")"
    if [[ "$block_submission" == "true" ]]; then
        smtp_rule="meta skuid >= 10000 tcp dport { 465, 587 } drop"
    else
        smtp_rule="# BLOCK_SMTP_SUBMISSION=false : 465/587 autorisés (relais SMTP authentifiés)."
    fi
    ensure_dir /etc/cms-platform 750
    sed -e "s|@HOST_PUBLIC_IP@|${host_ip}|g" \
        -e "s|@SMTP_SUBMISSION_RULE@|${smtp_rule}|g" \
        "$nft_file" > "$rendered"
    chmod 640 "$rendered"
    install_file_idempotent "${PROJECT_DIR}/bootstrap/systemd/cms-tenant-isolation.service" \
        /etc/systemd/system/cms-tenant-isolation.service 644
    systemctl daemon-reload
    systemctl enable --now cms-tenant-isolation.service
    log_success "Table inet cms_tenant_isolation chargée (service systemd actif)."
}

main() {
    configure_firewalld
    install_nft_isolation
    log_success "Étape 04 terminée."
}

main "$@"
