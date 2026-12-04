"""The worker process must know every table, or writes that reference one fail."""

import json
import subprocess
import sys

from app.all_models import Base

# A fresh interpreter, because this test process already loaded every model via conftest.
_PROBE = """
import json
import app.jobs.worker
from app.core.db import Base
unresolved = []
for table in Base.metadata.tables.values():
    for foreign_key in table.foreign_keys:
        try:
            foreign_key.column
        except Exception as error:
            unresolved.append(f"{foreign_key.parent}: {type(error).__name__}")
print(json.dumps({"tables": sorted(Base.metadata.tables), "unresolved": unresolved}))
"""


def test_the_worker_entry_point_loads_every_table_and_resolves_every_foreign_key() -> None:
    result = subprocess.run(  # noqa: S603 - our own interpreter and a fixed script
        [sys.executable, "-c", _PROBE], capture_output=True, text=True, check=True
    )
    loaded = json.loads(result.stdout.strip().splitlines()[-1])

    assert loaded["unresolved"] == []
    assert loaded["tables"] == sorted(Base.metadata.tables)
