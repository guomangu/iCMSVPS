#!/usr/bin/env bash
# ==============================================================================
# cms-tenant-admin.sh - Helper privilégié UNIQUE appelé par cms-cp via sudoers
# (/etc/sudoers.d/cms-cp). Toutes les sous-commandes valident strictement leurs
# paramètres : UID >= 10000, chemins confinés dans /srv/tenants/tenant_<uid>.
# ==============================================================================
set -euo pipefail
umask 077

TENANT_UID_BASE="${TENANT_UID_BASE:-10000}"
readonly CMS_WHITELIST='^(wordpress|ghost|drupal|prestashop)$'

validate_cms() {
    local cms="$1"
    [[ "$cms" =~ $CMS_WHITELIST ]] || err "type de CMS non autorisé: $cms"
}
TENANTS_ROOT="${TENANTS_ROOT:-/srv/tenants}"

err() { echo "[cms-tenant-admin] ERREUR: $*" >&2; exit 1; }

validate_uid() {
    local uid="$1"
    [[ "$uid" =~ ^[0-9]+$ ]] || err "UID non numérique: $uid"
    [[ "$uid" -ge "$TENANT_UID_BASE" ]] || err "UID < ${TENANT_UID_BASE} refusé: $uid"
}

validate_slug() {
    local slug="$1"
    [[ "$slug" =~ ^[a-z0-9][a-z0-9-]{1,30}[a-z0-9]$ ]] || err "slug invalide: $slug"
}

validate_root() {
    local root="$1"
    [[ "$(realpath -m "$root")" == "$(realpath -m "$TENANTS_ROOT")" ]] \
        || err "racine non autorisée (hors $TENANTS_ROOT): $root"
}

tenant_path() {
    local uid="$1"
    echo "${TENANTS_ROOT}/tenant_${uid}"
}

validate_tenant_path() {
    local path="$1" uid="$2"
    local canon base
    base="$(realpath -m "$TENANTS_ROOT")"
    canon="$(realpath -m "$path")"
    [[ "$canon" == "${base}/tenant_${uid}" || "$canon" == "${base}/tenant_${uid}/"* ]] \
        || err "chemin hors confinement: $path"
}

user_name() { echo "tenant_${1}"; }

wait_user_bus() {
    local uid="$1" waited=0
    while [[ ! -S "/run/user/${uid}/bus" ]]; do
        [[ "$waited" -ge 30 ]] && err "timeout bus /run/user/${uid}/bus"
        sleep 1; waited=$((waited + 1))
    done
}

sysuser() {
    local uid="$1"
    sudo -u "$(user_name "$uid")" env \
        XDG_RUNTIME_DIR="/run/user/${uid}" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${uid}/bus" \
        systemctl --user "${@:2}"
}

cmd_create_user() {
    local uid="$1" slug="$2" root="${3:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"; validate_slug "$slug"
    local name home
    name="$(user_name "$uid")"
    home="${root}/tenant_${uid}"
    id "$name" >/dev/null 2>&1 || useradd --uid "$uid" --home-dir "$home" \
        --create-home --shell /usr/sbin/nologin "$name"
    loginctl enable-linger "$name"
    wait_user_bus "$uid"
}

cmd_delete_user() {
    local uid="$1" root="${2:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    local name
    name="$(user_name "$uid")"
    sysuser "$uid" stop cms-pod.service 2>/dev/null || true
    loginctl disable-linger "$name" 2>/dev/null || true
    userdel -r "$name" 2>/dev/null || true
}

cmd_create_subvolume() {
    local uid="$1" root="${2:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    local path
    path="$(tenant_path "$uid")"
    [[ -d "$root" ]] || err "${root} absent (Btrfs non monté ?)"
    if [[ ! -d "$path" ]]; then
        btrfs subvolume create "$path"
    fi
    mkdir -p "${path}"/{data/db,data/html,secrets,.config/containers/systemd}
    chown -R "$(user_name "$uid"):$(user_name "$uid")" "$path"
    chmod 750 "${path}/secrets"
}

cmd_delete_subvolume() {
    local uid="$1" root="${2:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    local path
    path="$(tenant_path "$uid")"
    validate_tenant_path "$path" "$uid"
    [[ -d "$path" ]] && btrfs subvolume delete "$path" || true
}

