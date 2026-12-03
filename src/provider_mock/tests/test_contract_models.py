import subprocess
import sys
from pathlib import Path

import pytest

MOCK_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = MOCK_DIR.parents[1]
CONTRACT = REPO_ROOT / "openAPI.json"
GENERATED = MOCK_DIR / "provider_mock" / "contract.py"

# Keep in sync with the generation command documented in the provider mock README section.
CODEGEN_ARGS = [
    "--input-file-type", "openapi",
    "--output-model-type", "pydantic_v2.BaseModel",
    "--target-python-version", "3.12",
    "--use-standard-collections",
    "--use-union-operator",
    "--field-constraints",
    "--use-schema-description",
    "--disable-timestamp",
]  # fmt: skip


@pytest.mark.skipif(not CONTRACT.exists(), reason="needs the repository's openAPI.json")
def test_contract_models_match_a_fresh_generation(tmp_path: Path) -> None:
    output = tmp_path / "contract.py"
    subprocess.run(  # noqa: S603
        [
            sys.executable, "-m", "datamodel_code_generator",
            "--input", "openAPI.json",
            "--output", str(output),
            *CODEGEN_ARGS,
        ],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    )  # fmt: skip
    assert output.read_text() == GENERATED.read_text(), (
        "provider_mock/contract.py is out of date; regenerate it from openAPI.json"
    )
