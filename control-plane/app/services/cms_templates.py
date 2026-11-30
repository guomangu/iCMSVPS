"""Catalogue et rendu des templates CMS (manifest.json + Quadlets Jinja2).

Le chargeur résout un template dans `templates/cms/<cms>/` avec repli
automatique (*fallback*) sur `templates/cms/_base/` (templates communs)."""

import json
from pathlib import Path

import jinja2

from app.config import get_settings


def templates_dir() -> Path:
    return Path(get_settings().templates_dir)


def load_manifest(cms_type: str) -> dict:
    path = templates_dir() / cms_type / "manifest.json"
    if not path.is_file():
        raise FileNotFoundError(f"manifest inconnu pour {cms_type!r}: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def has_capability(cms_type: str, capability: str) -> bool:
    try:
        return capability in load_manifest(cms_type).get("capabilities", [])
    except FileNotFoundError:
        return False


def make_jinja() -> jinja2.Environment:
    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(templates_dir())),
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def template_names(cms_type: str) -> list[str]:
    """Union des templates du CMS et de _base (noms de fichiers .j2)."""
    cms_dir = templates_dir() / cms_type
    base_dir = templates_dir() / "_base"
    names = {p.name for p in cms_dir.glob("*.j2")}
    names |= {p.name for p in base_dir.glob("*.j2")}
    return sorted(names)


def render_quadlets(cms_type: str, context: dict) -> dict[str, str]:
    """Rend tous les Quadlets d'un CMS (spécifique d'abord, puis _base)."""
    jinja = make_jinja()
    cms_dir = templates_dir() / cms_type
    rendered: dict[str, str] = {}
    for name in template_names(cms_type):
        specific = cms_dir / name
        tpl_name = f"{cms_type}/{name}" if specific.is_file() else f"_base/{name}"
        rendered[name.removesuffix(".j2")] = jinja.get_template(tpl_name).render(**context)
    return rendered