cmd_set_btrfs_quota() {
    local uid="$1" gb="$2" root="${3:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    [[ "$gb" =~ ^[0-9]+$ ]] || err "quota non numérique: $gb"
    local path qgroup
    path="$(tenant_path "$uid")"
    validate_tenant_path "$path" "$uid"
    qgroup="$(btrfs subvolume show "$path" | awk '/^Subvolume ID:/{print $3}')"
    btrfs qgroup limit "${gb}G" "0/${qgroup}" "$root"
}

cmd_set_cgroups() {
    local uid="$1" cpu="$2" mem="$3" io="$4" tasks="$5"
    validate_uid "$uid"
    [[ "$cpu" =~ ^[0-9]+$ && "$mem" =~ ^[0-9]+$ && "$io" =~ ^[0-9]+$ && "$tasks" =~ ^[0-9]+$ ]] \
        || err "paramètres cgroups non numériques"
    systemctl set-property "user-${uid}.slice" \
        "CPUQuota=${cpu}%" "MemoryMax=${mem}M" "IOWeight=${io}" "TasksMax=${tasks}"
}

cmd_write_quadlets() {
    local uid="$1" payload="$2" root="${3:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    local dir
    dir="$(tenant_path "$uid")/.config/containers/systemd"
    validate_tenant_path "$dir" "$uid"
    mkdir -p "$dir"
    python3 - "$dir" "$payload" <<'PYEOF'
import json, os, sys
d, payload = sys.argv[1], json.loads(sys.argv[2])
for name, content in payload.items():
    if not name.endswith((".container", ".pod", ".network", ".service", ".timer", ".volume", ".kube")):
        raise SystemExit(f"extension refusée: {name}")
    with open(os.path.join(d, name), "w") as f:
        f.write(content)
PYEOF
    chown -R "$(user_name "$uid"):$(user_name "$uid")" "$dir"
    sysuser "$uid" daemon-reload
}

cmd_delete_quadlets() {
    local uid="$1" root="${2:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    local dir
    dir="$(tenant_path "$uid")/.config/containers/systemd"
    rm -f "$dir"/cms-* 2>/dev/null || true
    sysuser "$uid" daemon-reload 2>/dev/null || true
}

cmd_write_secret() {
    local uid="$1" name="$2" value="$3" root="${4:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    [[ "$name" =~ ^[A-Z_][A-Z0-9_]*$ ]] || err "nom de secret invalide: $name"
    local dir
    dir="$(tenant_path "$uid")/secrets"
    validate_tenant_path "$dir" "$uid"
    mkdir -p "$dir"
    printf '%s' "$value" > "${dir}/${name}.env"
    chmod 600 "${dir}/${name}.env"
    chown "$(user_name "$uid"):$(user_name "$uid")" "${dir}/${name}.env"
}

cmd_start_pod() {
    local uid="$1" root="${2:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    wait_user_bus "$uid"
    sysuser "$uid" enable --now cms-pod.service podman-auto-update.timer
}

cmd_stop_pod() {
    local uid="$1" root="${2:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    sysuser "$uid" stop cms-pod.service 2>/dev/null || true
}

cmd_init_cms() {
    local uid="$1" cms="$2" slug="$3" domain="$4" admin_pw="$5" root="${6:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"; validate_slug "$slug"; validate_cms "$cms"
    [[ "$domain" =~ ^[a-z0-9.-]+$ ]] || err "domaine invalide: $domain"
    local tpl="${CMS_TEMPLATES_DIR:-/opt/cms-platform/templates/cms}/${cms}"
    [[ -f "${tpl}/init.sh" ]] || err "init.sh introuvable pour ${cms}"
    sudo -u "$(user_name "$uid")" env \
        XDG_RUNTIME_DIR="/run/user/${uid}" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${uid}/bus" \
        TENANT_UID="$uid" TENANT_SLUG="$slug" ROOT_DOMAIN="$domain" \
        ADMIN_PASSWORD="$admin_pw" TENANTS_ROOT="$root" \
        bash "${tpl}/init.sh"
}

