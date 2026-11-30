#!/usr/bin/env bash
# ==============================================================================
# change_password.sh - WordPress : wp user update (via wordpress:cli, même pod)
# Variable requise : ADMIN_PASSWORD (nouveau mot de passe).
# ==============================================================================
set -euo pipefail

: "${ADMIN_PASSWORD:? requis}"

podman run --rm --pod cms-pod \
    -v "${TENANTS_ROOT:-/srv/tenants}/tenant_${TENANT_UID:? requis}/data/html:/var/www/html:Z" \
    wordpress:cli sh -c "wp user update admin --user_pass='${ADMIN_PASSWORD}' --allow-root"

echo "Mot de passe admin WordPress mis à jour."
