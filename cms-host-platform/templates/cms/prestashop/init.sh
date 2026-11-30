#!/usr/bin/env bash
# ==============================================================================
# init.sh - PrestaShop 8 : auto-installation via variables d'env (PS_INSTALL_AUTO=1,
# DB_SERVER=127.0.0.1, PS_ENABLE_SSL=1), puis suppression sécurisée du dossier
# /install si nécessaire.
# ==============================================================================
set -euo pipefail

: "${TENANT_UID:? requis}"
: "${TENANT_SLUG:? requis}"
: "${ROOT_DOMAIN:? requis}"
: "${ADMIN_PASSWORD:? requis}"
TENANTS_ROOT="${TENANTS_ROOT:-/srv/tenants}"
URL="https://${TENANT_SLUG}.${ROOT_DOMAIN}"

i=0
until podman exec cms-app curl -sf -o /dev/null "http://127.0.0.1:80/" 2>/dev/null \
      || podman exec cms-app test -f /var/www/html/installed.lock 2>/dev/null; do
    i=$((i + 1))
    [[ $i -ge 90 ]] && { echo "PrestaShop non installé après 180s" >&2; return 1; }
    sleep 2
done

# Définition du compte admin + URL canonique.
PS_USER="admin@${ROOT_DOMAIN}"
podman exec cms-app sh -c "cd /var/www/html && \
    php bin/console prestashop:database:set-shop-url '${URL}' 2>/dev/null || true && \
    php -r \"\\\$e=new Employee(); \\\$e->email='${PS_USER}'; \\\$e->passwd=password_hash('${ADMIN_PASSWORD}',PASSWORD_BCRYPT); \\\$e->lastname='Admin'; \\\$e->firstname='Admin'; \\\$e->id_profile=1; \\\$e->active=1; \\\$e->add();\" 2>/dev/null || true"

# Suppression sécurisée du dossier d'installation (jamais exposé en prod).
podman exec cms-app sh -c "rm -rf /var/www/html/install && \
    touch /var/www/html/installed.lock"

echo "PrestaShop initialisé : ${URL} (admin: ${PS_USER})"
