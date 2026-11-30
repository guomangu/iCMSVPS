# Plan d'Action — Agent de Développement Autonome
## Migration `iVPS` -> Plateforme d'Hébergement CMS Multi-Tenant (Fedora / Rootless Podman)

> **Rôle :** Agent de développement autonome (DevOps / Backend Python / PHP / Sécurité Linux)  
> **Dépôt de référence (source) :** `guomangu/ivps` (ancien dépôt `iVPS`)  
> **Référentiel fonctionnel :** `sp_cification_technique_plateforme_d_h_bergement_cms_multi_tenant_fedora_rootless_podman.md`  
> **Livrable cible :** Dépôt Git `cms-host-platform/` complet, testé, idempotent et déployable en une commande sur un VPS Fedora Server (41+) Infomaniak.

---

## 0. Règles d'exécution pour l'agent autonome

1. **Inspection préalable obligatoire :** Avant de coder, lire l'intégralité des fichiers de l'ancien dépôt `iVPS` (en particulier `bonne_pratique.md`, `Architecture de la Stack VPS.md`, `scripts/common.sh`, `scripts/03_firewall.sh`, `scripts/04_systemd_linger.sh` et `containers/wireguard/`) afin de préserver les conventions de nommage, de journalisation et de sécurité déjà validées par l'auteur.
2. **Commits atomiques et vérifiés :** Une phase n'est considérée comme terminée que lorsque ses critères de validation (*Definition of Done*) passent sans erreur (`shellcheck`, `ruff`, `pytest`, validation syntaxique PHP et tests d'intégration).
3. **Zéro secret en dur :** Aucun mot de passe, clé API ou jeton ne doit apparaître dans le code, les logs (`audit_logs`) ou les arguments de ligne de commande visibles via `ps aux`.
4. **Exécution stricte sans injection shell :** En Python, interdire `shell=True`. Toujours passer des listes d'arguments explicites (`subprocess.run([...], shell=False)`) après validation stricte Pydantic/regex.

---

## 1. Audit critique & Correctifs architecturaux (Améliorations de la spécification)

L'analyse croisée de la spécification initiale et des spécificités réelles de **Fedora 41+ / Rootless Podman 5 / Infomaniak** révèle **12 points critiques** manquants ou risqués. L'agent **doit** intégrer ces correctifs dès la conception :

