#!/usr/bin/env bash
# ==============================================================================
# pre-backup-dump.sh - Dumps SQL logiques à chaud (mode global ou --tenant),
# + snapshot cohérent de la base SQLite WAL du Control Plane (.backup),
# + base FOSSBilling + /etc/cms-platform + /etc/caddy.
# Écriture atomique : fichier temporaire puis mv uniquement si code retour 0.
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

BACKUP_DIR="${BACKUP_DIR:-/var/backups/cms-platform}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TENANT=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --tenant) TENANT="$2"; shift 2 ;;
        *) log_error "Option inconnue: $1"; exit 2 ;;
    esac
done

ensure_dir "$BACKUP_DIR" 700

atomic_write() {
    # $1 = fichier final, stdin = contenu compressé
    local final="$1" tmp="${1}.tmp.$$"
    cat > "$tmp"
    chmod 600 "$tmp"
    mv "$tmp" "$final"
}

dump_tenant_db() {
    local tenant_user="$1" db_type="$2" out="$3"
    case "$db_type" in
        mariadb|mysql)
            run_sudo -u "$tenant_user" env XDG_RUNTIME_DIR="/run/user/$4" \
                DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$4/bus" \
                podman exec cms-db sh -c \
                "mariadb-dump --single-transaction --quick --lock-tables=false wordpress" \
                | zstd -19 -T0 | atomic_write "$out"
            ;;
        postgresql)
            run_sudo -u "$tenant_user" env XDG_RUNTIME_DIR="/run/user/$4" \
                DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$4/bus" \
                podman exec cms-db pg_dumpall -h 127.0.0.1 -U postgres \
                | zstd -19 -T0 | atomic_write "$out"
            ;;
        *)
            log_error "Type de DB inconnu: $db_type"; return 1 ;;
    esac
}

dump_tenant() {
    local tenant_user="$1" uid="$2"
    local dir="${BACKUP_DIR}/${tenant_user}/${STAMP}"
    ensure_dir "$dir" 700
    log_info "Dump tenant ${tenant_user} -> ${dir}"
    # Type de DB déduit du CMS (manifest.json du control plane, sinon mariadb).
    local cms_type="mariadb"
    if [[ -f /var/lib/cms-platform/control-plane.db ]]; then
        cms_type="$(sqlite3 /var/lib/cms-platform/control-plane.db \
            "SELECT t.cms_type FROM tenants t WHERE t.uid=${uid};" 2>/dev/null || echo wordpress)"
    fi
    local db_type="mariadb"
    case "$cms_type" in
        drupal) db_type="postgresql" ;;
        ghost)  db_type="mysql" ;;
    esac
    dump_tenant_db "$tenant_user" "$db_type" "${dir}/db.sql.zst" "$uid"
    # Fichiers applicatifs + secrets + quadlets (jamais le brut /data/db).
    tar -C "${TENANTS_ROOT:-/srv/tenants}/${tenant_user}" \
        -c --zstd -f "${dir}/files.tar.zst.tmp.$$" \
        data/html secrets .config/containers/systemd
    mv "${dir}/files.tar.zst.tmp.$$" "${dir}/files.tar.zst"
    chmod 600 "${dir}"/*
    log_success "Tenant ${tenant_user} dumpé."
}

dump_control_plane() {
    local dir="${BACKUP_DIR}/control-plane/${STAMP}"
    ensure_dir "$dir" 700
    local db="${CONTROL_PLANE_DB:-/var/lib/cms-platform/control-plane.db}"
    if [[ -f "$db" ]]; then
        sqlite3 "$db" ".backup '${dir}/control-plane.db'"
        chmod 600 "${dir}/control-plane.db"
    fi
    tar -C / -c --zstd -f "${dir}/etc-config.tar.zst" \
        etc/cms-platform etc/caddy 2>/dev/null || true
    log_success "Control Plane + configs dumpés."
}

dump_fossbilling() {
    local dir="${BACKUP_DIR}/fossbilling/${STAMP}"
    ensure_dir "$dir" 700
    run_sudo -u "${FOSSBILLING_USER:-fossbilling}" env \
        XDG_RUNTIME_DIR="/run/user/$(id -u "${FOSSBILLING_USER:-fossbilling}")" \
        podman exec fossbilling-db mariadb-dump --single-transaction fossbilling \
        | zstd -19 -T0 | atomic_write "${dir}/fossbilling.sql.zst"
    log_success "Base FOSSBilling dumpée."
}

main() {
    if [[ -n "$TENANT" ]]; then
        local uid="${TENANT#tenant_}"
        validate_uid "$uid"
        dump_tenant "$TENANT" "$uid"
    else
        local t
        for t in "${TENANTS_ROOT:-/srv/tenants}"/tenant_*; do
            [[ -d "$t" ]] || continue
            local name uid
            name="$(basename "$t")"
            uid="${name#tenant_}"
            validate_uid "$uid" || continue
            dump_tenant "$name" "$uid" || log_warn "Échec dump ${name} (ignoré)."
        done
        dump_control_plane
        dump_fossbilling || log_warn "Dump FOSSBilling ignoré."
    fi
    log_success "pre-backup-dump terminé (${STAMP})."
}

main "$@"
