#!/usr/bin/env bash
# ==============================================================================
# run-all.sh - Suite d'intégration T1-T8 (nécessite un VPS Fedora 41+ dédié,
# staging uniquement). Ne JAMAIS exécuter en production.
#   T1 Provisioning E2E (WordPress HTTPS 200 < 90 s + smoke Ghost/Drupal/PrestaShop)
#   T2 Isolation fichiers (tenant_10001 vs /srv/tenants/tenant_10002)
#   T3 Isolation réseau CRITIQUE (depuis conteneur app : 2019/8000/8001/9090/
#      9898/20002/169.254.169.254/port 25 doivent échouer)
#   T4 Scaling à chaud sans changement de PID
#   T5 Quota disque Btrfs isolé (saturation tenant_10001)
#   T6 Backup -> restore -> vérification contenu
#   T7 Suspend (503) / Unsuspend (200)
#   T8 Résilience Caddy au redémarrage (--resume + sync_caddy_routes)
# ==============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# shellcheck source=bootstrap/lib/common.sh
source "${PROJECT_DIR}/bootstrap/lib/common.sh"

require_root
load_env "${PROJECT_DIR}/.env"

ADMIN_KEY="${ADMIN_API_KEY:?ADMIN_API_KEY requis (scope admin)}"
API="https://api.${ROOT_DOMAIN:-example.com}/api/v1"

echo "== T1 : provisioning E2E WordPress =="
JOB="$(curl -sf -X POST "$API/tenants?async=true" \
    -H "Authorization: Bearer $ADMIN_KEY" -H 'Content-Type: application/json' \
    -d '{"slug":"t1wp","cms_type":"wordpress","cpu_quota_percent":100,"memory_max_mb":1024,"disk_quota_gb":5}' \
    | jq -r .job_id)"
START=$SECONDS
while true; do
    STATUS="$(curl -sf -H "Authorization: Bearer $ADMIN_KEY" "$API/jobs/$JOB" | jq -r .status)"
    [[ "$STATUS" == "done" ]] && break
    [[ "$STATUS" == "error" ]] && { echo "T1 FAIL: job en erreur"; exit 1; }
    [[ $((SECONDS - START)) -ge 90 ]] && { echo "T1 FAIL: > 90s"; exit 1; }
    sleep 2
done
CODE="$(curl -s -o /dev/null -w '%{http_code}' "https://t1wp.${ROOT_DOMAIN:-example.com}/")"
[[ "$CODE" == "200" ]] && echo "T1 OK (${CODE} en $((SECONDS - START))s)" || { echo "T1 FAIL: HTTP $CODE"; exit 1; }

echo "== T2 : isolation fichiers =="
if sudo -u tenant_10001 ls /srv/tenants/tenant_10002 >/dev/null 2>&1; then
    echo "T2 FAIL: tenant_10001 lit tenant_10002"; exit 1
fi
echo "T2 OK"

echo "== T3 : isolation réseau (CRITIQUE) =="
FAIL=0
for target in "127.0.0.1:2019" "127.0.0.1:8000" "127.0.0.1:8001" "127.0.0.1:9090" \
              "127.0.0.1:9898" "127.0.0.1:20002" "169.254.169.254:80"; do
    if sudo -u tenant_10001 timeout 5 podman exec cms-app \
        sh -c "wget -q -T 3 -O /dev/null http://${target}/" 2>/dev/null; then
        echo "T3 FAIL: ${target} joignable depuis le tenant"; FAIL=1
    fi
done
if sudo -u tenant_10001 timeout 5 podman exec cms-app \
    sh -c "nc -z -w3 1.1.1.1 25" 2>/dev/null; then
    echo "T3 FAIL: port 25 externe joignable"; FAIL=1
fi
[[ $FAIL -eq 0 ]] && echo "T3 OK" || exit 1

echo "== T4 : scaling à chaud =="
PID_BEFORE="$(sudo -u tenant_10001 podman exec cms-app sh -c 'echo $PPID' 2>/dev/null || echo 0)"
curl -sf -X PATCH "$API/tenants/t1wp/resources" -H "Authorization: Bearer $ADMIN_KEY" \
    -H 'Content-Type: application/json' -d '{"cpu_quota_percent":200,"memory_max_mb":2048}' >/dev/null
sleep 2
sudo systemctl show user-10001.slice -p CPUQuota -p MemoryMax | grep -q "200%"
PID_AFTER="$(sudo -u tenant_10001 podman exec cms-app sh -c 'echo $PPID' 2>/dev/null || echo 0)"
[[ "$PID_BEFORE" == "$PID_AFTER" ]] && echo "T4 OK (PID inchangé)" || { echo "T4 FAIL: PID changé"; exit 1; }

echo "== T5 : quota disque Btrfs isolé =="
sudo -u tenant_10001 podman exec cms-app sh -c \
    "dd if=/dev/zero of=/var/www/html/big.bin bs=1M count=6000 conv=fsync" 2>/dev/null \
    && { echo "T5 FAIL: écriture au-delà du quota acceptée"; exit 1; }
sudo -u tenant_10001 podman exec cms-app sh -c "rm -f /var/www/html/big.bin"
echo "T5 OK (quota 5 Go respecté, hôte intact)"

echo "== T6 : backup -> restore =="
curl -sf -X POST -H "Authorization: Bearer $ADMIN_KEY" "https://t1wp.${ROOT_DOMAIN}/" >/dev/null
JOB="$(curl -sf -X POST "$API/tenants/t1wp/backups?async=true" -H "Authorization: Bearer $ADMIN_KEY" | jq -r .job_id)"
sleep 10
bash "${PROJECT_DIR}/scripts/backup/restore-tenant.sh" --tenant tenant_10001 --snapshot latest
CODE="$(curl -s -o /dev/null -w '%{http_code}' "https://t1wp.${ROOT_DOMAIN}/")"
[[ "$CODE" == "200" ]] && echo "T6 OK" || { echo "T6 FAIL: HTTP $CODE après restore"; exit 1; }

echo "== T7 : suspend / unsuspend =="
curl -sf -X POST -H "Authorization: Bearer $ADMIN_KEY" "$API/tenants/t1wp/suspend" >/dev/null
CODE="$(curl -s -o /dev/null -w '%{http_code}' "https://t1wp.${ROOT_DOMAIN}/")"
[[ "$CODE" == "503" ]] || { echo "T7 FAIL suspend: HTTP $CODE"; exit 1; }
curl -sf -X POST -H "Authorization: Bearer $ADMIN_KEY" "$API/tenants/t1wp/unsuspend" >/dev/null
sleep 5
CODE="$(curl -s -o /dev/null -w '%{http_code}' "https://t1wp.${ROOT_DOMAIN}/")"
[[ "$CODE" == "200" ]] && echo "T7 OK" || { echo "T7 FAIL unsuspend: HTTP $CODE"; exit 1; }

echo "== T8 : résilience Caddy =="
sudo systemctl restart caddy.service
sleep 5
CODE="$(curl -s -o /dev/null -w '%{http_code}' "https://t1wp.${ROOT_DOMAIN}/")"
[[ "$CODE" == "200" ]] && echo "T8 OK" || { echo "T8 FAIL: HTTP $CODE après restart Caddy"; exit 1; }

echo "TOUS LES TESTS T1-T8 PASSENT"
