from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "dart"


def load_items(fs_div: str = "CFS") -> list[dict]:
    """tests/fixtures/dart의 삼성전자 2025 사업보고서 원본 응답에서 항목 목록을 읽는다."""
    path = FIXTURES / f"fnlttSinglAcntAll_00126380_2025_11011_{fs_div}.json"
    return json.loads(path.read_text(encoding="utf-8"))["list"]


@pytest.fixture(scope="session")
def samsung_cfs_items() -> list[dict]:
    return load_items("CFS")


@pytest.fixture(scope="session")
def samsung_ofs_items() -> list[dict]:
    return load_items("OFS")
