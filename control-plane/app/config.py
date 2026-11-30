"""Configuration du Control Plane (Pydantic Settings, préfixe CMS_)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Réglages du Control Plane, surchargeables via variables d'environnement."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    root_domain: str = "example.com"
    database_url: str = "sqlite:////var/lib/cms-platform/control-plane.db"

    caddy_admin_url: str = "http://127.0.0.1:2019"
    suspended_page: str = "/etc/caddy/suspended.html"

    infomaniak_api_token: str = ""
    infomaniak_zone_id: str = ""
    infomaniak_api_base: str = "https://api.infomaniak.com"
    dns_provider: str = "infomaniak"  # infomaniak | noop (manuel) — extensible

    node_public_ip: str = ""
    node_hostname: str = "localhost"

    tenants_root: str = "/srv/tenants"
    tenant_uid_base: int = 10000
    tenant_port_range_start: int = 20000
    tenant_port_range_end: int = 29999

    ai_max_cpu_percent: int = 200
    ai_max_memory_mb: int = 4096
    ai_max_disk_gb: int = 50

    templates_dir: str = "templates/cms"
    privileged_helper: str = "/usr/local/libexec/cms-platform/cms-tenant-admin.sh"

    dns_resolvers: list[str] = ["1.1.1.1", "9.9.9.9"]
    dns_timeout: float = 5.0

    ssh_user: str = "fedora"
    ssh_port: int = 22

    backrest_url: str = "http://127.0.0.1:9898"
    backup_script: str = "scripts/backup/pre-backup-dump.sh"

    # Bornes globales de ressources (hors plafonds IA).
    max_cpu_percent: int = 800
    max_memory_mb: int = 65536
    max_disk_gb: int = 1000
    max_io_weight: int = 1000
    max_tasks: int = 4096


@lru_cache
def get_settings() -> Settings:
    return Settings()