| # | Domaine | Problème / Manque dans la spec initiale | Correctif obligatoire à implémenter |
| :--- | :--- | :--- | :--- |
| **1** | **SELinux + `/srv/tenants`** | Sur Fedora en mode `Enforcing`, déplacer les répertoires `HOME` hors de `/home` casse le contexte SELinux de `systemd --user` et empêche la lecture des Quadlets dans `~/.config/containers/systemd/`. | Ajouter l'équivalence SELinux dès le bootstrap : `semanage fcontext -a -e /home /srv/tenants && restorecon -Rv /srv/tenants`. |
| **2** | **`nftables` + `firewalld` + SSRF Cloud** | 1) Charger un fichier `.nft` avec `flush ruleset` effacerait toutes les règles `firewalld`. 2) Sur les VPS Infomaniak (OpenStack), les conteneurs pourraient interroger le service de métadonnées `169.254.169.254`. 3) Bloquer les ports `465`/`587` casse souvent les plugins SMTP authentifiés (ex: Brevo, Infomaniak Mail). | 1) Utiliser une table dédiée `table inet cms_tenant_isolation` (sans jamais flusher les autres tables), rechargée via un service systemd ordonné `After=firewalld.service`. 2) Bloquer `169.254.169.254` et l'IP publique de l'hôte sur les ports d'admin pour `meta skuid >= 10000`. 3) Toujours bloquer le port `25`, mais rendre le blocage de `465`/`587` configurable via `.env` (`BLOCK_SMTP_SUBMISSION=false` par défaut). |
| **3** | **Caddy Admin API (`@id`)** | Un `Caddyfile` standard ne permet pas de déclarer nativement un bloc `@id: "cms_tenants_routes"` adressable par `POST /id/...`. De plus, les modifications API sont perdues au redémarrage sans `--resume` ou réconciliation. | Piloter Caddy avec une configuration **JSON de base** (`bootstrap/caddy/config.base.json`) contenant explicitement `"@id": "cms_tenants_routes"`, les politiques TLS distinctes (wildcard `*.ROOT_DOMAIN` en DNS-01 Infomaniak, domaines clients en ACME HTTP-01), lancer Caddy avec `--resume` **et** conserver la routine `sync_caddy_routes()` au démarrage du Control Plane. |
| **4** | **Btrfs Quotas & Images Podman** | 1) Utiliser le driver de stockage Podman `btrfs` avec `qgroup` dégrade fortement les performances. 2) Stocker les images Docker dans chaque subvolume tenant gaspille ~1,5 Go par tenant et fausse le quota disque vendu au client. | 1) Forcer `driver = "overlay"` dans `/etc/containers/storage.conf`. 2) Sur noyau Fedora $\ge 6.7$, privilégier les **Simple Quotas** (`btrfs quota enable --simple /srv/tenants`) si supporté, avec fallback automatique sur `qgroup` classique. 3) Configurer un magasin d'images partagé en lecture seule (`additionalimagestores = ["/var/lib/containers/shared-images"]`) pré-alimenté pour les 4 CMS afin de diviser par 10 le temps de provisioning et ne compter dans le quota client que ses propres données. |
| **5** | **Pilotage `systemd --user` en Rootless** | Appeler `systemctl --user` pour `tenant_<uid>` depuis un script d'orchestration échoue fréquemment sans le bus D-Bus de session actif. | Attendre activement l'apparition de `/run/user/${UID}/bus` après `loginctl enable-linger`, puis exécuter systématiquement via `systemd-run`/`machinectl` ou `sudo -u tenant_${UID} env XDG_RUNTIME_DIR=/run/user/${UID} DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${UID}/bus systemctl --user ...`. |
| **6** | **Réseau intra-Pod Podman & Spécificités CMS** | Dans un Pod Podman, `app` et `db` partagent le même espace réseau (`127.0.0.1`). De plus : Ghost écoute sur le port `2368` (pas `80`) et requiert **MySQL 8** ; l'image `wordpress:latest` n'inclut pas **WP-CLI**. | 1) Configurer toutes les connexions DB applicatives sur `127.0.0.1` (`3306` ou `5432`). 2) Paramétrer `app_internal_port` par template (`80` pour WP/Drupal/PrestaShop, `2368` pour Ghost). 3) Pour WordPress, exécuter `wp core install` via un conteneur éphémère `wordpress:cli` attaché au même pod et au même volume (`:Z`). |
| **7** | **Moindre privilège du Control Plane** | Faire tourner une API FastAPI exposée (même via TLS) directement sous l'utilisateur `root` crée une surface d'attaque critique. | Exécuter `cms-control-plane.service` sous un utilisateur dédié `cms-cp` et déléguer les opérations système privilégiées à un jeu restreint de scripts d'exécution audités (`/usr/local/libexec/cms-platform/`) autorisés via un fichier `/etc/sudoers.d/cms-cp` strict (zéro argument libre non validé). |
| **8** | **Opérations longues & Concurrence** | Le provisioning (30–90 s), les backups et les restaurations peuvent dépasser les timeouts HTTP de FOSSBilling/Caddy. Deux actions simultanées sur un même tenant peuvent corrompre son état. | Ajouter une table `jobs` (tâches asynchrones + statut + erreur) avec endpoint `GET /api/v1/jobs/{job_id}`, un paramètre optionnel `?async=true` (ou retour `202 Accepted` pour backup/restore) et un verrouillage par `tenant_id` (`asyncio.Lock` + champ `status` transactionnel en DB). |
| **9** | **Modèle de données & Endpoints manquants** | 1) La spec mentionne `changeAccountPassword()` dans FOSSBilling, mais aucun endpoint API n'existe pour changer le mot de passe CMS. 2) Aucun endpoint dédié pour les logs. 3) Pas de table `api_keys` (nécessaire pour l'isolation du scope `client`) ni `backup_records`. | Ajouter les tables `api_keys` (hash SHA-256/Argon2, `scope`, `tenant_id` optionnel), `jobs`, `backup_records`. Ajouter les endpoints `POST /api/v1/tenants/{id}/admin-password`, `GET /api/v1/tenants/{id}/logs`, et `GET /api/v1/jobs/{job_id}`. |
| **10** | **Sauvegarde du Control Plane lui-même** | Le plan de sauvegarde ne couvre que `/srv/tenants/*`. En cas de perte totale du VPS, la base SQLite du Control Plane, les routes et les clés seraient perdus. | Étendre `pre-backup-dump.sh` pour effectuer un snapshot cohérent à chaud de la DB Control Plane (`sqlite3 ... ".backup ..."`), de la DB FOSSBilling et de `/etc/cms-platform/` + `/etc/caddy/` vers le dépôt Restic chiffré. |
| **11** | **Structure réelle FOSSBilling** | La spec place `Server_Manager_PodmanCms.php` dans `modules/PodmanCms/`. Dans FOSSBilling, les gestionnaires de serveur doivent être placés dans `library/Server/Manager/PodmanCms.php`. | Respecter la convention officielle FOSSBilling : `library/Server/Manager/PodmanCms.php` pour le connecteur de provisioning et `modules/PodmanCms/` pour l'extension/widget de l'espace client. |
| **12** | **Réutilisation du VPN WireGuard d'`iVPS`** | La spec demande de restreindre Cockpit (`:9090`), Backrest (`:9898`) et MCP (`:8001`). L'ancien dépôt `iVPS` possède déjà une implémentation complète de WireGuard (`wg-easy`) en Quadlet. | Conserver et moderniser la brique WireGuard d'`iVPS` comme **couche VPN d'administration optionnelle (activée par défaut)** permettant d'accéder à Cockpit, Backrest et MCP sans jamais exposer leurs ports sur Internet. |

---

## 2. Matrice de réutilisation & migration depuis `guomangu/ivps`

Lors de la Phase 0, l'agent doit inspecter l'ancien dépôt `iVPS` et appliquer la stratégie suivante :

