#!/usr/bin/env bash
# ==============================================================================
# init.sh - WordPress : installation via conteneur éphémère wordpress:cli
# dans le MÊME pod et le MÊME volume (:Z), puis config HTTPS/reverse proxy.
# Variables requises : TENANT_UID, TENANT_SLUG, ROOT_DOMAIN, ADMIN_PASSWORD.
# ==============================================================================
set -euo pipefail

: "${TENANT_UID:? requis}"
: "${TENANT_SLUG:? requis}"
: "${ROOT_DOMAIN:? requis}"
: "${ADMIN_PASSWORD:? requis}"
TENANTS_ROOT="${TENANTS_ROOT:-/srv/tenants}"
HOME_T="${TENANTS_ROOT}/tenant_${TENANT_UID}"
URL="https://${TENANT_SLUG}.${ROOT_DOMAIN}"

wait_for_wordpress() {
    local i=0
    until podman exec cms-app curl -sf -o /dev/null http://127.0.0.1:80/ 2>/dev/null; do
        i=$((i + 1))
        [[ $i -ge 60 ]] && { echo "WordPress injoignable après 60s" >&2; return 1; }
        sleep 2
    done
}

wait_for_wordpress

podman exec cms-app wp core is-installed --allow-root >/dev/null 2>&1 || \
podman run --rm --pod cms-pod \
    --user "$(id -u):$(id -g)" \
    -v "${HOME_T}/data/html:/var/www/html:Z" \
    -e WORDPRESS_DB_HOST=127.0.0.1:3306 \
    -e WORDPRESS_DB_NAME=wordpress \
    -e WORDPRESS_DB_USER="wp_$(echo "$TENANT_SLUG" | tr - _)" \
    -e WORDPRESS_DB_PASSWORD="${DB_PASSWORD:? requis}" \
    wordpress:cli \
    sh -c "wp core install --url='${URL}' --title='${TENANT_SLUG}' \
        --admin_user=admin --admin_password='${ADMIN_PASSWORD}' \
        --admin_email=admin@${ROOT_DOMAIN} --skip-email --allow-root && \
        wp option update home '${URL}' --allow-root && \
        wp option update siteurl '${URL}' --allow-root && \
        wp config set FORCE_SSL_ADMIN true --raw --allow-root && \
        wp config set WP_HOME '${URL}' --allow-root && \
        wp config set WP_SITEURL '${URL}' --allow-root"

# Le CMS est derrière Caddy (TLS) : il doit se fier à X-Forwarded-Proto.
podman exec cms-app sh -c "grep -q HTTP_X_FORWARDED_PROTO /var/www/html/wp-config.php || \
    sed -i \"s|<?php|<?php\nif (isset(\$_SERVER['HTTP_X_FORWARDED_PROTO']) \&\& \$_SERVER['HTTP_X_FORWARDED_PROTO'] === 'https') \$_SERVER['HTTPS'] = 'on';|\" /var/www/html/wp-config.php"

echo "WordPress initialisé : ${URL} (admin / mot de passe fourni au provisioning)"
