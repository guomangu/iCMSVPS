#!/usr/bin/env bash
# ==============================================================================
# setup-node.sh - Orchestrateur idempotent principal du nœud Fedora.
# Usage : sudo ./bootstrap/setup-node.sh
# Peut être ré-exécuté sans erreur (idempotence vérifiée en CI).
# ==============================================================================
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

main() {
    require_root
    load_env "${PROJECT_DIR}/.env"

    if [[ ! -f "${PROJECT_DIR}/.env" ]]; then
        log_warn "Fichier .env absent : copie depuis .env.example (à éditer ensuite)."
        cp "${PROJECT_DIR}/.env.example" "${PROJECT_DIR}/.env"
        chmod 600 "${PROJECT_DIR}/.env"
    fi

    log_info "Démarrage du bootstrap du nœud cms-host-platform (${PROJECT_DIR})..."

    local step
    for step in "${PROJECT_DIR}"/bootstrap/steps/[0-9][0-9]-*.sh; do
        [[ -e "$step" ]] || continue
        log_info "=== Étape : $(basename "$step") ==="
        bash "$step"
    done

    log_success "Bootstrap terminé. Lancez : sudo ./scripts/ops/healthcheck-node.sh"
}

main "$@"
