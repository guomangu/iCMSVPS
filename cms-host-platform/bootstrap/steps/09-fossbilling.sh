#!/usr/bin/env bash
# ==============================================================================
# 09-fossbilling.sh - Déploiement rootless de FOSSBilling (user dédié) via
# Quadlets + montage des extensions PodmanCms (Server_Manager + module client).
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

FB_USER="${FOSSBILLING_USER:-fossbilling}"
FB_HOME=/var/lib/cms-platform/fossbilling
FB_WWW="${FB_HOME}/www"

create_fb_user() {
    if id "$FB_USER" >/dev/null 2>&1; then
        log_info "Utilisateur $FB_USER déjà présent."
    else
        useradd --system --home-dir "$FB_HOME" --create-home --shell /usr/sbin/nologin "$FB_USER"
    fi
    loginctl enable-linger "$FB_USER"
}

deploy_quadlets_and_extensions() {
    ensure_dir "$FB_WWW" 750
    ensure_dir "${FB_HOME}/quadlets" 750
    ensure_dir "${FB_HOME}/db" 700

    cp "${PROJECT_DIR}/fossbilling/quadlets/"*.container "${FB_HOME}/quadlets/" 2>/dev/null || true
    cp "${PROJECT_DIR}/fossbilling/quadlets/"*.timer "${FB_HOME}/quadlets/" 2>/dev/null || true
    cp "${PROJECT_DIR}/fossbilling/quadlets/"*.service "${FB_HOME}/quadlets/" 2>/dev/null || true

    # Extensions montées dans le conteneur FOSSBilling (convention officielle :
    # library/Server/Manager/PodmanCms.php + modules/PodmanCms/).
    ensure_dir "${FB_WWW}/library/Server/Manager" 750
    ensure_dir "${FB_WWW}/modules/PodmanCms" 750
    cp "${PROJECT_DIR}/fossbilling/extensions/library/Server/Manager/PodmanCms.php" \
        "${FB_WWW}/library/Server/Manager/PodmanCms.php"
    cp -a "${PROJECT_DIR}/fossbilling/extensions/modules/PodmanCms/." \
        "${FB_WWW}/modules/PodmanCms/"

    chown -R "${FB_USER}:${FB_USER}" "$FB_HOME"
    log_success "Quadlets et extensions FOSSBilling déployés."
}

start_fossbilling() {
    local user_quadlets
    user_quadlets="$(run_sudo -u "$FB_USER" env XDG_RUNTIME_DIR="/run/user/$(id -u "$FB_USER")" \
        bash -c 'echo ${XDG_CONFIG_HOME:-$HOME/.config}/containers/systemd')"
    ensure_dir "$user_quadlets" 750
    chown "${FB_USER}:${FB_USER}" "$user_quadlets"
    cp "${FB_HOME}/quadlets/"* "$user_quadlets/"
    chown "${FB_USER}:${FB_USER}" "$user_quadlets"/*

    run_sudo -u "$FB_USER" env XDG_RUNTIME_DIR="/run/user/$(id -u "$FB_USER")" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u "$FB_USER")/bus" \
        systemctl --user daemon-reload
    run_sudo -u "$FB_USER" env XDG_RUNTIME_DIR="/run/user/$(id -u "$FB_USER")" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u "$FB_USER")/bus" \
        systemctl --user enable --now fossbilling-app.service fossbilling-db.service fossbilling-cron.timer
    log_success "FOSSBilling démarré (https://billing.${ROOT_DOMAIN})."
}

main() {
    create_fb_user
    deploy_quadlets_and_extensions
    start_fossbilling
    log_success "Étape 09 terminée."
}

main "$@"
