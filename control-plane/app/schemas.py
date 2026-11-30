"""Schémas Pydantic v2 : validations strictes anti-injection."""

import ipaddress
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,24}$")
HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?))*$"
)
RESERVED_SLUGS = {"api", "billing", "admin", "mail", "www", "mcp", "cockpit", "backrest"}
RESERVED_HOST_PREFIXES = {"api", "billing", "admin", "mail", "www", "mcp", "cockpit", "backrest"}

CMS_TYPES = ("wordpress", "ghost", "drupal", "prestashop")
SCOPES = ("admin", "billing", "ai_agent", "client")


def validate_slug(slug: str) -> str:
    if not SLUG_RE.match(slug):
        raise ValueError("slug invalide : ^[a-z0-9][a-z0-9-]{2,24}$ requis")
    if slug in RESERVED_SLUGS:
        raise ValueError(f"slug réservé : {slug}")
    return slug


def validate_hostname(hostname: str, root_domain: str = "") -> str:
    host = hostname.strip().lower().rstrip(".")
    if not HOSTNAME_RE.match(host):
        raise ValueError("hostname invalide (RFC 1123 requis)")
    try:
        ipaddress.ip_address(host)
        raise ValueError("les IP brutes sont interdites comme hostname")
    except ValueError as exc:
        if "interdites" in str(exc):
            raise
    if "*" in host or "$" in host or ";" in host or "|" in host or "\x00" in host:
        raise ValueError("caractères interdits dans le hostname")
    if (
        root_domain
        and (host == root_domain or host.endswith(f".{root_domain}"))
        and host.split(".", 1)[0] in RESERVED_HOST_PREFIXES
    ):
        raise ValueError("sous-domaine système réservé du domaine racine")
    return host


class ResourceBounds(BaseModel):
    cpu_quota_percent: int = Field(ge=5, le=800)
    memory_max_mb: int = Field(ge=128, le=65536)
    disk_quota_gb: int = Field(ge=1, le=1000)
    io_weight: int = Field(default=100, ge=10, le=1000)
    tasks_max: int = Field(default=512, ge=64, le=4096)


class TenantCreate(ResourceBounds):
    slug: str
    cms_type: Literal["wordpress", "ghost", "drupal", "prestashop"]
    node_id: int | None = None

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str) -> str:
        return validate_slug(v)


class TenantScale(BaseModel):
    cpu_quota_percent: int | None = Field(default=None, ge=5, le=800)
    memory_max_mb: int | None = Field(default=None, ge=128, le=65536)
    disk_quota_gb: int | None = Field(default=None, ge=1, le=1000)
    io_weight: int | None = Field(default=None, ge=10, le=1000)
    tasks_max: int | None = Field(default=None, ge=64, le=4096)

    @model_validator(mode="after")
    def _at_least_one(self) -> "TenantScale":
        fields = ("cpu_quota_percent", "memory_max_mb", "disk_quota_gb", "io_weight", "tasks_max")
        if all(getattr(self, f) is None for f in fields):
            raise ValueError("au moins une ressource doit être fournie")
        return self


class DomainCreate(BaseModel):
    hostname: str
    set_as_primary: bool = False

    @field_validator("hostname")
    @classmethod
    def _host(cls, v: str) -> str:
        from app.config import get_settings

        return validate_hostname(v, get_settings().root_domain)


class PasswordChange(BaseModel):
    new_password: str = Field(min_length=12, max_length=128)

    @field_validator("new_password")
    @classmethod
    def _no_shell_chars(cls, v: str) -> str:
        if re.search(r"[\x00-\x1f;$|`\\]", v):
            raise ValueError("caractères de contrôle ou shell interdits")
        return v


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    scope: Literal["admin", "billing", "ai_agent", "client"]
    allowed_tenant_id: str | None = None


class ApiKeyOut(BaseModel):
    id: int
    name: str
    key_prefix: str
    scope: str
    allowed_tenant_id: str | None
    is_active: bool
    created_at: str
    last_used_at: str | None


class ApiKeyCreated(ApiKeyOut):
    """Retournée une seule fois avec la clé en clair."""

    key: str


class JobOut(BaseModel):
    id: str
    job_type: str
    tenant_id: str | None
    status: str
    progress_step: str
    result_json: str | None
    error_message: str | None
    created_at: str
    finished_at: str | None


class NodeCreate(BaseModel):
    hostname: str = Field(min_length=1, max_length=255)
    public_ip: str
    ssh_user: str = "fedora"
    ssh_port: int = Field(default=22, ge=1, le=65535)

    @field_validator("public_ip")
    @classmethod
    def _ip(cls, v: str) -> str:
        return str(ipaddress.ip_address(v))


class SuspendRequest(BaseModel):
    reason: str = Field(default="suspension administrative", max_length=255)
