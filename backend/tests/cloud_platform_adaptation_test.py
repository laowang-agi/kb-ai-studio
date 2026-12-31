from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_PATHS_SH = REPO_ROOT / "deploy" / "allinone" / "runtime_paths.sh"


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "Requires POSIX bash")
class CloudPlatformAdaptationTests(unittest.TestCase):
    def _eval_platform(self, extra_env: dict[str, str], setup_bash: str = "") -> tuple[str, str]:
        script = f"""
set -euo pipefail
{setup_bash}
source {str(RUNTIME_PATHS_SH)!r}
set_kb_platform_defaults
printf '%s|%s\\n' "${{KB_PLATFORM}}" "${{KB_PORT}}"
"""
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
        }
        env.update(extra_env)
        out = subprocess.check_output(["bash", "-c", script], env=env, text=True).strip()
        platform_name, port = out.split("|", 1)
        return platform_name, port

    def test_detects_xiangongyun_via_env_and_defaults_to_8777(self) -> None:
        platform_name, port = self._eval_platform({"XGC_INSTANCE_ID": "xgcdemo123456789"})
        self.assertEqual(platform_name, "xiangongyun")
        self.assertEqual(port, "8777")

    def test_detects_onethingai_via_env_and_defaults_to_8777(self) -> None:
        platform_name, port = self._eval_platform({"ONETHINGAI_INSTANCE_ID": "oai-test-01"})
        self.assertEqual(platform_name, "onethingai")
        self.assertEqual(port, "8777")

    def test_detects_autodl_via_env_and_defaults_to_6006(self) -> None:
        platform_name, port = self._eval_platform({"AUTODL_INSTANCE_ID": "autodl-container-01"})
        self.assertEqual(platform_name, "autodl")
        self.assertEqual(port, "6006")

    def test_shell_scripts_pass_bash_syntax_check(self) -> None:
        scripts = [
            REPO_ROOT / "deploy" / "allinone" / "runtime_paths.sh",
            REPO_ROOT / "start_server.sh",
            REPO_ROOT / "scripts" / "bootstrap_inplace_linux.sh",
            REPO_ROOT / "scripts" / "install_docker_nvidia_linux.sh",
            REPO_ROOT / "scripts" / "package_cloud_platform_image.sh",
        ]
        for path in scripts:
            subprocess.check_call(["bash", "-n", str(path)])


if __name__ == "__main__":
    unittest.main()
