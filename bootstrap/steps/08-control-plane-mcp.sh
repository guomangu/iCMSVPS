#!/usr/bin/env bash
# ==============================================================================
# 08-control-plane-mcp.sh - Déploiement du Control Plane (user cms-cp) et du
# serveur MCP : venv, migrations Alembic, helpers privilégiés audités +
# sudoers strict, unités systemd, clé API admin initiale.
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

DEPLOY_DIR=/opt/cms-platform
CP_USER="${CONTROL_PLANE_USER:-cms-cp}"

deploy_code() {
    ensure_dir "$DEPLOY_DIR" 755
    cp -a "${PROJECT_DIR}/control-plane" "${PROJECT_DIR}/mcp-server" \
          "${PROJECT_DIR}/templates" "${PROJECT_DIR}/scripts" \
          "$DEPLOY_DIR/"
    chown -R "${CP_USER}:${CP_USER}" "$DEPLOY_DIR"
}

create_venv() {
    ensure_user "$CP_USER" 1000
    if [[ ! -x "${DEPLOY_DIR}/.venv/bin/python" ]]; then
        python3 -m venv "${DEPLOY_DIR}/.venv"
        "${DEPLOY_DIR}/.venv/bin/pip" install --quiet --upgrade pip
    fi
    # Installation depuis les versions verrouillées (reproductible, cf. uv.lock).
    if "${DEPLOY_DIR}/.venv/bin/pip" install --quiet \
        -r "${DEPLOY_DIR}/control-plane/requirements.lock" \
        -r "${DEPLOY_DIR}/mcp-server/requirements.lock" \
        -e "${DEPLOY_DIR}/control-plane" -e "${DEPLOY_DIR}/mcp-server"; then
        log_success "Dépendances verrouillées installées (requirements.lock)."
    else
        log_error "Échec de l'installation des dépendances verrouillées."
        exit 1
    fi
    chown -R "${CP_USER}:${CP_USER}" "${DEPLOY_DIR}/.venv"
    log_success "Environnement Python prêt."
}

install_env_files() {
    local cp_env=/etc/cms-platform/control-plane.env
    local db_path="${CONTROL_PLANE_DB:-/var/lib/cms-platform/control-plane.db}"
    {
        echo "ROOT_DOMAIN=${ROOT_DOMAIN:? requis}"
        echo "DATABASE_URL=sqlite:///${db_path}"
        echo "CADDY_ADMIN_URL=http://127.0.0.1:2019"
        echo "INFOMANIAK_API_TOKEN=${INFOMANIAK_API_TOKEN:-}"
        echo "INFOMANIAK_ZONE_ID=${INFOMANIAK_ZONE_ID:-}"
        echo "NODE_PUBLIC_IP=$(get_env_or_default NODE_PUBLIC_IP "$(curl -s --max-time 5 https://api.ipify.org || echo 127.0.0.1)")"
        echo "TENANTS_ROOT=${TENANTS_ROOT:-/srv/tenants}"
        echo "TENANT_UID_BASE=${TENANT_UID_BASE:-10000}"
        echo "TENANT_PORT_RANGE_START=${TENANT_PORT_RANGE_START:-20000}"
        echo "TENANT_PORT_RANGE_END=${TENANT_PORT_RANGE_END:-29999}"
        echo "AI_MAX_CPU_PERCENT=${AI_MAX_CPU_PERCENT:-200}"
        echo "AI_MAX_MEMORY_MB=${AI_MAX_MEMORY_MB:-4096}"
        echo "AI_MAX_DISK_GB=${AI_MAX_DISK_GB:-50}"
        echo "TEMPLATES_DIR=${DEPLOY_DIR}/templates/cms"
        echo "PRIVILEGED_HELPER=/usr/local/libexec/cms-platform/cms-tenant-admin.sh"
    } > "$cp_env"
    chmod 640 "$cp_env"
    chown "root:${CP_USER}" "$cp_env"

    local mcp_env=/etc/cms-platform/mcp-server.env
    {
        echo "CONTROL_PLANE_URL=http://127.0.0.1:8000"
        echo "MCP_API_KEY_FILE=/etc/cms-platform/mcp-api-key"
        echo "AI_MAX_CPU_PERCENT=${AI_MAX_CPU_PERCENT:-200}"
        echo "AI_MAX_MEMORY_MB=${AI_MAX_MEMORY_MB:-4096}"
        echo "AI_MAX_DISK_GB=${AI_MAX_DISK_GB:-50}"
    } > "$mcp_env"
    chmod 640 "$mcp_env"
    chown "root:${CP_USER}" "$mcp_env"
}

install_privileged_helpers() {
    local libexec=/usr/local/libexec/cms-platform
    ensure_dir "$libexec" 755
    install -m 750 -o root -g root \
        "${PROJECT_DIR}/control-plane/privileged-helpers/cms-tenant-admin.sh" \
        "${libexec}/cms-tenant-admin.sh"
    install -m 440 -o root -g root \
        "${PROJECT_DIR}/control-plane/privileged-helpers/sudoers-cms-cp" \
        /etc/sudoers.d/cms-cp
    visudo -c -f /etc/sudoers.d/cms-cp >/dev/null
    log_success "Helper privilégié + sudoers strict installés."
}

run_migrations() {
    local db_path="${CONTROL_PLANE_DB:-/var/lib/cms-platform/control-plane.db}"
    ensure_dir "$(dirname "$db_path")" 750
    chown "${CP_USER}:${CP_USER}" "$(dirname "$db_path")"
    local env_pairs=()
    mapfile -t env_pairs < <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' /etc/cms-platform/control-plane.env)
    run_sudo -u "$CP_USER" env "${env_pairs[@]}" \
        "${DEPLOY_DIR}/.venv/bin/alembic" -c "${DEPLOY_DIR}/control-plane/alembic.ini" upgrade head
    log_success "Migrations Alembic appliquées."
}

enable_services() {
    install_file_idempotent "${PROJECT_DIR}/bootstrap/systemd/cms-control-plane.service" \
        /etc/systemd/system/cms-control-plane.service 644
    install_file_idempotent "${PROJECT_DIR}/bootstrap/systemd/cms-mcp-server.service" \
        /etc/systemd/system/cms-mcp-server.service 644
    install_file_idempotent "${PROJECT_DIR}/bootstrap/systemd/cms-worker.service" \
        /etc/systemd/system/cms-worker.service 644
    systemctl daemon-reload
    systemctl enable --now cms-control-plane.service cms-mcp-server.service cms-worker.service
    log_success "Control Plane (127.0.0.1:8000), MCP (127.0.0.1:8001) et worker démarrés."
}

main() {
    deploy_code
    create_venv
    install_env_files
    install_privileged_helpers
    run_migrations
    enable_services
    log_success "Étape 08 terminée."
}

main "$@"
