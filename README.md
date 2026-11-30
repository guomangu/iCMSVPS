# iCMSVPS — Plateforme d'hébergement CMS multi-tenant

[![Podman](https://img.shields.io/badge/Podman-Rootless-892CA0?logo=podman&logoColor=white)](https://podman.io/)
[![Caddy](https://img.shields.io/badge/Caddy-Reverse--Proxy%20JSON-005A9C?logo=caddy&logoColor=white)](https://caddyserver.com/)
[![Fedora](https://img.shields.io/badge/Fedora-41%2B-51A2DA?logo=fedora&logoColor=white)](https://fedoraproject.org/)
[![WireGuard](https://img.shields.io/badge/WireGuard-VPN%20admin-88171A?logo=wireguard&logoColor=white)](https://www.wireguard.com/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Control--Plane-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Plateforme d'hébergement **CMS multi-tenant** pour **VPS Fedora Server 41+**
(Infomaniak) : **Podman rootless** piloté par Quadlets systemd, **Btrfs + quotas
+ SELinux Enforcing**, **Caddy** piloté en JSON via son Admin API, **FOSSBilling**
pour la facturation, sauvegardes **Backrest/Restic/Rclone**, pilotage IA via
**MCP**, et administration cloisonnée via **WireGuard**.

> Ancienne stack iVPS (Zoraxy/pgAdmin) archivée dans le tag Git `v1-legacy-zoraxy`
> et les documents historiques dans [`docs/archive/`](docs/archive/).

## Schéma d'architecture

```text
                 INTERNET
                    │ 80/443 (Caddy, TLS wildcard *.ROOT_DOMAIN en DNS-01 Infomaniak)
                    ▼
         ┌──────────────────┐  Admin API 127.0.0.1:2019  ┌───────────────────────┐
         │  Caddy (JSON)    │◄───────────────────────────│ Control Plane FastAPI │
         │  @id cms_tenants │                            │ (user cms-cp,        │
         │   _routes        │───────────────────────────►│  127.0.0.1:8000)      │
         └────────┬─────────┘                            └───────────┬───────────┘
                  │ routes tenants                                      │ sudoers strict
                  ▼                                                   ▼
   ┌─────────────────────────┐                    /usr/local/libexec/cms-platform/cms-tenant-admin.sh
   │ Pod tenant_<uid>        │  /srv/tenants/tenant_<uid> (subvolume Btrfs + quota)
   │  cms-pod.service        │
   │  app + db sur 127.0.0.1 │
   └─────────────────────────┘

  Admin (jamais exposés sur Internet) : Cockpit :9090, Backrest :9898, MCP :8001
  → accessibles uniquement via VPN WireGuard ou SSH.
  Billing : https://billing.<ROOT_DOMAIN> (FOSSBilling, quadlets rootless dédiés).
```

## Prérequis VPS

- VPS **Fedora Server 41+** (ex. Infomaniak), accès root, ~2 Go RAM libres minimum.
- Un **nom de domaine** avec zone DNS chez **Infomaniak** (API DNS activée).
- Un remote **Rclone** configuré pour les sauvegardes (kDrive/S3/Drive).

## Installation rapide (4 commandes)

```bash
git clone https://github.com/guomangu/iCMSVPS.git && cd iCMSVPS
cp .env.example .env && chmod 600 .env && vim .env   # ROOT_DOMAIN, INFOMANIAK_API_TOKEN, INFOMANIAK_ZONE_ID, RCLONE_REMOTE
sudo ./bootstrap/setup-node.sh                       # idempotent
sudo ./scripts/ops/healthcheck-node.sh               # vérifie tous les invariants
```

## Commandes de développement / test

```bash
make check        # ruff + ruff format + pytest + shellcheck + php -l + tests shell
make test         # pytest tests/unit uniquement
make lint         # ruff check
make shellcheck   # shellcheck -x sur tous les scripts .sh
make php-lint     # php -l sur les extensions FOSSBilling
```

Tests d'intégration end-to-end (T1–T8) sur un VPS Fedora de staging :
`sudo bash tests/integration/run-all.sh` (voir `docs/RUNBOOK.md`).

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — architecture finale, sécurité, modèle de données, matrice de scopes.
- [`docs/RUNBOOK.md`](docs/RUNBOOK.md) — exploitation, rotation des clés, multi-nœuds, reprise après sinistre.
- [`docs/archive/`](docs/archive/) — documents historiques de conception (v1 iVPS, plan d'action initial).
- [`SECURITY.md`](SECURITY.md) — procédure de signalement de vulnérabilités.

## Arborescence

```text
├── bootstrap/            # déploiement idempotent du nœud Fedora (setup-node.sh + steps 01-09)
├── control-plane/        # API FastAPI (app/, routers/, services/, alembic/, privileged-helpers/)
├── templates/cms/        # wordpress, ghost, drupal, prestashop (+ _base/ commun)
├── scripts/              # backup/ (restic) et ops/ (healthcheck, migrate, uninstall)
├── mcp-server/           # pilotage IA (fastmcp, scope ai_agent, aucun delete)
├── fossbilling/          # quadlets + extensions (Server_Manager + espace client)
├── tests/                # unit/ (pytest), shell/ (helper), integration/ (T1-T8)
├── docs/                 # ARCHITECTURE.md, RUNBOOK.md, archive/
└── Makefile              # make check
```
