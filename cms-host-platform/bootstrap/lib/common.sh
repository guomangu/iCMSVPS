#!/usr/bin/env bash
# ==============================================================================
# common.sh - Fonctions utilitaires, environnement et helpers d'idempotence
# Repris et enrichi depuis iVPS (scripts/common.sh).
# ==============================================================================
set -euo pipefail

export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=${XDG_RUNTIME_DIR}/bus}"

readonly C_RESET='\033[0m' C_RED='\033[0;31m' C_GREEN='\033[0;32m'
readonly C_YELLOW='\033[1;33m' C_BLUE='\033[0;34m'

readonly TENANT_UID_BASE="${TENANT_UID_BASE:-10000}"
readonly TENANTS_ROOT="${TENANTS_ROOT:-/srv/tenants}"

log_info()    { echo -e "${C_BLUE}[INFO]${C_RESET} $*"; }
log_success() { echo -e "${C_GREEN}[OK]${C_RESET} $*"; }
log_warn()    { echo -e "${C_YELLOW}[WARN]${C_RESET} $*"; }
log_error()   { echo -e "${C_RED}[ERREUR]${C_RESET} $*" >&2; }

require_root() {
    if [[ $EUID -ne 0 ]]; then
        log_error "Ce script doit être exécuté en root (sudo)."
        exit 1
    fi
}

load_env() {
    local env_file="${1:-.env}"
    if [[ -f "$env_file" ]]; then
        set -a
        # shellcheck disable=SC1090
        source <(grep -E -v '^[[:space:]]*#|^$' "$env_file" | grep -E '^[A-Za-z_][A-Za-z0-9_]*=')
        set +a
    fi
}

get_env_or_default() {
    local key="$1"
    local def="${2:-}"
    local cur="$def"
    if [[ -v "$key" ]]; then
        local val="${!key}"
        [[ -n "$val" ]] && cur="$val"
    fi
    echo "$cur"
}

update_env_var() {
    local key="$1" val="$2" file="$3"
    if grep -q "^${key}=" "$file" 2>/dev/null; then
        sed -i "s|^${key}=.*|${key}=${val}|" "$file"
    else
        echo "${key}=${val}" >> "$file"
    fi
    export "${key}=${val}"
}

detect_pkg_mgr() {
    if command -v dnf5 >/dev/null 2>&1 || command -v dnf >/dev/null 2>&1; then
        echo "dnf"
    elif command -v apt-get >/dev/null 2>&1; then
        echo "apt"
    elif command -v pacman >/dev/null 2>&1; then
        echo "pacman"
    elif command -v zypper >/dev/null 2>&1; then
        echo "zypper"
    else
        log_error "Gestionnaire de paquets inconnu." && exit 1
    fi
}

run_sudo() {
    if [[ $EUID -eq 0 ]]; then "$@"; else sudo "$@"; fi
}

is_port_in_use() {
    local port="$1"
    if command -v ss >/dev/null 2>&1; then
        ss -tuln | grep -E -q ":${port}\b" && return 0
    fi
    (echo > "/dev/tcp/127.0.0.1/${port}") >/dev/null 2>&1 && return 0
    return 1
}

find_free_port() {
    local p="$1"
    while is_port_in_use "$p"; do
        p=$((p + 1))
    done
    echo "$p"
}

generate_password() {
    local len="${1:-20}"
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -base64 32 | tr -dc 'A-Za-z0-9_!@#%' | head -c "$len"
    else
        tr -dc 'A-Za-z0-9_!@#%' < /dev/urandom | head -c "$len"
    fi
}

# ------------------------------------------------------------------------------
# Helpers d'idempotence et de confinement (ajouts cms-host-platform)
# ------------------------------------------------------------------------------

ensure_dir() {
    local dir="$1" mode="${2:-750}"
    if [[ ! -d "$dir" ]]; then
        mkdir -p "$dir"
        chmod "$mode" "$dir"
        log_success "Répertoire créé : $dir (${mode})"
    else
        chmod "$mode" "$dir"
    fi
}

install_file_idempotent() {
    local src="$1" dst="$2" mode="${3:-644}"
    ensure_dir "$(dirname "$dst")"
    if [[ ! -f "$dst" ]] || ! cmp -s "$src" "$dst"; then
        install -m "$mode" "$src" "$dst"
        log_success "Fichier installé/mis à jour : $dst"
    fi
}

ensure_user() {
    local name="$1" uid_min="${2:-10000}" home="${3:-}"
    if id "$name" >/dev/null 2>&1; then
        return 0
    fi
    if [[ -n "$home" ]]; then
        useradd --uid "$(allocate_uid "$uid_min")" --home-dir "$home" \
            --create-home --shell /usr/sbin/nologin "$name"
    else
        useradd --system --no-create-home --shell /usr/sbin/nologin "$name"
    fi
    log_success "Utilisateur créé : $name"
}

allocate_uid() {
    local min="${1:-10000}" candidate
    candidate="$min"
    while id -u "$candidate" >/dev/null 2>&1; do
        candidate=$((candidate + 1))
    done
    echo "$candidate"
}

tenant_user_name() {
    echo "tenant_${1}"
}

tenant_home() {
    echo "${TENANTS_ROOT}/tenant_${1}"
}

validate_uid() {
    local uid="$1"
    if [[ ! "$uid" =~ ^[0-9]+$ ]] || [[ "$uid" -lt "$TENANT_UID_BASE" ]]; then
        log_error "UID invalide (attendu: entier >= ${TENANT_UID_BASE}): $uid"
        return 1
    fi
}

validate_tenant_path() {
    local path="$1"
    if [[ ! "$path" =~ ^${TENANTS_ROOT}/tenant_[0-9]+(/.*)?$ ]]; then
        log_error "Chemin hors de ${TENANTS_ROOT}/tenant_<uid> refusé : $path"
        return 1
    fi
}

wait_for_user_bus() {
    local uid="$1" timeout="${2:-30}"
    local waited=0 bus="/run/user/${uid}/bus"
    while [[ ! -S "$bus" ]]; do
        if [[ "$waited" -ge "$timeout" ]]; then
            log_error "Timeout en attendant le bus D-Bus : $bus"
            return 1
        fi
        sleep 1
        waited=$((waited + 1))
    done
}

systemd_user() {
    local uid="$1"
    shift
    local user
    user="$(tenant_user_name "$uid")"
    run_sudo -u "$user" env \
        XDG_RUNTIME_DIR="/run/user/${uid}" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${uid}/bus" \
        systemctl --user "$@"
}
