#!/usr/bin/env bash
# ==============================================================================
# refresh-shared-images.sh - Pré-télécharge les images officielles des 4 CMS
# dans le magasin partagé en lecture seule (/var/lib/containers/shared-images)
# pour diviser par ~10 le temps de provisioning (hors quota client).
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root

SHARED_STORE="${SHARED_IMAGES_STORE:-/var/lib/containers/shared-images}"

IMAGES=(
    "mariadb:11.4"
    "mysql:8.4"
    "postgres:16-alpine"
    "wordpress:latest"
    "wordpress:cli"
    "ghost:5-alpine"
    "drupal:11-apache"
    "prestashop/prestashop:8"
)

main() {
    ensure_dir "$SHARED_STORE" 755
    local img
    for img in "${IMAGES[@]}"; do
        log_info "Téléchargement ${img} -> magasin partagé..."
        podman pull "$img" >/dev/null
        podman push --dest-shared-store "$img" "$SHARED_STORE" 2>/dev/null \
            || podman image push "$img" "containers-storage:[overlay@${SHARED_STORE}]${img}" 2>/dev/null \
            || log_warn "Push partagé ${img} non supporté sur ce podman, image reste en cache locale."
    done
    log_success "Magasin d'images partagé à jour (${#IMAGES[@]} images)."
}

main "$@"
