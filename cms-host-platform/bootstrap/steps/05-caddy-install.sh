#!/usr/bin/env bash
# ==============================================================================
# 05-caddy-install.sh - Caddy compilé avec caddy-dns/infomaniak, config JSON
# de base (avec @id cms_tenants_routes), démarrage --resume, page suspended.
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

ensure_dir /etc/caddy 750

main() {
    bash "${PROJECT_DIR}/bootstrap/caddy/build-caddy.sh"

    install -m 644 "${PROJECT_DIR}/bootstrap/caddy/config.base.json.tmpl" \
        /etc/caddy/config.json
    install -m 644 "${PROJECT_DIR}/bootstrap/caddy/suspended.html" \
        /etc/caddy/suspended.html

    if [[ ! -f /etc/caddy/caddy.env ]]; then
        {
            echo "ROOT_DOMAIN=${ROOT_DOMAIN:?ROOT_DOMAIN requis dans .env}"
            echo "INFOMANIAK_API_TOKEN=${INFOMANIAK_API_TOKEN:?INFOMANIAK_API_TOKEN requis}"
        } > /etc/caddy/caddy.env
    fi
    chmod 600 /etc/caddy/caddy.env

    install_file_idempotent "${PROJECT_DIR}/bootstrap/systemd/caddy.service" \
        /etc/systemd/system/caddy.service 644
    systemctl daemon-reload
    systemctl enable --now caddy.service

    /usr/local/bin/caddy validate --config /etc/caddy/config.json --adapter json \
        --envfile /etc/caddy/caddy.env >/dev/null
    log_success "Étape 05 terminée (Caddy actif, admin API 127.0.0.1:2019)."
}

main "$@"