| Fichiers / Dossiers `iVPS` | Décision | Action concrète pour le nouveau projet |
| :--- | :--- | :--- |
| `bonne_pratique.md`, `Architecture de la Stack VPS.md` | **Auditer & Aligner** | Extraire les conventions de codage Bash, les choix SELinux/Podman validés et les contraintes Infomaniak pour les intégrer dans `docs/ARCHITECTURE.md`. |
| `scripts/common.sh` | **Réutiliser & Étendre** | Migrer vers `bootstrap/lib/common.sh` (fonctions de logs couleur, `require_root`, gestion d'erreurs `set -euo pipefail`, chargement sécurisé `.env`, helpers d'idempotence). |
| `install.sh`, `scripts/01_install_deps.sh`, `03_configure.sh`, `04_systemd_linger.sh` | **Refactoriser** | Transformer en modules numérotés appelés par `bootstrap/setup-node.sh` (ajout Btrfs, `cgroups v2`, `dnf-automatic`, Python 3.12+, Restic/Rclone, SELinux `fcontext`). |
| `scripts/03_firewall.sh` | **Refactoriser & Durcir** | Conserver la logique `firewalld` éprouvée et y greffer l'installation persistante de `bootstrap/firewall/tenant-isolation.nft` (isolation `skuid >= 10000` + blocage `169.254.169.254`). |
| `config/cockpit/cockpit.conf.example` | **Réutiliser** | Adapter pour restreindre Cockpit à l'interface WireGuard ou aux `ADMIN_ALLOWED_IPS` (et configurer `Origins` si proxy Caddy). |
| `containers/wireguard/wg-easy.container.in`, `config/modules-load/ivps-wireguard.conf`, `config/sysctl/99-ivps-wireguard.conf`, `scripts/*wireguard*` | **Conserver (Module Admin VPN)** | Migrer dans `bootstrap/wireguard/` comme composant activable via `ENABLE_ADMIN_VPN=true` dans `.env` pour sécuriser Cockpit, Backrest et MCP. |
| `config/sysctl/99-ivps-ports.conf` | **Évaluer** | Vérifier si `net.ipv4.ip_unprivileged_port_start` est requis : inutile pour les tenants (ports `20000-29999`), mais utile uniquement si Caddy tourne en rootless. Ne pas abaisser globalement pour les tenants si Caddy utilise `CAP_NET_BIND_SERVICE`. |
| `containers/zoraxy/`, `scripts/03_zoraxy_rules.sh` | **Supprimer / Remplacer** | Remplacé intégralement par **Caddy + `caddy-dns/infomaniak`** piloté par API JSON (`:2019`). |
| `containers/pgadmin/`, `compose.yaml` | **Supprimer** | Remplacé par les Quadlets isolés par tenant et le déploiement Quadlet de FOSSBilling. |
| `uninstall.sh`, `scripts/05_uninstall.sh` | **Adapter** | Recréer un script `scripts/ops/uninstall-node.sh` (protégé par `--force-destroy`) très utile pour les cycles de tests d'intégration sur VPS de staging. |

---

## 3. Arborescence cible enrichie (`cms-host-platform/`)

L'arborescence de la spécification initiale est complétée comme suit (les ajouts/corrections sont marqués `[+]`) :

```text
cms-host-platform/
├── README.md
├── .env.example
├── .gitignore
├── docs/                                    [+] Documentation issue de l'audit iVPS
│   ├── ARCHITECTURE.md                      [+] Architecture finale + schémas sécurité
│   └── RUNBOOK.md                           [+] Procédures d'exploitation & reprise après sinistre
├── bootstrap/
│   ├── setup-node.sh                        # Orchestrateur idempotent principal
│   ├── lib/
│   │   └── common.sh                        [+] Repris et enrichi depuis iVPS
│   ├── steps/                               [+] Découpage modulaire (inspiration iVPS)
│   │   ├── 01-os-packages.sh
│   │   ├── 02-storage-btrfs-selinux.sh
│   │   ├── 03-cgroups-podman-shared-store.sh
│   │   ├── 04-firewall-nftables.sh
│   │   ├── 05-caddy-install.sh
│   │   ├── 06-wireguard-admin.sh            [+] Repris de iVPS (optionnel via .env)
│   │   ├── 07-backrest-rclone.sh
│   │   ├── 08-control-plane-mcp.sh
│   │   └── 09-fossbilling.sh
│   ├── caddy/
│   │   ├── build-caddy.sh
│   │   ├── config.base.json.tmpl            [+] Remplace Caddyfile.base pour supporter @id nativement
│   │   └── suspended.html
│   ├── cockpit/
│   │   └── cockpit.conf.tmpl                [+] Repris de iVPS
│   ├── wireguard/                           [+] Repris de iVPS
│   │   ├── wg-easy.container.in
│   │   ├── modules-load.conf
│   │   └── sysctl.conf
│   ├── podman/
│   │   └── storage.conf                     [+] Force overlay + additionalimagestores
│   ├── systemd/
│   │   ├── cgroups-delegate.conf
│   │   ├── cms-tenant-isolation.service     [+] Charge tenant-isolation.nft après firewalld
│   │   ├── cms-control-plane.service
│   │   └── cms-mcp-server.service
│   └── firewall/
│       └── tenant-isolation.nft
├── control-plane/
│   ├── pyproject.toml
│   ├── alembic.ini                          [+]
│   ├── alembic/
│   ├── privileged-helpers/                  [+] Scripts audités appelés via sudoers par cms-cp
│   │   ├── cms-tenant-admin.sh              [+] Création/suppression user, Btrfs, cgroups, systemd --user
│   │   └── sudoers-cms-cp                   [+] Règles sudoers minimales
│   └── app/
│       ├── main.py
│       ├── config.py
│       ├── database.py
│       ├── models.py                        # Node, Tenant, Domain, ApiKey, Job, BackupRecord, AuditLog
│       ├── schemas.py
│       ├── auth.py                          # Bearer haché + scopes + ownership client
│       ├── locking.py                       [+] Verrous par tenant (anti-race condition)
│       ├── routers/
│       │   ├── tenants.py                   # Inclut /admin-password et /logs
│       │   ├── domains.py
│       │   ├── backups.py
│       │   ├── templates.py
│       │   ├── nodes.py
│       │   └── jobs.py                      [+] Suivi des tâches longues
│       └── services/
│           ├── node_executor.py
│           ├── tenant_provisioner.py
│           ├── resource_scaler.py
│           ├── caddy_client.py
│           ├── infomaniak_dns.py
│           ├── dns_verifier.py
│           └── backup_manager.py
├── templates/
│   └── cms/
│       ├── wordpress/                       # Quadlets + init.sh (via wordpress:cli) + change_password.sh
│       ├── ghost/                           # Quadlets (MySQL 8 + port 2368) + init.sh
│       ├── drupal/                          # Quadlets (PostgreSQL 16) + init.sh
│       └── prestashop/                      # Quadlets (MariaDB) + init.sh
├── scripts/
│   ├── backup/
│   │   ├── pre-backup-dump.sh               # Tenants SQL + Control Plane SQLite WAL + FOSSBilling
│   │   ├── restore-tenant.sh
│   │   └── setup-backrest.sh
│   └── ops/
│       ├── healthcheck-node.sh
│       ├── migrate-tenant.sh
│       ├── refresh-shared-images.sh         [+] Met à jour le magasin d'images partagé
│       └── uninstall-node.sh                [+] Inspiré d'iVPS (pour staging/tests)
├── mcp-server/
│   ├── pyproject.toml
│   └── server.py
├── fossbilling/
│   ├── quadlets/                            # Déploiement Rootless Podman (FOSSBilling + MariaDB + Cron)
│   └── extensions/
│       ├── library/Server/Manager/
│       │   └── PodmanCms.php                [+] Emplacement conforme FOSSBilling
│       └── modules/PodmanCms/               [+] Extension espace client (domaines, quotas, backups)
└── tests/
    ├── unit/
    └── integration/
```

