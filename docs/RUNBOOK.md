# RUNBOOK — Exploitation & reprise après sinistre

## 1. Déploiement initial (VPS Fedora Server 41+ vierge, Infomaniak)

```bash
git clone <url-du-depot> && cd <nom-du-depot>
cp .env.example .env && chmod 600 .env
# Éditer .env : ROOT_DOMAIN, INFOMANIAK_API_TOKEN, INFOMANIAK_ZONE_ID,
# RCLONE_REMOTE, éventuellement NODE_PUBLIC_IP, ADMIN_ALLOWED_IPS.
sudo ./bootstrap/setup-node.sh        # idempotent
sudo ./scripts/ops/healthcheck-node.sh
```

URLs attendues (à l'issue du healthcheck) :

- `https://billing.<ROOT_DOMAIN>` — portail client FOSSBilling
- `https://api.<ROOT_DOMAIN>/docs` — API Control Plane (Bearer)
- `https://<slug>.<ROOT_DOMAIN>` — sites tenants
- Admin (VPN WireGuard uniquement) : Cockpit `:9090`, Backrest `:9898`, MCP `:8001`

## 2. Opérations courantes

```bash
# Statut global du nœud
sudo ./scripts/ops/healthcheck-node.sh

# Créer une clé API (admin) : scope admin|billing|ai_agent|client
curl -X POST https://api.$ROOT_DOMAIN/api/v1/api-keys \
  -H "Authorization: Bearer $ADMIN_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"name":"mcp-prod","scope":"ai_agent"}'

# Provisionner un tenant (synchrone) ou asynchrone (?async=true → Job)
curl -X POST https://api.$ROOT_DOMAIN/api/v1/tenants \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"slug":"boutique1","cms_type":"prestashop","cpu_quota_percent":100,"memory_max_mb":1024,"disk_quota_gb":10}'

# Suivre une tâche longue
curl -H "Authorization: Bearer $KEY" https://api.$ROOT_DOMAIN/api/v1/jobs/<job_id>

# Backup manuel + historique
curl -X POST -H "Authorization: Bearer $KEY" https://api.$ROOT_DOMAIN/api/v1/tenants/<id>/backups?async=true
curl -H "Authorization: Bearer $KEY" https://api.$ROOT_DOMAIN/api/v1/tenants/<id>/backups

# Scaling à chaud
curl -X PATCH -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  https://api.$ROOT_DOMAIN/api/v1/tenants/<id>/resources \
  -d '{"cpu_quota_percent":200,"memory_max_mb":2048}'

# Suspension / réactivation (page suspended.html, HTTP 503)
curl -X POST -H "Authorization: Bearer $KEY" https://api.$ROOT_DOMAIN/api/v1/tenants/<id>/suspend
curl -X POST -H "Authorization: Bearer $KEY" https://api.$ROOT_DOMAIN/api/v1/tenants/<id>/unsuspend

# Logs d'un tenant (scope admin/billing/ai_agent)
curl -H "Authorization: Bearer $KEY" "https://api.$ROOT_DOMAIN/api/v1/tenants/<id>/logs?lines=200"

# Changer le mot de passe admin du CMS
curl -X POST -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  https://api.$ROOT_DOMAIN/api/v1/tenants/<id>/admin-password \
  -d '{"new_password":"..."}'
```

## 3. Rotation des clés API

1. Créer une nouvelle clé (`POST /api/v1/api-keys`) avec le scope voulu.
2. Distribuer la nouvelle clé (FOSSBilling, MCP, scripts).
3. Désactiver l'ancienne : `PATCH /api/v1/api-keys/{id} {"is_active": false}`.
4. Supprimer après période de grâce : `DELETE /api/v1/api-keys/{id}`.
5. En cas de fuite : désactiver immédiatement, auditer `GET /api/v1/audit-logs`,
   révoquer côté FOSSBilling (`FOSSBILLING_API_KEY`).

## 4. Ajout d'un second VPS Fedora (multi-nœuds)

1. Déployer le nœud 2 avec le même dépôt (mêmes `ROOT_DOMAIN` et zone DNS).
2. Enregistrer le nœud dans le Control Plane du nœud 1 :
   `POST /api/v1/nodes {"hostname":"vps2","public_ip":"…","ssh_user":"fedora","ssh_port":22}`
3. Le provisioning cible alors le nœud choisi (`node_id` dans la requête
   tenant) ; `node_executor.py` exécute le helper via SSH.
4. DNS : `infomaniak_dns.py` ajoute un enregistrement `A` par nœud pour le
   multi-A ; `dns_verifier.py` valide la propagation avant injection Caddy.
5. Migration d'un tenant entre nœuds : `sudo ./scripts/ops/migrate-tenant.sh
   --tenant tenant_10001 --target vps2`.

## 5. Sauvegarde & restauration

- Backups automatiques via Backrest (Restic chiffré vers `rclone:$RCLONE_REMOTE:/backups/cms-platform`),
  rétention 7j / 4 hebdo / 6 mensuels.
- `pre-backup-dump.sh` produit les dumps SQL à chaud de chaque tenant + le
  snapshot `.backup` de la base SQLite du Control Plane + la base FOSSBilling +
  `/etc/cms-platform` et `/etc/caddy`.
- Restauration d'un tenant :

```bash
sudo ./scripts/backup/restore-tenant.sh --tenant tenant_10001 --snapshot latest
# Arrêt app (db conservée) → restore Restic en staging → vérification intégrité
# → bascule atomique de data/html (restorecon -R) → réinjection SQL →
#   redémarrage app → attente healthcheck.
```

## 6. Reprise après sinistre total (VPS perdu)

1. Louer un nouveau VPS Fedora, refaire la Section 1 (4 commandes).
2. Sur le nouveau nœud : `sudo ./scripts/backup/setup-backrest.sh` puis
   restaurer le dépôt Restic du Control Plane :
   `restic -r rclone:$RCLONE_REMOTE:/backups/cms-platform restore latest --target /`
   (ou cibler `/var/lib/cms-platform/control-plane.db`, `/etc/cms-platform`, `/etc/caddy`).
3. `alembic upgrade head` si besoin, puis redémarrer `cms-control-plane.service`
   : `sync_caddy_routes()` re-injecte toutes les routes tenants.
4. Restaurer chaque tenant : `sudo ./scripts/backup/restore-tenant.sh --tenant tenant_<uid> --snapshot <id>`.
5. Vérifier : `sudo ./scripts/ops/healthcheck-node.sh` + T1 (WordPress HTTPS 200).

## 7. Désinstallation (staging / tests uniquement)

```bash
sudo ./scripts/ops/uninstall-node.sh --force-destroy
```

Supprime : unités systemd, utilisateurs `tenant_*`, `/srv/tenants`, table
nftables, entrées firewalld, Caddy, Control Plane, FOSSBilling. **Destructeur** :
les backups Restic distants sont conservés (révoquer la clé Restic séparément
si compromis).

## 8. Tests d'intégration (T1–T8)

```bash
sudo bash tests/integration/run-all.sh
```

Couvre : provisioning E2E < 90 s, isolation fichiers, isolation réseau (T3
critique), scaling à chaud sans changement de PID, quota disque Btrfs isolé,
backup→restore, suspend/unsuspend (503/200), résilience Caddy au redémarrage.

## 9. Worker asynchrone, jobs et reprise après redémarrage

- Les opérations longues (provision, backup, restore, suppression) sont des
  lignes `pending` dans la table `jobs` (payload embarqué), récupérées par
  `cms-worker.service` (`python -m app.worker`, poll 2 s, claim atomique,
  `MemoryMax=256M`). **Un redémarrage de l'API n'interrompt aucun job.**
- Jobs orphelins (`running` depuis > `WORKER_STALE_AFTER_SECONDS`) : remis en
  `pending` automatiquement au démarrage du worker.
- Suivi : `GET /api/v1/jobs/{job_id}` ; arrêt gracieux du worker sur
  SIGTERM/SIGINT (job en cours terminé avant sortie).

## 10. Défense active & alerting frugal

- **fail2ban** branché sur **nftables** (`banaction = nftables-multiport`) :
  jails `sshd` et `cms-api` (rafales de 401 sur le Control Plane), bannissements
  dans une table nft dédiée. Config : `FAIL2BAN_*` dans `.env`.
- **Healthcheck périodique** : `cms-healthcheck.timer` exécute
  `scripts/ops/healthcheck-node.sh --alert` toutes les 10 min (espace Btrfs,
  unités systemd critiques dont `cms-worker`, fraîcheur du dernier snapshot
  Restic < 26 h, etc.).
- **Alerte webhook optionnelle** : renseigner `ALERT_WEBHOOK_URL` (ntfy, Gotify,
  Discord, Slack). Anti-spam : un seul envoi par changement d'état (fichier
  `/run/cms-healthcheck.state`). Si vide : journalisation `journald` seule
  (`journalctl -t cms-healthcheck`), jamais d'échec.
- `fail2ban-client status` / `fail2ban-client status sshd` pour voir les bans ;
  `nft list table inet f2b-table` pour la table nftables de fail2ban.
