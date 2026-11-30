"""Serveur MCP : schéma des outils, plafonds IA, ABSENCE d'outil de suppression."""

import asyncio

import pytest
import server as mcp_server


class TestToolSurface:
    def test_no_delete_tool_exposed(self):
        tools = asyncio.run(mcp_server.mcp.list_tools())
        names = {t.name for t in tools}
        assert "delete_tenant" not in names
        assert not any("delete" in n for n in names)

    def test_expected_tools_present(self):
        tools = asyncio.run(mcp_server.mcp.list_tools())
        names = {t.name for t in tools}
        expected = {
            "list_tenants",
            "get_tenant_metrics",
            "provision_cms_tenant",
            "scale_tenant_resources",
            "attach_custom_domain",
            "trigger_tenant_backup",
            "list_tenant_backups",
            "suspend_tenant",
            "unsuspend_tenant",
            "get_job_status",
        }
        assert expected <= names


class TestCeilings:
    def test_provision_over_ceiling_rejected(self, monkeypatch):
        monkeypatch.setenv("AI_MAX_CPU_PERCENT", "200")
        with pytest.raises(ValueError, match="AI_MAX_CPU_PERCENT"):
            mcp_server._check_ceilings(400, 1024, 10)

    def test_within_ceiling_ok(self):
        mcp_server._check_ceilings(200, 4096, 50)

    def test_disk_ceiling(self):
        with pytest.raises(ValueError, match="AI_MAX_DISK_GB"):
            mcp_server._check_ceilings(100, 1024, 999)
