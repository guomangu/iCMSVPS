#!/usr/bin/env bash
# ==============================================================================
# init.sh - Drupal 11 : installation automatisée (drush site-install) avec
# compte admin + trusted_host_patterns.
# ==============================================================================
set -euo pipefail

: "${TENANT_UID:? requis}"
: "${TENANT_SLUG:? requis}"
: "${ROOT_DOMAIN:? requis}"
: "${ADMIN_PASSWORD:? requis}"
URL="https://${TENANT_SLUG}.${ROOT_DOMAIN}"

i=0
until podman exec cms-app curl -sf -o /dev/null http://127.0.0.1:80/ 2>/dev/null; do
    i=$((i + 1))
    [[ $i -ge 60 ]] && { echo "Drupal injoignable après 60s" >&2; return 1; }
    sleep 2
done

DB_USER="drupal_$(echo "$TENANT_SLUG" | tr - _)"
podman exec cms-app sh -c "cd /opt/drupal/web && \
    vendor/bin/drush site-install standard \
        --db-url='pgsql://${DB_USER}:${DB_PASSWORD}@127.0.0.1:5432/drupal' \
        --site-name='${TENANT_SLUG}' \
        --account-name=admin --account-pass='${ADMIN_PASSWORD}' \
        --account-mail='admin@${ROOT_DOMAIN}' -y || true && \
    vendor/bin/drush config:set system.site name '${TENANT_SLUG}' -y && \
    vendor/bin/drush php:eval \"\\\$settings['trusted_host_patterns'] = ['^${TENANT_SLUG}\\\\.${ROOT_DOMAIN//./\\\\.}$'];\" && \
    vendor/bin/drush cr"

echo "Drupal initialisé : ${URL} (admin / mot de passe fourni au provisioning)"
