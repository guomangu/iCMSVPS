#!/usr/bin/env bash
# ==============================================================================
# 04b-fail2ban-nftables.sh - Défense active FRUGALE : fail2ban branché
# nativement sur nftables (banaction nftables-multiport, empreinte RAM faible,
# AUCUNE stack monitoring lourde). + timer systemd du healthcheck.
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

install_fail2ban() {
    if ! command -v fail2ban-server >/dev/null 2>&1; then
        dnf install -y fail2ban >/dev/null
    fi
    ensure_dir /etc/fail2ban/jail.d 755
    cat > /etc/fail2ban/jail.d/cms-platform.local <<EOF
# Plateforme CMS multi-tenant : bannissement via nftables (table dédiée fail2ban).
[DEFAULT]
banaction = nftables-multiport
banaction_allports = nftables-allports
backend = systemd
ignoreip = 127.0.0.1/8 ${ADMIN_ALLOWED_IPS:-}

[sshd]
enabled = true
maxretry = ${FAIL2BAN_MAXRETRY:-5}
findtime = ${FAIL2BAN_FINDTIME:-10m}
bantime = ${FAIL2BAN_BANTIME:-1h}

# Control Plane (loopback, derrière Caddy) : rafales de 401 sur api.<ROOT_DOMAIN>
[cms-api]
enabled = true
port = http,https
filter = cms-api
backend = systemd
logpath = _SYSTEMD_UNIT=cms-control-plane.service
maxretry = 10
findtime = 10m
bantime = 1h
EOF
    cat > /etc/fail2ban/filter.d/cms-api.conf <<'EOF'
[Definition]
failregex = ^.*" 401 ".*remote_addr=<HOST>.*$
            ^.*Unauthorized.*<HOST>.*$
ignoreregex =
EOF
    systemctl enable --now fail2ban.service
    log_success "fail2ban actif (banaction nftables-multiport, jails sshd + cms-api)."
}

install_healthcheck_timer() {
    install_file_idempotent "${PROJECT_DIR}/bootstrap/systemd/cms-healthcheck.service" \
        /etc/systemd/system/cms-healthcheck.service 644
    install_file_idempotent "${PROJECT_DIR}/bootstrap/systemd/cms-healthcheck.timer" \
        /etc/systemd/system/cms-healthcheck.timer 644
    systemctl daemon-reload
    systemctl enable --now cms-healthcheck.timer
    log_success "Timer healthcheck actif (toutes les ${HEALTHCHECK_INTERVAL_MIN:-10} min)."
}

main() {
    install_fail2ban
    install_healthcheck_timer
    log_success "Étape 04b terminée."
}

main "$@"
