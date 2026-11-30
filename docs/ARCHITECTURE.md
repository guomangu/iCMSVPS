# ARCHITECTURE — Plateforme CMS Multi-Tenant (Fedora / Rootless Podman)

Ce document est issu de l'audit croisé de la spécification initiale et de
l'ancien dépôt `iVPS` (`guomangu/ivps` / `iCMSVPS`). Il documente l'architecture
finale retenue et les 12 correctifs critiques intégrés dès la conception.

## 1. Ce qui est repris d'iVPS

| Élément iVPS | Statut dans la plateforme |
| :--- | :--- |
| `scripts/common.sh` (logs couleur, `set -euo pipefail`, `load_env`, `generate_password`) | Porté vers `bootstrap/lib/common.sh`, étendu (idempotence, helpers UID/ports) |
| Logique `firewalld` de `scripts/03_firewall.sh` | Conservée dans `bootstrap/steps/04-firewall-nftables.sh` + table nft dédiée |
| Stack WireGuard `wg-easy` (Quadlet rootful, `Network=host`) | Conservée dans `bootstrap/wireguard/` comme **VPN d'administration** (`ENABLE_ADMIN_VPN=true`) |
| `config/cockpit/cockpit.conf.example` | Adapté en `bootstrap/cockpit/cockpit.conf.tmpl` (restriction WireGuard / `ADMIN_ALLOWED_IPS`) |
| `install.sh` / `scripts/0X_*.sh` | Refactorisés en `bootstrap/setup-node.sh` appelant `bootstrap/steps/01…09` |
| `uninstall.sh` / `scripts/05_uninstall.sh` | Adapté en `scripts/ops/uninstall-node.sh` (protégé par `--force-destroy`) |

## 2. Ce qui est supprimé / remplacé

- **Zoraxy** (`containers/zoraxy/`, `scripts/03_zoraxy_rules.sh`) → remplacé par
  **Caddy compilé avec `caddy-dns/infomaniak`**, piloté par API JSON sur
  `127.0.0.1:2019`.
- **pgAdmin** (`containers/pgadmin/`, `compose.yaml`) → supprimé ; les bases
  sont dans les pods tenants, sauvegardées via dumps SQL logiques.

## 3. Les 12 correctifs critiques intégrés

1. **SELinux + `/srv/tenants`** : `semanage fcontext -a -e /home /srv/tenants &&
   restorecon -Rv /srv/tenants` au bootstrap (sinon `systemd --user` ne lit pas
   les Quadlets hors de `/home` en mode Enforcing).
2. **nftables + SSRF cloud** : table dédiée `table inet cms_tenant_isolation`
   (jamais de `flush ruleset`), service systemd `After=firewalld.service` ;
   blocage de `169.254.169.254` et de l'IP publique pour `meta skuid >= 10000` ;
   port 25 toujours bloqué, 465/587 configurables (`BLOCK_SMTP_SUBMISSION`).
3. **Caddy Admin API (`@id`)** : configuration JSON de base avec sous-routeur
   `"@id": "cms_tenants_routes"`, politiques TLS distinctes (wildcard
   `*.ROOT_DOMAIN` en DNS-01 Infomaniak, domaines clients en HTTP-01),
   démarrage avec `--resume` + `sync_caddy_routes()` au boot du Control Plane.
4. **Btrfs & images** : driver Podman `overlay` (pas `btrfs`+qgroup), Simple
   Quotas si noyau ≥ 6.7 avec fallback qgroup, magasin d'images partagé en
   lecture seule (`additionalimagestores`) pré-alimenté pour les 4 CMS.
5. **systemd --user rootless** : attente active de `/run/user/$UID/bus` après
   `loginctl enable-linger`, exécution via `sudo -u tenant_$UID env
   XDG_RUNTIME_DIR=... DBUS_SESSION_BUS_ADDRESS=... systemctl --user ...`.
6. **Réseau intra-pod & CMS** : connexions DB sur `127.0.0.1`, port interne
   paramétré par template (2368 pour Ghost), `wp core install` via conteneur
   éphémère `wordpress:cli` dans le même pod/volume (`:Z`).
7. **Moindre privilège** : Control Plane sous `cms-cp`, opérations système
   déléguées à `/usr/local/libexec/cms-platform/cms-tenant-admin.sh` autorisé
   par `/etc/sudoers.d/cms-cp` (aucun argument libre non validé).
8. **Opérations longues** : table `jobs`, `GET /api/v1/jobs/{id}`, `202
   Accepted` pour backup/restore, verrous par `tenant_id`.
9. **Modèle de données** : tables `api_keys`, `jobs`, `backup_records` +
   endpoints `POST /tenants/{id}/admin-password`, `GET /tenants/{id}/logs`,
   `GET /jobs/{job_id}`.
10. **Sauvegarde du Control Plane** : snapshot à chaud SQLite (`.backup`),
    dump FOSSBilling, export `/etc/cms-platform` + `/etc/caddy` vers Restic.
11. **FOSSBilling** : `library/Server/Manager/PodmanCms.php` (convention
    officielle) + `modules/PodmanCms/` pour l'espace client.
12. **VPN WireGuard d'iVPS** conservé comme couche d'administration pour
    Cockpit/Backrest/MCP (ports jamais exposés sur Internet).

## 4. Flux de provisioning d'un tenant (10 étapes transactionnelles)

