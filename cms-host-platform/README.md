# cms-host-platform

Plateforme d'hébergement **CMS multi-tenant** pour VPS **Fedora Server (41+)**,
conçue pour Infomaniak : **Rootless Podman**, **Btrfs + quotas**, **SELinux
Enforcing**, **Caddy piloté en JSON via son Admin API**, **FOSSBilling** pour la
facturation et un **serveur MCP** pour le pilotage par agents IA.

Migration de `iVPS` (Zoraxy/pgAdmin) vers une plateforme multi-tenant complète.

## Déploiement en 4 commandes (VPS Fedora neuf)

```bash
git clone <url-du-depot> cms-host-platform && cd cms-host-platform
cp .env.example .env && vim .env        # renseigner ROOT_DOMAIN, INFOMANIAK_API_TOKEN, INFOMANIAK_ZONE_ID
sudo ./bootstrap/setup-node.sh          # idempotent : rejouable sans erreur
sudo ./scripts/ops/healthcheck-node.sh  # vérifie tous les invariants
```

## Architecture en un coup d'œil

```text
                    INTERNET
                        │ 80/443 (Caddy, TLS wildcard *.ROOT_DOMAIN en DNS-01 Infomaniak)
                        ▼
              ┌─────────────────┐   Admin API 127.0.0.1:2019   ┌──────────────────────┐
              │  Caddy (JSON)   │◄──────────────────────────────│  Control Plane       │
              │  @id cms_tenants│                               │  FastAPI (user cms-cp│
              │   _routes       │──────────────────────────────►│  127.0.0.1:8000)     │
              └────────┬────────┘                               └──────────┬───────────┘
                       │ routes dynamiques tenants                               │ sudoers strict
                       ▼                                                   ▼
        ┌──────────────────────────┐                          /usr/local/libexec/cms-platform/
        │ Pod tenant_<uid> (rootless)│  /srv/tenants/tenant_<uid>   cms-tenant-admin.sh (users, Btrfs,
        │  pod cms-pod.service      │  (subvolume Btrfs + quota)   cgroups, systemd --user)
        │  app + db sur 127.0.0.1   │
        └──────────────────────────┘

  Admin (jamais exposés sur Internet) : Cockpit :9090, Backrest :9898, MCP :8001
  → accessibles uniquement via VPN WireGuard (wg-easy, activé par défaut) ou SSH.
  Billing : https://billing.<ROOT_DOMAIN> (FOSSBilling, quadlets rootless dédiés).
```

## Arborescence

```text
cms-host-platform/
├── README.md                  # ce fichier
├── .env.example               # configuration documentée (aucun secret)
├── docs/
│   ├── ARCHITECTURE.md        # architecture finale + schémas sécurité
│   └── RUNBOOK.md             # procédures d'exploitation & reprise après sinistre
├── bootstrap/                 # déploiement idempotent du nœud Fedora
│   ├── setup-node.sh          # orchestrateur principal
│   ├── lib/common.sh          # repris et enrichi d'iVPS
│   ├── steps/                 # 01-os-packages … 09-fossbilling
│   ├── caddy/  cockpit/  wireguard/  podman/  systemd/  firewall/
├── control-plane/             # API FastAPI d'orchestration (SQLite WAL / PostgreSQL)
│   ├── app/                   # main, config, database, models, schemas, auth, locking,
│   │                          # routers/, services/
│   ├── alembic/               # migrations
│   └── privileged-helpers/    # scripts audités appelés via sudoers par cms-cp
├── templates/cms/             # wordpress, ghost, drupal, prestashop (Quadlets + init)
├── scripts/
│   ├── backup/                # pre-backup-dump.sh, restore-tenant.sh, setup-backrest.sh
│   └── ops/                   # healthcheck-node.sh, migrate-tenant.sh,
│                              # refresh-shared-images.sh, uninstall-node.sh
├── mcp-server/                # pilotage IA sécurisé (scope ai_agent, jamais de shell)
├── fossbilling/               # quadlets + extensions (Server_Manager + espace client)
└── tests/                     # unit/ (pytest) + integration/ (T1-T8 sur Fedora)
```

## Principes de sécurité appliqués

- **Aucun secret en dur** : génération via `openssl rand`, fichiers `chmod 600`.
- **Exécution stricte** : jamais de `shell=True` en Python, listes d'arguments
  explicites, validation Pydantic/regex avant toute commande système.
- **Isolation réseau** : table nftables dédiée `inet cms_tenant_isolation`
  (sans `flush ruleset`) bloquant pour `skuid >= 10000` : port 25 (et 465/587
  optionnel), `169.254.169.254`, et sur loopback/IP publique les ports
  d'admin `2019, 8000, 8001, 9090, 9898, 20000-29999`.
- **Moindre privilège** : Control Plane sous l'utilisateur `cms-cp`, opérations
  privilégiées déléguées à un helper audité via `/etc/sudoers.d/cms-cp`.
- **SELinux** : équivalence `semanage fcontext -a -e /home /srv/tenants`.
- **Concurrence** : verrous par tenant (`asyncio.Lock` + statut transactionnel)
  et table `jobs` pour les opérations longues.

## Qualité & tests

```bash
# Lint Python
ruff check control-plane mcp-server tests
# Tests unitaires
python -m pytest tests/unit -q
# Lint shell
shellcheck bootstrap/**/*.sh scripts/**/*.sh
# Lint PHP
find fossbilling -name '*.php' -exec php -l {} \;
# Tests d'intégration T1-T8 (nécessite un VPS Fedora 41+ dédié / staging)
sudo bash tests/integration/run-all.sh
```

Voir [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) pour le détail et
[docs/RUNBOOK.md](docs/RUNBOOK.md) pour l'exploitation.
