"""
tests/fixtures/messages/*.txt  <->  tests/fixtures/expected/*.json
dosyalarini ayni dosya adina gore eslestirip pytest fixture'i olarak sunar.

Yeni bir test mesaji eklemek icin:
  1) tests/fixtures/messages/msg_00X_aciklama.txt  -> ham mesaj metni
  2) tests/fixtures/expected/msg_00X_aciklama.json -> beklenen extraction ciktisi
Ikisinin dosya adi (uzanti haric) birebir ayni olmali.
"""
import json
from dataclasses import dataclass
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"
MESSAGES_DIR = FIXTURES_DIR / "messages"
EXPECTED_DIR = FIXTURES_DIR / "expected"


@dataclass
class ExtractionCase:
    name: str
    raw_text: str
    expected: dict


def _load_cases() -> list[ExtractionCase]:
    cases = []
    for msg_path in sorted(MESSAGES_DIR.glob("*.txt")):
        expected_path = EXPECTED_DIR / f"{msg_path.stem}.json"
        if not expected_path.exists():
            raise FileNotFoundError(
                f"{msg_path.name} icin karsilik gelen beklenen JSON bulunamadi: "
                f"{expected_path} olmali."
            )
        cases.append(
            ExtractionCase(
                name=msg_path.stem,
                raw_text=msg_path.read_text(encoding="utf-8"),
                expected=json.loads(expected_path.read_text(encoding="utf-8")),
            )
        )
    return cases


@pytest.fixture(scope="session")
def extraction_cases() -> list[ExtractionCase]:
    return _load_cases()


def pytest_generate_tests(metafunc):
    """extraction_case parametresini isteyen her teste otomatik fixture'lari parametrize eder."""
    if "extraction_case" in metafunc.fixturenames:
        cases = _load_cases()
        metafunc.parametrize(
            "extraction_case", cases, ids=[c.name for c in cases]
        )
