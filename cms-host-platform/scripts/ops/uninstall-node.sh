#!/usr/bin/env bash
# ==============================================================================
# uninstall-node.sh - Désinstallation complète (staging/tests UNIQUEMENT),
# protégée par --force-destroy. Les backups Restic distants sont conservés.
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root

if [[ "${1:-}" != "--force-destroy" ]]; then
    log_error "Refusé sans --force-destroy (opération destructrice)."
    echo "Usage: sudo $0 --force-destroy"
    exit 2
fi

load_env "${PROJECT_DIR}/.env"

log_warn "Désinstallation du nœud cms-host-platform..."

systemctl disable --now cms-control-plane.service cms-mcp-server.service \
    cms-tenant-isolation.service cms-backrest.service caddy.service \
    cms-wireguard.service 2>/dev/null || true
rm -f /etc/systemd/system/cms-*.service /etc/systemd/system/caddy.service
systemctl daemon-reload

nft delete table inet cms_tenant_isolation 2>/dev/null || true
firewall-cmd --permanent --remove-port=80/tcp 2>/dev/null || true
firewall-cmd --permanent --remove-port=443/tcp 2>/dev/null || true
firewall-cmd --reload 2>/dev/null || true

for t in "${TENANTS_ROOT:-/srv/tenants}"/tenant_*; do
    [[ -d "$t" ]] || continue
    name="$(basename "$t")"; uid="${name#tenant_}"
    if [[ "$uid" =~ ^[0-9]+$ ]] && [[ "$uid" -ge 10000 ]]; then
        sudo -u "$name" env XDG_RUNTIME_DIR="/run/user/${uid}" \
            DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${uid}/bus" \
            systemctl --user stop cms-pod.service 2>/dev/null || true
        userdel -r "$name" 2>/dev/null || true
        btrfs subvolume delete "$t" 2>/dev/null || rm -rf "$t"
    fi
done

run_sudo -u "${FOSSBILLING_USER:-fossbilling}" env \
    XDG_RUNTIME_DIR="/run/user/$(id -u "${FOSSBILLING_USER:-fossbilling}")" \
    systemctl --user disable --now fossbilling-app.service fossbilling-db.service \
    fossbilling-cron.timer 2>/dev/null || true

umount "${TENANTS_ROOT:-/srv/tenants}" 2>/dev/null || true
sed -i "\| ${TENANTS_ROOT:-/srv/tenants} |d" /etc/fstab 2>/dev/null || true

rm -rf /etc/cms-platform /var/lib/cms-platform /var/log/cms-platform \
    /etc/caddy /opt/cms-host-platform /etc/sudoers.d/cms-cp
userdel "${CONTROL_PLANE_USER:-cms-cp}" 2>/dev/null || true

log_success "Nœud désinstallé. Backups Restic conservés sur rclone:${RCLONE_REMOTE:-<remote>}:/backups/cms-platform."
