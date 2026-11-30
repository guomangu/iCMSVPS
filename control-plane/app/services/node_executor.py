"""Exécution sécurisée des opérations nœud : aucun appel shell (toujours des
listes d'arguments explicites), exécution locale (helper sudo) ou distante
(SSH vers un nœud Fedora enregistré) pour la préparation multi-VPS."""

import asyncio
import shlex
from dataclasses import dataclass

from app.config import get_settings
from app.models import Node


@dataclass
class ExecResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def sanitize_arg(value: str) -> str:
    """Rejette tout argument contenant des caractères de contrôle ou null."""
    if any(ord(c) < 32 for c in value):
        raise ValueError(f"argument avec caractère de contrôle refusé: {value!r}")
    return value


class NodeExecutor:
    def __init__(self, helper: str | None = None) -> None:
        self.helper = helper or get_settings().privileged_helper

    async def _run(self, argv: list[str]) -> ExecResult:
        argv = [sanitize_arg(str(a)) for a in argv]
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        return ExecResult(
            proc.returncode or 0,
            stdout.decode("utf-8", "replace"),
            stderr.decode("utf-8", "replace"),
        )

    async def run_local_helper(self, *args: str) -> ExecResult:
        """Exécute le helper privilégié via sudo (cms-cp -> root, sudoers strict)."""
        return await self._run(["sudo", "-n", self.helper, *args])

    async def run_remote(self, node: Node, *args: str) -> ExecResult:
        """Exécute le helper sur un nœud distant via SSH (clé deploy, pas de secret en clair)."""
        s = get_settings()
        remote_cmd = " ".join([self.helper, *(shlex.quote(a) for a in args)])
        ssh_argv = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            "-p",
            str(node.ssh_port or s.ssh_port),
            f"{node.ssh_user or s.ssh_user}@{node.public_ip}",
            "sudo",
            "-n",
            remote_cmd,
        ]
        return await self._run(ssh_argv)

    async def execute(self, node: Node, *args: str) -> ExecResult:
        if node.is_local:
            return await self.run_local_helper(*args)
        return await self.run_remote(node, *args)

    async def run_script(self, node: Node, script_path: str, *args: str) -> ExecResult:
        """Exécute un script ops du dépôt sur le nœud (backup, restore...)."""
        s = get_settings()
        if node.is_local:
            return await self._run(["bash", script_path, *args])
        remote_cmd = " ".join(["bash", "-s", "--", script_path, *(shlex.quote(a) for a in args)])
        ssh_argv = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-p",
            str(node.ssh_port or s.ssh_port),
            f"{node.ssh_user or s.ssh_user}@{node.public_ip}",
            remote_cmd,
        ]
        return await self._run(ssh_argv)
