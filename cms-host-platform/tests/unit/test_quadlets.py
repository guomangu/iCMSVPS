"""Rendu Jinja2 des Quadlets des 4 CMS : syntaxe, labels :Z, ports, secrets."""

import configparser
import json
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parents[2]
TPL = ROOT / "templates" / "cms"

CMS_TYPES = ["wordpress", "ghost", "drupal", "prestashop"]


@pytest.fixture()
def jinja():
    return Environment(
        loader=FileSystemLoader(str(TPL)),
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def _ctx(cms: str) -> dict:
    manifest = json.loads((TPL / cms / "manifest.json").read_text())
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
def test_manifest_and_quadlets_render(jinja, cms):
    ctx = _ctx(cms)
    manifest = json.loads((TPL / cms / "manifest.json").read_text())
    rendered = {}
    for tpl in sorted((TPL / cms).glob("*.j2")):
        name = tpl.name.removesuffix(".j2")
        rendered[name] = jinja.get_template(f"{cms}/{tpl.name}").render(**ctx)
    # Fichiers attendus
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


def test_ghost_uses_mysql8_and_2368(jinja):
    ctx = _ctx("ghost")
    manifest = json.loads((TPL / "ghost" / "manifest.json").read_text())
    assert manifest["db_image"].startswith("mysql:8")
    assert manifest["app_internal_port"] == 2368
    app = jinja.get_template("ghost/cms-app.container.j2").render(**ctx)
    assert "2368" not in app  # le port interne vit dans le pod


def test_wordpress_has_cli_and_change_password():
    wp = TPL / "wordpress"
    assert (wp / "init.sh").is_file()
    assert (wp / "change_password.sh").is_file()
    init = (wp / "init.sh").read_text()
    assert "wordpress:cli" in init
    assert ":Z" in init