---

## 4. Plan d'exécution séquentiel par phases

### Phase 0 — Audit de `iVPS` & Initialisation du dépôt
**Objectif :** Capitaliser sur l'existant sans hériter de dette technique (Zoraxy/pgAdmin) et poser le harnais qualité.

- **Tâches :**
  1. Lire tous les fichiers de `guomangu/ivps` (`README.md`, `bonne_pratique.md`, `Architecture de la Stack VPS.md`, `.env.example`, `scripts/*`, `config/*`, `containers/wireguard/*`).
  2. Produire `docs/ARCHITECTURE.md` documentant ce qui est repris de `iVPS` et les écarts corrigés par rapport à la spécification initiale.
  3. Initialiser la structure complète de `cms-host-platform/`, `.gitignore`, et `.env.example` (incluant : `ROOT_DOMAIN`, `INFOMANIAK_API_TOKEN`, `INFOMANIAK_ZONE_ID`, `TENANTS_STORAGE_MODE=loopback|device`, `TENANTS_BLOCK_DEVICE`, `TENANTS_IMAGE_SIZE_GB`, `ENABLE_ADMIN_VPN=true`, `ADMIN_ALLOWED_IPS`, `BLOCK_SMTP_SUBMISSION=false`, `RCLONE_REMOTE`, `RESTIC_PASSWORD_FILE`, `AI_MAX_CPU_PERCENT`, `AI_MAX_MEMORY_MB`, `AI_MAX_DISK_GB`, `SMTP_RELAY_*`).
  4. Configurer les outils de lint/test dès le départ : `ruff` + `pytest` (Python), `shellcheck` (Bash), `php -l` (PHP).

- **Validation (DoD Phase 0) :**
  - Arborescence propre, `.env.example` exhaustif et documenté, aucun artefact Zoraxy ou pgAdmin présent.

---

### Phase 1 — Socle Fedora, Btrfs, SELinux, Isolation Réseau & VPN Admin (`bootstrap/`)
**Objectif :** Rendre un VPS Fedora Server vierge conforme à tous les invariants de sécurité et de ressources, de façon 100 % idempotente.

