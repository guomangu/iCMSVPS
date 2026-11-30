#!/usr/bin/env bash
# ==============================================================================
# 01-os-packages.sh - Paquets Fedora, Cockpit, mises à jour auto de sécurité
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

install_packages() {
    log_info "Installation des paquets système..."
    dnf install -y --setopt=install_weak_deps=False \
        podman cockpit cockpit-podman cockpit-storaged \
        dnf-automatic btrfs-progs nftables firewalld \
        restic rclone sqlite python3 python3-pip python3-devel \
        jq curl tar zstd policycoreutils-python-utils \
        golang git openssl shadow-utils iproute \
        >/dev/null
    log_success "Paquets installés."
}

enable_services() {
    log_info "Activation de cockpit.socket et dnf-automatic.timer..."
    systemctl enable --now cockpit.socket
    systemctl enable --now dnf-automatic.timer
    log_success "Services activés."
}

main() {
    install_packages
    enable_services
    log_success "Étape 01 terminée."
}

main "$@"
