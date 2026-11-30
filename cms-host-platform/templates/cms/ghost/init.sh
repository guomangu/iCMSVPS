#!/usr/bin/env bash
# ==============================================================================
# init.sh - Ghost : attente healthcheck, création du compte admin via l'API
# d'admin (setup) et configuration de l'URL HTTPS.
# ==============================================================================
set -euo pipefail

: "${TENANT_UID:? requis}"
: "${TENANT_SLUG:? requis}"
: "${ROOT_DOMAIN:? requis}"
: "${ADMIN_PASSWORD:? requis}"
URL="https://${TENANT_SLUG}.${ROOT_DOMAIN}"

i=0
until podman exec cms-app wget -q -O /dev/null http://127.0.0.1:2368/ 2>/dev/null; do
    i=$((i + 1))
    [[ $i -ge 60 ]] && { echo "Ghost injoignable après 60s" >&2; return 1; }
    sleep 2
done

# Configuration de l'URL de production (HTTPS derrière Caddy).
podman exec cms-app sh -c "cd /var/lib/ghost && \
    node -e \"const fs=require('fs');const p='core/server/config/env/config.production.json';\
    let c={};try{c=JSON.parse(fs.readFileSync(p))}catch(e){};\
    c.url='${URL}';c.database={client:'mysql',connection:{host:'127.0.0.1',port:3306}};\
    fs.writeFileSync(p,JSON.stringify(c,null,2))\""

# Création du compte owner via le formulaire de setup (session admin Ghost).
EMAIL="admin@${ROOT_DOMAIN}"
BLOG_TITLE="${TENANT_SLUG}"
SETUP_URL="http://127.0.0.1:2368/ghost/api/admin/setup/"
podman exec cms-app sh -c "wget -q -O- --post-data='setup%5B0%5D%5Bname%5D=Admin&setup%5B0%5D%5Bemail%5D=${EMAIL}&setup%5B0%5D%5Bpassword%5D=${ADMIN_PASSWORD}&setup%5B0%5D%5BblogTitle%5D=${BLOG_TITLE}' --header='Content-Type: application/x-www-form-urlencoded' '${SETUP_URL}' >/dev/null 2>&1 || true"

echo "Ghost initialisé : ${URL} (admin: ${EMAIL})"
