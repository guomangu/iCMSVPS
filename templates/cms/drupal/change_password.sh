#!/usr/bin/env bash
# ==============================================================================
# change_password.sh - Drupal 11 : drush user:password sur le compte admin.
# Variable requise : ADMIN_PASSWORD (nouveau mot de passe).
# ==============================================================================
set -euo pipefail

: "${ADMIN_PASSWORD:? requis}"
: "${TENANT_UID:? requis}"

podman exec cms-app sh -c "cd /opt/drupal/web && \
    vendor/bin/drush user:password admin '${ADMIN_PASSWORD}' -y"

echo "Mot de passe admin Drupal mis à jour."
