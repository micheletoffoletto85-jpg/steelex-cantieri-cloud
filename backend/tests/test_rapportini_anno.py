"""Anno della data detta nel rapportino: l'IA mette un anno a caso ("28 novembre" → 2024).
Caso reale: rapportino del 28/11/2026 salvato come 28/11/2024."""
import os
from datetime import date

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:1/test")
os.environ.setdefault("SECRET_KEY", "x" * 40)

from app.routers.rapportini import _anno_giusto  # noqa: E402

OGGI = date(2026, 11, 30)


@pytest.mark.parametrize("data,attesa", [
    ("2024-11-28", "2026-11-28"),   # anno sbagliato dall'IA
    ("2026-11-28", "2026-11-28"),   # già giusta
    ("2026-12-01", "2026-12-01"),   # domani: tolleranza di un giorno
    ("2024-12-30", "2025-12-30"),   # nel futuro quest'anno → anno scorso
    (None, None),
    ("non è una data", None),
])
def test_anno_giusto(data, attesa):
    assert _anno_giusto(data, OGGI) == attesa


def test_a_gennaio_dicembre_resta_anno_prima():
    assert _anno_giusto("2024-12-30", date(2027, 1, 3)) == "2026-12-30"
