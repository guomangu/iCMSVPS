#!/usr/bin/env bash
# ==============================================================================
# build-caddy.sh - Compile Caddy avec le provider DNS Infomaniak via xcaddy
# (réutilise le binaire existant si la version convient déjà).
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root

CADDY_VERSION="${CADDY_VERSION:-2.8.4}"
CADDY_BIN=/usr/local/bin/caddy

main() {
    if [[ -x "$CADDY_BIN" ]] && "$CADDY_BIN" version 2>/dev/null | grep -q "^v${CADDY_VERSION}" \
       && "$CADDY_BIN" list-modules 2>/dev/null | grep -q "caddy-dns/infomaniak"; then
        log_info "Caddy ${CADDY_VERSION} avec caddy-dns/infomaniak déjà présent."
        return 0
    fi
    log_info "Compilation de Caddy ${CADDY_VERSION} + github.com/caddy-dns/infomaniak..."
    if ! command -v xcaddy >/dev/null 2>&1; then
        go install github.com/caddyserver/xcaddy/cmd/xcaddy@latest
    fi
    local tmp
    tmp="$(mktemp -d)"
    (
        cd "$tmp"
        xcaddy build "$CADDY_VERSION" --with github.com/caddy-dns/infomaniak
    )
    install -m 755 "${tmp}/caddy" "$CADDY_BIN"
    rm -rf "$tmp"
    log_success "Caddy installé : $("$CADDY_BIN" version)"
}

main "$@"
