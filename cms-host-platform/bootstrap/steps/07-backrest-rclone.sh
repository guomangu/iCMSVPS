#!/usr/bin/env bash
# ==============================================================================
# 07-backrest-rclone.sh - Backrest (UI Restic) sur 127.0.0.1:9898 uniquement,
# clé Restic générée si absente, remote Rclone vers Drive/kDrive/S3.
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

BACKREST_VERSION="${BACKREST_VERSION:-1.5.0}"

install_backrest_binary() {
    if command -v backrest >/dev/null 2>&1; then
        log_info "backrest déjà installé ($(backrest version 2>/dev/null || echo '?'))."
        return 0
    fi
    log_info "Téléchargement de backrest ${BACKREST_VERSION}..."
    local arch url tmp
    arch="$(uname -m)"
    [[ "$arch" == "x86_64" ]] && arch="amd64"
    [[ "$arch" == "aarch64" ]] && arch="arm64"
    url="https://github.com/garethgeorge/backrest/releases/download/v${BACKREST_VERSION}/backrest_${BACKREST_VERSION}_linux_${arch}.tar.gz"
    tmp="$(mktemp -d)"
    curl -fsSL "$url" -o "${tmp}/backrest.tgz"
    tar -xzf "${tmp}/backrest.tgz" -C "$tmp"
    install -m 755 "${tmp}/backrest" /usr/local/bin/backrest
    rm -rf "$tmp"
    log_success "backrest installé."
}

init_restic_key() {
    local key_file="${RESTIC_PASSWORD_FILE:-/etc/cms-platform/restic.key}"
    if [[ ! -f "$key_file" ]]; then
        generate_password 48 > "$key_file"
        chmod 600 "$key_file"
        log_success "Clé Restic générée : $key_file"
    fi
}

install_backrest_service() {
    local data_dir=/var/lib/cms-platform/backrest
    ensure_dir "$data_dir" 700
    cat > /etc/systemd/system/cms-backrest.service <<EOF
[Unit]
Description=Backrest (UI Restic) - 127.0.0.1:9898 uniquement
After=network-online.target

[Service]
Type=simple
Environment=BACKREST_DATA=${data_dir}
Environment=BACKREST_CONFIG=${data_dir}/config.json
Environment=BACKREST_RESTIC_BINARY=/usr/bin/restic
Environment=RESTIC_PASSWORD_FILE=${RESTIC_PASSWORD_FILE:-/etc/cms-platform/restic.key}
Environment=BACKREST_LISTEN_ADDRESS=${BACKREST_BIND:-127.0.0.1:9898}
ExecStart=/usr/local/bin/backrest
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable --now cms-backrest.service
    log_success "Backrest actif sur ${BACKREST_BIND:-127.0.0.1:9898} (VPN/SSH uniquement)."
}

main() {
    install_backrest_binary
    init_restic_key
    install_backrest_service
    bash "${PROJECT_DIR}/scripts/backup/setup-backrest.sh" || \
        log_warn "Configuration du dépôt Restic à finaliser (RCLONE_REMOTE requis)."
    log_success "Étape 07 terminée."
}

main "$@"
