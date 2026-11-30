"""Rendu Jinja2 des Quadlets des 4 CMS : syntaxe, labels :Z, ports, secrets."""

import configparser
from pathlib import Path

import pytest

from app.services.cms_templates import load_manifest, render_quadlets, template_names

ROOT = Path(__file__).resolve().parents[2]
TPL = ROOT / "templates" / "cms"

CMS_TYPES = ["wordpress", "ghost", "drupal", "prestashop"]


def _ctx(cms: str) -> dict:
    manifest = load_manifest(cms)
    return {
        "tenant": type("T", (), {"slug": "shop1", "uid": 10001, "published_port": 20001})(),
        "uid": 10001,
        "slug": "shop1",
        "port": 20001,
        "root_domain": "example.com",
        "db_password": "FAKE_PASSWORD_FOR_TEST",
        "admin_password": "FAKE_ADMIN_PASSWORD",
        **manifest,
    }


@pytest.mark.parametrize("cms", CMS_TYPES)
def test_manifest_and_quadlets_render(cms):
    ctx = _ctx(cms)
    manifest = load_manifest(cms)
    rendered = render_quadlets(cms, ctx)
    # Fichiers attendus (spécifiques CMS ou _base via fallback)
    expected_files = ("cms.network", "cms.pod", "cms-db.container", "cms-app.container")
    for name in expected_files:
        assert name in rendered, f"{cms}: {name} manquant"
    # Port interne conforme au manifest (2368 pour Ghost, 80 sinon)
    assert f":{manifest['app_internal_port']}" in rendered["cms.pod"]
    assert "127.0.0.1:20001" in rendered["cms.pod"]
    # Volumes SELinux :Z
    for name, content in rendered.items():
        if name.endswith(".container"):
            assert ":Z" in content, f"{cms}/{name}: label :Z absent"
            assert "NoNewPrivileges=true" in content
            assert "DropCapability=ALL" in content
            assert "AutoUpdate=registry" in content
    # Aucun secret en clair dans les quadlets rendus
    for content in rendered.values():
        assert "FAKE_PASSWORD_FOR_TEST" not in content
        assert "FAKE_ADMIN_PASSWORD" not in content
    # Syntaxe INI-like : sections [Unit]/[Container]/[Pod]/[Network]/[Service]/[Install]
    for name, content in rendered.items():
        parser = configparser.ConfigParser(strict=False, allow_no_value=True)
        parser.read_string(content)
        assert parser.sections(), f"{cms}/{name}: aucune section"


def test_ghost_uses_mysql8_and_2368():
    ctx = _ctx("ghost")
    manifest = load_manifest("ghost")
    assert manifest["db_image"].startswith("mysql:8")
    assert manifest["app_internal_port"] == 2368
    app = render_quadlets("ghost", ctx)["cms-app.container"]
    assert "2368" not in app  # le port interne vit dans le pod


def test_no_duplication_of_common_templates():
    """cms.network.j2 / cms.pod.j2 ne vivent que dans _base/."""
    for cms in CMS_TYPES:
        assert not (TPL / cms / "cms.network.j2").exists()
        assert not (TPL / cms / "cms.pod.j2").exists()
    assert (TPL / "_base" / "cms.network.j2").is_file()
    assert (TPL / "_base" / "cms.pod.j2").is_file()
    for cms in CMS_TYPES:
        names = template_names(cms)
        assert "cms.network.j2" in names and "cms.pod.j2" in names


def test_capabilities_contract():
    from app.services.cms_templates import has_capability

    assert has_capability("wordpress", "change_password")
    assert has_capability("drupal", "change_password")
    assert not has_capability("ghost", "change_password")
    assert not has_capability("prestashop", "change_password")
    # change_password.sh n'existe que là où la capability est déclarée
    for cms in CMS_TYPES:
        script = TPL / cms / "change_password.sh"
        assert script.is_file() == has_capability(cms, "change_password"), cms


def test_wordpress_has_cli_and_change_password():
    wp = TPL / "wordpress"
    assert (wp / "init.sh").is_file()
    assert (wp / "change_password.sh").is_file()
    init = (wp / "init.sh").read_text()
    assert "wordpress:cli" in init
    assert ":Z" in init
