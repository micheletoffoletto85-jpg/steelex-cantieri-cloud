"""Rapportini: ore divise per lavorazione del computo, proposte dall'IA e confermate dall'operatore."""
import os

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:1/test")
os.environ.setdefault("SECRET_KEY", "x" * 40)

import importlib  # noqa: E402
import pkgutil  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app import ore_lavorazioni as OL  # noqa: E402


@pytest.fixture()
def db():
    import app.models
    from app.database import Base
    for m in pkgutil.iter_modules(app.models.__path__):
        importlib.import_module(f"app.models.{m.name}")
    eng = create_engine("sqlite://")
    try:
        Base.metadata.create_all(eng)
    except Exception as e:  # schema con tipi solo-Postgres
        pytest.skip(f"schema non creabile su sqlite: {e}")
    s = sessionmaker(bind=eng)()
    yield s
    s.close()


def _scenario(db):
    from app.models.utente import Utente
    from app.models.cantiere import Cantiere
    from app.models.economico import PreventivoCantiere
    from app.models.rapportino import RapportinoOperativo
    op = Utente(id=5, nome="Marco", cognome="M", email="m@x.it", ruolo="artigiano", password_hash="x")
    altro = Utente(id=6, nome="Altro", cognome="O", email="o@x.it", ruolo="artigiano", password_hash="x")
    c = Cantiere(id=2, nome="Studio cartongessi", cliente="Cliente", stato="in_corso")
    db.add_all([op, altro, c]); db.flush()
    db.add(PreventivoCantiere(cantiere_id=2, numero="001", tipo="base", stato="accettato", voci=[
        {"descrizione": "Parete in cartongesso, doppia lastra, lana di roccia", "qt": 120, "um": "mq"},
        {"descrizione": "⚠ EXTRA", "qt": 0},
        {"descrizione": "Controsoffitto in cartongesso, lastra singola", "qt": 80, "um": "mq"},
    ]))
    r = RapportinoOperativo(operativo_id=5, cantiere_id=2, data_lavoro="2026-12-09", ore_lavorate=8,
                            stato="inviato", lavorazioni=["orditura parete", "lastre controsoffitto"])
    db.add(r); db.commit()
    return r, op, altro


def test_arrotonda_a_mezzore_somma_giusta():
    assert OL.arrotonda_a_mezzore({"a": 0.7, "b": 0.3}, 8) == {"a": 5.5, "b": 2.5}
    assert sum(OL.arrotonda_a_mezzore({"a": 1 / 3, "b": 1 / 3, "c": 1 / 3}, 7.75).values()) == pytest.approx(7.75)


def test_proposta_ia_poi_conferma(db):
    r, *_ = _scenario(db)
    voci = OL.voci_cantiere(db, 2)
    assert [v["chiave"] for v in voci] == ["c0", "c2"]          # niente marker EXTRA
    assert voci[0]["titolo"].startswith("Parete in cartongesso")
    chiamate = []

    def ia(voci_ia, rap):
        chiamate.append(rap["ore"])
        return {"c0": 0.75, "c2": 0.25}

    st = OL.stato(db, r, ia=ia)
    assert not st["confermate"] and {x["chiave"]: x["ore"] for x in st["righe"]} == {"c0": 6, "c2": 2}
    assert st["voci"][-1]["chiave"] == "altro"
    OL.stato(db, r, ia=ia)                                     # proposta salvata: niente seconda chiamata
    assert len(chiamate) == 1
    with pytest.raises(ValueError, match="uguali alle ore lavorate"):
        OL.salva(db, r, [{"chiave": "c0", "ore": 5}], "Marco M")
    with pytest.raises(ValueError, match="Voce non trovata"):
        OL.salva(db, r, [{"chiave": "c9", "ore": 8}], "Marco M")
    st = OL.salva(db, r, [{"chiave": "c0", "ore": 5}, {"chiave": "altro", "ore": 3}], "Marco M")
    assert st["confermate"] and st["da"] == "Marco M"
    assert OL.valide(r)
    r.cantiere_id = 999                                        # spostato su altro cantiere: non vale più
    assert OL.valide(r) == []


def test_permessi(db):
    from fastapi import HTTPException
    from app.routers import rapportini as R
    r, op, altro = _scenario(db)
    with pytest.raises(HTTPException) as e:
        R._rapportino_mio_o_admin(db, r.id, altro)
    assert e.value.status_code == 403
    assert R._rapportino_mio_o_admin(db, r.id, op).id == r.id