- **Tâches :**
  1. Porter `scripts/common.sh` depuis `iVPS` vers `bootstrap/lib/common.sh` (gestion stricte d'erreurs, logs horodatés, génération sécurisée de secrets via `openssl rand`).
  2. Implémenter `01-os-packages.sh` : installation des paquets Fedora (`podman`, `cockpit`, `cockpit-podman`, `cockpit-storaged`, `dnf-automatic`, `btrfs-progs`, `nftables`, `firewalld`, `restic`, `rclone`, `sqlite`, `python3`, `python3-pip`, `jq`, `curl`, `tar`, `zstd`, `policycoreutils-python-utils`, `golang` ou binaire `xcaddy`), activation `cockpit.socket` et `dnf-automatic.timer` (mises à jour sécurité auto).
  3. Implémenter `02-storage-btrfs-selinux.sh` :
     - Montage Btrfs sur `/srv/tenants` (mode `device` ou `loopback` persistant via `/etc/fstab`).
     - Activation des quotas (`btrfs quota enable --simple /srv/tenants` avec fallback `btrfs quota enable /srv/tenants`).
     - Correction SELinux critique : `semanage fcontext -a -e /home /srv/tenants && restorecon -Rv /srv/tenants`.
     - Répertoires système `/etc/cms-platform` (`chmod 750`), `/var/lib/cms-platform` et `/var/log/cms-platform`.
  4. Implémenter `03-cgroups-podman-shared-store.sh` :
     - Déploiement `/etc/systemd/system/user@.service.d/delegate.conf` (`Delegate=cpu cpuset io memory pids`) + `daemon-reload`.
     - Déploiement `/etc/containers/storage.conf` imposant `driver = "overlay"` et `additionalimagestores = ["/var/lib/containers/shared-images"]`.
     - Création de `scripts/ops/refresh-shared-images.sh` pour pré-télécharger les images officielles des 4 CMS dans le magasin partagé.
  5. Implémenter `04-firewall-nftables.sh` et `bootstrap/firewall/tenant-isolation.nft` :
     - `firewalld` : ouvrir uniquement `22/tcp`, `80/tcp`, `443/tcp` (et le port UDP WireGuard si activé). Restreindre `9090/tcp` à `ADMIN_ALLOWED_IPS` ou à l'interface WireGuard.
     - Table `nftables` isolée `table inet cms_tenant_isolation` (chaîne `output`, priorité `0`, **sans** `flush ruleset`) :
       - Rejeter pour `meta skuid >= 10000` :
         - `tcp dport 25` (et `465, 587` si `BLOCK_SMTP_SUBMISSION=true`).
         - `ip daddr 169.254.169.254` (blocage métadonnées OpenStack Infomaniak).
         - Sur `oifname "lo"` **et** sur l'IP publique de l'hôte : ports `2019, 8000, 8001, 9090, 9898, 20000-29999`.
     - Service `cms-tenant-isolation.service` (`After=firewalld.service`, `WantedBy=multi-user.target`) pour la persistance après reboot ou `firewall-cmd --reload`.
  6. Implémenter `06-wireguard-admin.sh` en adaptant la stack `wg-easy` de `iVPS` (conditionnée par `ENABLE_ADMIN_VPN=true`), plus `bootstrap/cockpit/cockpit.conf.tmpl`.

- **Validation (DoD Phase 1) :**
  - `shellcheck` passe à 0 avertissement sur tous les scripts `.sh`.
  - L'exécution de `setup-node.sh` deux fois de suite ne produit aucune erreur (idempotence).
  - `nft list table inet cms_tenant_isolation` affiche bien les règles sans impacter `firewalld`.
  - `semanage fcontext -l | grep /srv/tenants` confirme l'équivalence `/home`.

---

### Phase 2 — Reverse Proxy Caddy JSON, TLS Wildcard & DNS Infomaniak
**Objectif :** Mettre en place un routage dynamique à chaud fiable, persistant et sans coupure.

- **Tâches :**
  1. Implémenter `bootstrap/caddy/build-caddy.sh` compilant Caddy avec `github.com/caddy-dns/infomaniak` via `xcaddy` (ou réutilisation du binaire si déjà présent à la bonne version).
  2. Créer `bootstrap/caddy/config.base.json.tmpl` :
     - `admin.listen = "127.0.0.1:2019"`.
     - `apps.tls.automation.policies` :
       - Politique 1 : sujets `["*.${ROOT_DOMAIN}", "${ROOT_DOMAIN}"]` utilisant l'émetteur ACME avec challenge DNS-01 `infomaniak` (`{env.INFOMANIAK_API_TOKEN}`).
       - Politique 2 (défaut) : challenge HTTP-01 / TLS-ALPN-01 pour les domaines personnalisés clients.
     - Routes statiques initiales : `billing.${ROOT_DOMAIN}` (vers FOSSBilling), `api.${ROOT_DOMAIN}` (vers Control Plane `127.0.0.1:8000`).
     - Sous-routeur dédié portant `"@id": "cms_tenants_routes"` pour l'injection dynamique des routes tenants.
  3. Configurer `caddy.service` avec `/etc/caddy/caddy.env` (`chmod 600`) et démarrage avec `--config /etc/caddy/config.json --resume`.
  4. Créer une page `bootstrap/caddy/suspended.html` sobre et responsive (HTTP 503/402).
  5. Implémenter les services Python asynchrones (`httpx`) :
     - `control-plane/app/services/caddy_client.py` : ajout route, passage en mode suspendu (`PATCH /id/...`), réactivation, suppression, et `sync_caddy_routes()` au démarrage du Control Plane.
     - `control-plane/app/services/infomaniak_dns.py` : client API v2 Infomaniak (`POST`/`DELETE` enregistrements `A` pour le mode multi-nœuds).
     - `control-plane/app/services/dns_verifier.py` : interrogation résolveurs publics (`1.1.1.1`, `9.9.9.9` via `dnspython`) vérifiant `A -> node.public_ip` ou `CNAME -> default_subdomain` avant toute injection Caddy.

- **Validation (DoD Phase 2) :**
  - Tests unitaires `pytest` sur les payloads JSON Caddy, la logique de réconciliation, le client Infomaniak (mocké) et `dns_verifier.py`.
  - Validation du JSON Caddy généré via `caddy validate --config ...`.

---

### Phase 3 — Modèle de données, Sécurité API & Socle Control Plane (`control-plane/`)
**Objectif :** Construire le cœur d'orchestration FastAPI typé, auditable, concurrent-safe et à moindre privilège.

- **Tâches :**
  1. Implémenter `models.py` (SQLAlchemy 2.0) et la migration initiale Alembic :
     - `Node` (avec insertion automatique du nœud local au premier démarrage),
     - `Tenant`,
     - `Domain`,
     - `ApiKey` (`id`, `name`, `key_prefix`, `key_hash`, `scope`, `allowed_tenant_id`, `is_active`, `created_at`, `last_used_at`),
     - `Job` (`id`, `job_type`, `tenant_id`, `status`, `progress_step`, `result_json`, `error_message`, `created_at`, `finished_at`),
     - `BackupRecord` (`id`, `tenant_id`, `snapshot_id`, `size_bytes`, `status`, `triggered_by`, `created_at`),
     - `AuditLog` (avec redaction automatique des champs sensibles comme `password`, `secret`, `token`).
  2. Activer SQLite en mode `WAL` (`PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;`) tout en garantissant la compatibilité PostgreSQL.
  3. Implémenter `schemas.py` (Pydantic v2) avec validations strictes :
     - `slug` : `^[a-z0-9][a-z0-9-]{2,24}$` (liste noire des slugs réservés : `api`, `billing`, `admin`, `mail`, `www`, `mcp`, `cockpit`, `backrest`).
     - `hostname` : validation RFC 1123 stricte (rejet IP brutes, caractères shell, wildcards non autorisés, sous-domaines système).
     - Bornes ressources (CPU, RAM, disque, IO, tasks) + vérification des plafonds IA (`AI_MAX_*`) lorsque `scope == "ai_agent"`.
  4. Implémenter `auth.py` :
     - Vérification Bearer Token en temps constant (`hmac.compare_digest` sur hash).
     - Matrice de permissions stricte par scope (`admin`, `billing`, `ai_agent`, `client`).
     - Vérification d'appartenance : une clé `client` ne peut accéder qu'à son propre `allowed_tenant_id` (sinon `403`).
     - Blocage explicite de `DELETE /api/v1/tenants/{id}` pour `ai_agent` (`403 Forbidden`).
  5. Implémenter l'abstraction d'exécution sécurisée :
     - `control-plane/privileged-helpers/cms-tenant-admin.sh` : script unique à sous-commandes strictes (`create-user`, `delete-user`, `set-cgroups`, `set-btrfs-quota`, `systemd-user`, `write-quadlets`, `read-metrics`, `read-logs`) validant tous ses paramètres (UID $\ge 10000$, chemins confinés dans `/srv/tenants/tenant_*`).
     - `control-plane/privileged-helpers/sudoers-cms-cp` autorisant l'utilisateur `cms-cp` à n'exécuter que ce helper.
     - `services/node_executor.py` capable d'exécuter ce helper localement (`subprocess.run(..., shell=False)`) ou sur un nœud Fedora distant via SSH (préparation multi-VPS).
  6. Implémenter `locking.py` pour sérialiser les mutations sur un même tenant et éviter toute race condition sur l'allocation d'UID/ports (transaction DB avec séquence monotone).
  7. Exposer les routeurs REST complets : `templates.py`, `nodes.py`, `tenants.py` (incluant `POST /tenants/{id}/admin-password` et `GET /tenants/{id}/logs`), `domains.py`, `backups.py`, `jobs.py`.

- **Validation (DoD Phase 3) :**
  - OpenAPI (`/openapi.json`) généré sans erreur.
  - Tests unitaires d'authentification, scopes, redaction des logs d'audit, validation anti-injection (tentatives `;`, `|`, `$(...)`, `../`, null bytes) et verrous concurrents tous verts.

---

### Phase 4 — Provisioning Rootless Podman, Templates Quadlets (4 CMS) & Scaling à chaud
**Objectif :** Automatiser le cycle de vie complet de chaque CMS en respectant l'isolation totale et le scaling sans coupure.

- **Tâches :**
  1. Créer le catalogue `templates/cms/` avec un fichier `manifest.json` par CMS (ressources minimales, port interne, type de DB, images) et les templates Jinja2 complets :
     - **`wordpress/`** : `cms.network`, `cms.pod` (port `80`), `db.container` (`mariadb:11.4`), `app.container` (`wordpress:latest`), `init.sh` (via conteneur `wordpress:cli` pour `wp core install` + configuration HTTPS/reverse proxy `$_SERVER['HTTP_X_FORWARDED_PROTO']`), `change_password.sh` (`wp user update`).
     - **`ghost/`** : `cms.network`, `cms.pod` (port `2368`), `db.container` (`mysql:8.4`), `app.container` (`ghost:5-alpine`), `init.sh` (attente healthcheck + création utilisateur/configuration URL HTTPS).
     - **`drupal/`** : `cms.network`, `cms.pod` (port `80`), `db.container` (`postgres:16-alpine`), `app.container` (`drupal:11-apache`), `init.sh` (installation automatisée DB + compte admin + `trusted_host_patterns`).
     - **`prestashop/`** : `cms.network`, `cms.pod` (port `80`), `db.container` (`mariadb:11.4`), `app.container` (`prestashop/prestashop:8`), `init.sh` (auto-install via variables `PS_INSTALL_AUTO=1`, `DB_SERVER=127.0.0.1`, `PS_ENABLE_SSL=1`, suppression sécurisée du dossier `/install` si nécessaire).
     - **Règles communes aux 4 CMS :**
       - Tous les volumes montés avec `:Z` (SELinux).
       - `AutoUpdate=registry` + `NoNewPrivileges=true` + `DropCapability=ALL` (avec uniquement les capabilities minimales requises).
       - Secrets injectés dans `/srv/tenants/tenant_${UID}/secrets/*.env` (`chmod 600`, propriétaire `tenant_${UID}`).
       - Options réseau rootless `pasta` configurées avec `--no-map-gw`.
  2. Implémenter `services/tenant_provisioner.py` selon la séquence transactionnelle en 10 étapes :
     - En cas d'échec à l'étape $k$, exécuter automatiquement le rollback inverse ($k-1 \to 1$) : suppression route Caddy, suppression DNS, arrêt pod, suppression utilisateur + subvolume Btrfs, passage du tenant en statut `error` avec journalisation propre.
     - Attente active du bus `/run/user/${UID}/bus` avant `systemctl --user daemon-reload && systemctl --user start cms-pod.service`.
     - Activation de `podman-auto-update.timer` par tenant.
  3. Implémenter `services/resource_scaler.py` :
     - Scaling à chaud `systemctl set-property user-${UID}.slice CPUQuota=... MemoryMax=... TasksMax=... IOWeight=...`.
     - Quota disque Btrfs : lecture préalable de l'usage courant (`btrfs qgroup show --raw`) afin de refuser proprement (HTTP `409 Conflict`) une réduction inférieure à l'espace occupé, puis application de `btrfs qgroup limit`.
     - Collecte métriques temps réel (CPU, RAM courante `MemoryCurrent`, disque Btrfs utilisé/limite, état des conteneurs du pod).
  4. Implémenter la mise à jour du domaine principal dans les CMS (ex: `wp option update home/siteurl` lors d'un `attach_custom_domain(..., set_as_primary=True)`).

- **Validation (DoD Phase 4) :**
  - Tests unitaires rendant les Quadlets des 4 CMS et vérifiant la syntaxe INI, les labels `:Z`, les ports et l'absence de secrets en clair.
  - Test d'intégration : création complète WordPress accessible en HTTPS (HTTP 200) en $< 90\text{ s}$.

---

### Phase 5 — Sauvegardes Cohérentes (Backrest + Restic + Rclone) & Restauration
**Objectif :** Garantir des sauvegardes chiffrées incrémentales vers Drive/kDrive/S3 et une restauration fiable en un clic.

- **Tâches :**
  1. Implémenter `scripts/backup/pre-backup-dump.sh` :
     - Supporte un mode global (tous tenants actifs + infrastructure) et un mode unitaire (`--tenant tenant_<uid>`).
     - Dump SQL logique à chaud par type de DB (`mariadb-dump --single-transaction`, `mysqldump`, `pg_dumpall`), compression `zstd`, écriture atomique (fichier temporaire puis `mv` uniquement si code retour `0`).
     - Dump cohérent de la base SQLite WAL du Control Plane (`sqlite3 ... ".backup ..."`) et de la base FOSSBilling, plus export des configs `/etc/cms-platform` et `/etc/caddy`.
  2. Implémenter `scripts/backup/setup-backrest.sh` :
     - Installation de Backrest écoutant exclusivement sur `127.0.0.1:9898`.
     - Initialisation sécurisée de `/etc/cms-platform/restic.key` (`chmod 600`) si absente.
     - Configuration du dépôt Restic via Rclone (`rclone:${RCLONE_REMOTE}:/backups/cms-platform`) avec exclusions strictes de `/data/db` brut (seuls les dumps SQL + `/data/html` + `secrets/` + `.config/containers/systemd/` sont sauvegardés).
     - Politique de rétention par défaut (`--keep-daily 7 --keep-weekly 4 --keep-monthly 6`).
  3. Implémenter `scripts/backup/restore-tenant.sh` :
     - Arrêt propre de `app.service` (maintien de `db.service`).
     - Restauration Restic dans un répertoire staging temporaire, vérification d'intégrité, bascule atomique de `data/html` (avec `restorecon -R` SELinux !), réinjection du dump SQL, redémarrage de `app.service`, attente du healthcheck.
  4. Connecter `services/backup_manager.py` aux endpoints `/api/v1/tenants/{id}/backups` (exécutés en tâches asynchrones suivies via `Job`).

- **Validation (DoD Phase 5) :**
  - Test d'intégration complet : création d'un contenu dans WordPress -> backup vers un remote Rclone local/test -> suppression du contenu -> restauration -> vérification du retour du contenu et de l'absence d'erreur SELinux.

---

### Phase 6 — Serveur MCP pour Pilotage IA Sécurisé (`mcp-server/`)
**Objectif :** Exposer un pilotage déclaratif sûr pour les agents IA (Claude, Gemini, agents locaux) sans aucun accès shell.

- **Tâches :**
  1. Implémenter `mcp-server/server.py` avec `fastmcp` (Python) consommant uniquement le Control Plane API via une clé dédiée `scope=ai_agent`.
  2. Implémenter les outils typés avec docstrings précises et gestion d'erreurs structurée :
     - `list_tenants(status?: str)`
     - `get_tenant_metrics(tenant_id: str, include_logs: bool = True, log_lines: int = 50)`
     - `provision_cms_tenant(slug: str, cms_type: str, cpu_percent: int, memory_mb: int, disk_gb: int)`
     - `scale_tenant_resources(tenant_id: str, cpu_percent?: int, memory_mb?: int, disk_gb?: int)`
     - `attach_custom_domain(tenant_id: str, hostname: str, set_as_primary: bool = False)`
     - `trigger_tenant_backup(tenant_id: str)`
     - `list_tenant_backups(tenant_id: str)`
     - `suspend_tenant(tenant_id: str, reason: str)`
     - `unsuspend_tenant(tenant_id: str)`
     - `get_job_status(job_id: str)` `[+]` (pour suivre les actions asynchrones)
  3. Vérifier les garde-fous obligatoires :
     - Aucun outil `delete_tenant` exposé.
     - Validation des plafonds `AI_MAX_CPU_PERCENT`, `AI_MAX_MEMORY_MB`, `AI_MAX_DISK_GB` côté MCP **et** côté Control Plane (défense en profondeur).
     - Support double transport : `stdio` (usage local/SSH) et Streamable HTTP/SSE sur `127.0.0.1:8001` (protégé par token et accessible uniquement via WireGuard ou tunnel SSH).
  4. Créer l'unité `bootstrap/systemd/cms-mcp-server.service`.

- **Validation (DoD Phase 6) :**
  - Tests unitaires vérifiant le schéma de chaque outil MCP, le rejet des quotas hors plafond et l'impossibilité de supprimer un tenant.

---

### Phase 7 — Portail Client & Facturation (`fossbilling/`)
**Objectif :** Connecter le cycle de vie commercial et offrir un espace client autonome.

- **Tâches :**
  1. Créer la stack Quadlet Rootless dédiée `fossbilling/quadlets/` (utilisateur système dédié `fossbilling`, UID dédié `< 10000` hors plage tenants, pod FOSSBilling + MariaDB + timer systemd exécutant `cron.php` toutes les 5 minutes).
  2. Développer `fossbilling/extensions/library/Server/Manager/PodmanCms.php` (étendant `Server_Manager`) :
     - `testConnection()` -> `GET /api/v1/nodes`
     - `createAccount()` -> `POST /api/v1/tenants` (mapping config package -> `cms_type`, `cpu_quota_percent`, `memory_max_mb`, `disk_quota_gb`)
     - `suspendAccount()` -> `POST /api/v1/tenants/{id}/suspend`
     - `unsuspendAccount()` -> `POST /api/v1/tenants/{id}/unsuspend`
     - `cancelAccount()` -> `DELETE /api/v1/tenants/{id}?final_backup=true`
     - `changeAccountPackage()` -> `PATCH /api/v1/tenants/{id}/resources`
     - `changeAccountPassword()` -> `POST /api/v1/tenants/{id}/admin-password`
  3. Développer le module espace client `fossbilling/extensions/modules/PodmanCms/` :
     - Contrôleur backend PHP authentifié faisant office de proxy sécurisé vers le Control Plane (le navigateur client ne voit jamais la clé API globale).
     - Vue Twig intégrée à la fiche service client : affichage URL/identifiants, jauges RAM/Disque en direct, ajout/vérification/suppression de domaine personnalisé avec instructions DNS (`A`/`CNAME`) dynamiques, bouton de sauvegarde manuelle et historique des snapshots.
  4. Automatiser le montage de ces extensions dans `bootstrap/steps/09-fossbilling.sh`.

- **Validation (DoD Phase 7) :**
  - `php -l` sans erreur sur tous les fichiers PHP.
  - Tests de bout en bout (mock HTTP ou live) des 7 méthodes de `Server_Manager_PodmanCms`.

---

### Phase 8 — Outils d'exploitation, Suite de Tests d'Acceptation & Documentation
**Objectif :** Certifier la sécurité, la résilience et l'expérience de déploiement en une commande.

- **Tâches :**
  1. Implémenter `scripts/ops/healthcheck-node.sh` vérifiant : SELinux Enforcing, Cockpit, `dnf-automatic`, montage/quotas Btrfs, `cgroups v2` delegation, règles `nftables`, Caddy (`:2019` + certificats), Control Plane (`/health`), MCP, Backrest/Rclone, FOSSBilling, WireGuard (si activé) — puis affichant le récapitulatif d'URLs exigé en Section 12 de la spécification.
  2. Implémenter `scripts/ops/migrate-tenant.sh` : export cohérent (dump SQL + archives fichiers/secrets/Quadlets) -> transfert SSH vers un second nœud Fedora enregistré -> import + réenregistrement Caddy/DNS Infomaniak + mise à jour `node_id` dans le Control Plane.
  3. Implémenter `scripts/ops/uninstall-node.sh` (inspiré de `iVPS`, sécurisé par confirmation explicite) pour les environnements de test.
  4. Écrire et exécuter l'intégralité de la suite de tests d'intégration (`tests/integration/`) sur Fedora :
     - **T1 (Provisioning E2E) :** WordPress HTTPS `200 OK` en $< 90\text{ s}$ (et smoke tests Ghost, Drupal, PrestaShop).
     - **T2 (Isolation fichiers) :** `tenant_10001` ne peut ni lister ni lire `/srv/tenants/tenant_10002` (`Permission denied`).
     - **T3 (Isolation réseau — CRITICAL) :** depuis le conteneur `app` de `tenant_10001`, échec/timeout obligatoire vers `127.0.0.1:2019`, `127.0.0.1:8000`, `127.0.0.1:8001`, `127.0.0.1:9090`, `127.0.0.1:9898`, `127.0.0.1:20002`, `169.254.169.254` et port `25` externe.
     - **T4 (Scaling à chaud) :** augmentation CPU + RAM via API -> `systemctl show user-10001.slice` mis à jour **sans changement du PID** du processus CMS.
     - **T5 (Quota disque Btrfs) :** saturation volontaire dans `tenant_10001` -> erreur `Disk quota exceeded` isolée, hôte et `tenant_10002` intacts.
     - **T6 (Backup & Restore) :** cycle complet création contenu -> backup -> suppression -> restore -> vérification.
     - **T7 (Suspension & Réactivation) :** `POST /suspend` -> HTTP `503` (page `suspended.html`) + conteneurs arrêtés ; `POST /unsuspend` -> retour HTTP `200`.
     - **T8 (Résilience Caddy) :** redémarrage de `caddy.service` -> routes toujours actives (via `--resume` + `sync_caddy_routes()`).
  5. Finaliser `README.md` (procédure d'import en 4 commandes sur VPS Fedora neuf) et `docs/RUNBOOK.md` (rotation clés API, ajout d'un 2e VPS Fedora, restauration complète après crash serveur).

---

## 5. Checklist finale de validation (Definition of Done globale)

Avant de conclure la livraison, l'agent autonome doit vérifier chaque case :

- [ ] Déploiement complet testé sur un VPS Fedora Server vierge via les 4 commandes de la Section 12 (`git clone`, `.env`, `sudo ./bootstrap/setup-node.sh`, `sudo ./scripts/ops/healthcheck-node.sh`).
- [ ] Idempotence vérifiée (2 exécutions consécutives de `setup-node.sh` sans erreur).
- [ ] SELinux est en mode `Enforcing` sans aucun AVC bloquant pour Podman, Caddy, Control Plane ou FOSSBilling.
- [ ] Aucun conteneur client ne tourne en `root` (`podman ps` en root n'affiche aucun CMS client).
- [ ] Les 8 tests d'intégration (`T1` à `T8`) et tous les tests unitaires (`pytest`) passent à 100 %.
- [ ] L'agent IA via MCP peut provisionner, scaler, auditer et sauvegarder un tenant, mais reçoit un refus strict sur toute suppression définitive ou dépassement de plafond.
- [ ] `shellcheck`, `ruff` et `php -l` retournent `0` erreur sur l'ensemble du dépôt.