1. Validation Pydantic (slug, ressources, plafonds) + verrou tenant.
2. Allocation UID (≥ 10000) et port publié (20000-29999) en transaction DB.
3. Helper privilégié : création utilisateur `tenant_<uid>`, subvolume Btrfs,
   quota, cgroups délégués, linger.
4. Rendu des Quadlets Jinja2 + secrets (`chmod 600`) dans
   `/srv/tenants/tenant_<uid>`.
5. Attente du bus `/run/user/<uid>/bus`, `systemctl --user daemon-reload`,
   démarrage `cms-pod.service`, `podman-auto-update.timer`.
6. `init.sh` du CMS (installation automatisée, compte admin généré).
7. Vérification DNS (résolveurs publics 1.1.1.1/9.9.9.9) puis injection de la
   route Caddy dans `@id cms_tenants_routes` (sous-domaine
   `<slug>.<ROOT_DOMAIN>`).
8. Enregistrement DNS A (multi-nœuds) via API Infomaniak si multi-VPS.
9. Création de la clé API `client` scoping `allowed_tenant_id`, journalisation
   `AuditLog` (champs sensibles redactés).
10. Marquage `active` + job `done`. **En cas d'échec à l'étape k : rollback
    inverse k-1 → 1** (route Caddy, DNS, pod, utilisateur/subvolume, statut
    `error`).

## 5. Isolation réseau (test T3)

Depuis le conteneur `app` d'un tenant, doivent échouer : `127.0.0.1:2019`,
`:8000`, `:8001`, `:9090`, `:9898`, `:20002`, `169.254.169.254`, et le port 25
externe. La table `inet cms_tenant_isolation` applique ces rejets pour
`meta skuid >= 10000`.

## 6. Ports & surfaces

| Surface | Bind | Exposition |
| :--- | :--- | :--- |
| Caddy 80/443 | 0.0.0.0 | Internet (TLS) |
| Caddy Admin API 2019 | 127.0.0.1 | loopback uniquement |
| Control Plane 8000 | 127.0.0.1 | derrière `api.<ROOT_DOMAIN>` (Bearer) |
| MCP 8001 | 127.0.0.1 | WireGuard / tunnel SSH uniquement |
| Cockpit 9090 | 127.0.0.1 + wg0 | VPN ou `ADMIN_ALLOWED_IPS` |
| Backrest 9898 | 127.0.0.1 | WireGuard / tunnel SSH uniquement |
| WireGuard 51820/udp | 0.0.0.0 | Internet (VPN d'admin) |
| Tenants 20000-29999 | 127.0.0.1 | derrière Caddy uniquement |

## 7. Modèle de données (Control Plane)

`Node`, `Tenant`, `Domain`, `ApiKey` (hash SHA-256, `scope`,
`allowed_tenant_id`), `Job`, `BackupRecord`, `AuditLog` — `Job` embarque `payload_json` + `locked_at` (worker) (redaction automatique
`password|secret|token|key`). SQLite en mode WAL (`journal_mode=WAL`,
`foreign_keys=ON`), compatible PostgreSQL.

## 8. Scopes API & matrice de permissions

| Scope | Peut | Ne peut jamais |
| :--- | :--- | :--- |
| `admin` | tout | — |
| `billing` | provisionner/suspendre/supprimer (via FOSSBilling) | lire les logs CMS |
| `ai_agent` | provisionner/scaler/auditer/sauvegarder/suspendre dans les plafonds `AI_MAX_*` | `DELETE /tenants/{id}` (403), dépasser les plafonds |
| `client` | son propre tenant (`allowed_tenant_id`) uniquement | tout autre tenant (403) |

## 9. Exécution asynchrone sans broker (worker)

Pas de Redis/Celery : un petit processus `cms-worker.service`
(`app/worker.py`, `MemoryMax=256M`, même venv que le Control Plane) scrute la
table `jobs` (SQLite WAL) toutes les 2 s, réclame atomiquement le prochain job
`pending` (UPDATE conditionnel + rowcount), exécute le handler
(provision/backup/delete/restore) et journalise. Les jobs orphelins sont
remis en `pending` après `WORKER_STALE_AFTER_SECONDS`. Arrêt gracieux
SIGTERM/SIGINT. Conséquence : redémarrer `cms-control-plane.service` n'interrompt
aucun provisionnement/backup en cours.

## 10. Défense active et observabilité frugales

- **fail2ban + nftables** (`bootstrap/steps/04b-fail2ban-nftables.sh`) :
  `banaction = nftables-multiport`, jails `sshd` et `cms-api` (401 sur le
  Control Plane via journald). Empreinte RAM très faible.
- **Healthcheck** : `cms-healthcheck.timer` (10 min) ->
  `scripts/ops/healthcheck-node.sh --alert` (SELinux, Btrfs/quotas, nftables,
  Caddy/Control Plane/worker/MCP/Backrest/fail2ban/FOSSBilling/WireGuard,
  espace disque < 10 %, snapshot Restic > 26 h) + alerte webhook optionnelle
  `ALERT_WEBHOOK_URL` (anti-spam par état dans `/run`), journald sinon.
- **Fournisseur DNS découplé** : `app/services/dns_providers/`
  (`DnsProvider` Protocol, `infomaniak` par défaut, `noop` pour DNS manuel),
  sélection via `DNS_PROVIDER`.
