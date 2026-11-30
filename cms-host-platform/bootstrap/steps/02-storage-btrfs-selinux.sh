#!/usr/bin/env bash
# ==============================================================================
# 02-storage-btrfs-selinux.sh - Montage Btrfs /srv/tenants, quotas, SELinux
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

MODE="${TENANTS_STORAGE_MODE:-loopback}"
BLOCK_DEVICE="${TENANTS_BLOCK_DEVICE:-}"
IMAGE_SIZE_GB="${TENANTS_IMAGE_SIZE_GB:-100}"
LOOP_FILE="/var/lib/cms-platform/tenants.img"

mount_btrfs() {
    if mountpoint -q "$TENANTS_ROOT"; then
        log_info "$TENANTS_ROOT est déjà monté."
        return 0
    fi
    ensure_dir "$TENANTS_ROOT" 755
    if [[ "$MODE" == "device" ]]; then
        [[ -n "$BLOCK_DEVICE" && -b "$BLOCK_DEVICE" ]] || {
            log_error "TENANTS_STORAGE_MODE=device mais TENANTS_BLOCK_DEVICE invalide."
            exit 1
        }
        mkfs.btrfs -f "$BLOCK_DEVICE" >/dev/null
        if ! grep -q " ${TENANTS_ROOT} " /etc/fstab; then
            echo "${BLOCK_DEVICE} ${TENANTS_ROOT} btrfs defaults,noatime 0 0" >> /etc/fstab
        fi
        mount "$TENANTS_ROOT"
    else
        log_info "Mode loopback : fichier image ${LOOP_FILE} (${IMAGE_SIZE_GB} Go)..."
        ensure_dir "$(dirname "$LOOP_FILE")" 700
        if [[ ! -f "$LOOP_FILE" ]]; then
            truncate -s "${IMAGE_SIZE_GB}G" "$LOOP_FILE"
            mkfs.btrfs "$LOOP_FILE" >/dev/null
        fi
        if ! grep -q " ${TENANTS_ROOT} " /etc/fstab; then
            echo "${LOOP_FILE} ${TENANTS_ROOT} btrfs loop,defaults,noatime 0 0" >> /etc/fstab
        fi
        mount "$TENANTS_ROOT"
    fi
    log_success "Btrfs monté sur $TENANTS_ROOT."
}

enable_quotas() {
    if btrfs quota enable --simple "$TENANTS_ROOT" 2>/dev/null; then
        log_success "Simple Quotas Btrfs activés (noyau >= 6.7)."
    else
        btrfs quota enable "$TENANTS_ROOT"
        log_success "Quotas qgroup Btrfs activés (fallback)."
    fi
}

fix_selinux() {
    log_info "Équivalence SELinux /home -> $TENANTS_ROOT (correctif critique)..."
    if semanage fcontext -l | grep -q "^${TENANTS_ROOT} "; then
        log_info "fcontext déjà présent."
    else
        semanage fcontext -a -e /home "$TENANTS_ROOT"
    fi
    restorecon -Rv "$TENANTS_ROOT" >/dev/null
    log_success "Contexte SELinux appliqué."
}

create_system_dirs() {
    ensure_dir /etc/cms-platform 750
    ensure_dir /var/lib/cms-platform 750
    ensure_dir /var/log/cms-platform 750
    log_success "Répertoires système créés."
}

main() {
    mount_btrfs
    enable_quotas
    fix_selinux
    create_system_dirs
    log_success "Étape 02 terminée."
}

main "$@"
