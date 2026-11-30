#!/usr/bin/env bash
# ==============================================================================
# 03-cgroups-podman-shared-store.sh - Délégation cgroups v2, overlay, images
# partagées en lecture seule (ne compte pas dans le quota client).
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

delegate_cgroups() {
    local dropin_dir=/etc/systemd/system/user@.service.d
    local dropin="${dropin_dir}/cms-host-platform.conf"
    ensure_dir "$dropin_dir"
    install_file_idempotent "${PROJECT_DIR}/bootstrap/systemd/cgroups-delegate.conf" \
        "$dropin" 644
    systemctl daemon-reload
    log_success "Délégation cgroups v2 configurée (user@.service)."
}

configure_podman_storage() {
    install_file_idempotent "${PROJECT_DIR}/bootstrap/podman/storage.conf" \
        /etc/containers/storage.conf 644
    ensure_dir /var/lib/containers/shared-images 755
    log_success "storage.conf installé (overlay + additionalimagestores)."
}

main() {
    delegate_cgroups
    configure_podman_storage
    bash "${PROJECT_DIR}/scripts/ops/refresh-shared-images.sh" || \
        log_warn "Pré-téléchargement des images différé (réseau indisponible ?)."
    log_success "Étape 03 terminée."
}

main "$@"
