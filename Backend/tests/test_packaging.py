from __future__ import annotations

import tomllib
import subprocess
import sys
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_qwen_extra_includes_hugging_face_xet_transport() -> None:
    package = tomllib.loads((BACKEND_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    qwen_dependencies = package["project"]["optional-dependencies"]["qwen"]

    assert any(dependency.startswith("hf-xet") for dependency in qwen_dependencies)
    assert any(
        dependency.startswith("huggingface-hub") for dependency in qwen_dependencies
    )
    assert any(dependency.startswith("modelscope") for dependency in qwen_dependencies)


def test_model_store_module_entrypoint_has_no_eager_import_warning() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-W",
            "error::RuntimeWarning",
            "-m",
            "qwen_tts_backend.model_store",
            "--help",
        ],
        cwd=BACKEND_ROOT,
        capture_output=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert b"RuntimeWarning" not in result.stderr