cmd_change_password() {
    local uid="$1" cms="$2" new_pw="$3" root="${4:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"; validate_cms "$cms"
    [[ "$new_pw" =~ ^[!-~]{12,128}$ ]] || err "mot de passe invalide (12-128 cars imprimables, sans contrôle)"
    local tpl="${CMS_TEMPLATES_DIR:-/opt/cms-platform/templates/cms}/${cms}"
    [[ -f "${tpl}/change_password.sh" ]] || err "change_password.sh absent pour ${cms}"
    sudo -u "$(user_name "$uid")" env \
        XDG_RUNTIME_DIR="/run/user/${uid}" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${uid}/bus" \
        ADMIN_PASSWORD="$new_pw" TENANTS_ROOT="$root" \
        bash "${tpl}/change_password.sh"
}

cmd_read_metrics() {
    local uid="$1" root="${2:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    systemctl show "user-${uid}.slice" -p MemoryCurrent -p CPUUsageNSEC -p TasksCurrent \
        --value 2>/dev/null || true
    sudo -u "$(user_name "$uid")" env XDG_RUNTIME_DIR="/run/user/${uid}" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${uid}/bus" \
        podman pod ps --format json 2>/dev/null || echo "[]"
}

cmd_read_usage() {
    local uid="$1" root="${2:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    local path
    path="$(tenant_path "$uid")"
    local qgroup used_bytes
    qgroup="$(btrfs subvolume show "$path" 2>/dev/null | awk '/^Subvolume ID:/{print $3}')"
    used_bytes="$(btrfs qgroup show --raw "$root" 2>/dev/null | awk -v id="0/${qgroup}" '$1==id {print $3; exit}')"
    used_bytes="${used_bytes:-0}"
    python3 -c "import json,sys; print(json.dumps({'disk_used_gb': round(${used_bytes}/1073741824, 3)}))"
}

cmd_read_logs() {
    local uid="$1" lines="$2" root="${3:-$TENANTS_ROOT}"
    validate_root "$root"
    validate_uid "$uid"
    [[ "$lines" =~ ^[0-9]+$ ]] || err "lines non numérique"
    sudo -u "$(user_name "$uid")" env XDG_RUNTIME_DIR="/run/user/${uid}" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${uid}/bus" \
        journalctl --user -u cms-pod.service -n "$lines" --no-pager 2>/dev/null || true
}

usage() {
    cat >&2 <<EOF
Usage: cms-tenant-admin.sh <sous-commande> [args...]
  create-user <uid> <slug> [root]
  delete-user <uid> [root]
  create-subvolume <uid> [root]
  delete-subvolume <uid> [root]
  set-btrfs-quota <uid> <gb> [root]
  set-cgroups <uid> <cpu%> <memMB> <ioWeight> <tasksMax>
  write-quadlets <uid> <json> [root]
  delete-quadlets <uid> [root]
  write-secret <uid> <NAME> <value> [root]
  start-pod <uid> [root] | stop-pod <uid> [root]
  init-cms <uid> <cms> <slug> <domain> <admin_pw> [root]
  change-password <uid> <cms> <new_pw> [root]
  read-metrics <uid> [root] | read-usage <uid> [root] | read-logs <uid> <lines> [root]
EOF
    exit 2
}

main() {
    [[ $# -ge 1 ]] || usage
    local cmd="$1"
    shift
    case "$cmd" in
        create-user)        cmd_create_user "$@" ;;
        delete-user)        cmd_delete_user "$@" ;;
        create-subvolume)   cmd_create_subvolume "$@" ;;
        delete-subvolume)   cmd_delete_subvolume "$@" ;;
        set-btrfs-quota)    cmd_set_btrfs_quota "$@" ;;
        set-cgroups)        cmd_set_cgroups "$@" ;;
        write-quadlets)     cmd_write_quadlets "$@" ;;
        delete-quadlets)    cmd_delete_quadlets "$@" ;;
        write-secret)       cmd_write_secret "$@" ;;
        start-pod)          cmd_start_pod "$@" ;;
        stop-pod)           cmd_stop_pod "$@" ;;
        init-cms)           cmd_init_cms "$@" ;;
        change-password)    cmd_change_password "$@" ;;
        read-metrics)       cmd_read_metrics "$@" ;;
        read-usage)         cmd_read_usage "$@" ;;
        read-logs)          cmd_read_logs "$@" ;;
        *)                  usage ;;
    esac
}

main "$@"
