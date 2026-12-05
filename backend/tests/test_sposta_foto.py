# Spostare foto del Tab Foto in un altro cantiere (caricate nel cantiere sbagliato)
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import utente, cantiere, diario, documento, economico, notifica, raccolta_docs, nota_campo, fornitore_rating, artigiano, non_conformita, notifica_inapp, rapportino, programmazione, assegnazione, ore_lavorate  # noqa: F401
from app.database import Base
from app.models.cantiere import Cantiere
from app.models.foto_cantiere import FotoCantiere, FotoCantiereEliminata
from app.routers import diari
from app.routers.diari import _sync_foto_archivio, sposta_foto_cantiere, FotoSpostaBody


def _setup(monkeypatch):
    import app.routers.cantieri as rc
    monkeypatch.setattr(rc, "_check_accesso", lambda c, u: None)
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    a, b = Cantiere(nome="Boeche", cliente="A"), Cantiere(nome="Retecasa", cliente="B")
    db.add_all([a, b]); db.flush()
    return db, a, b


ADMIN = SimpleNamespace(id=1, ruolo=SimpleNamespace(value="admin"))


def test_sposta_foto_e_non_ricompare(monkeypatch):
    db, a, b = _setup(monkeypatch)
    urls = ["u/1.jpg", "u/2.jpg", "u/3.jpg"]
    _sync_foto_archivio(db, a.id, urls, nota="Da diario"); db.commit()
    f1, f2, _ = db.query(FotoCantiere).order_by(FotoCantiere.id).all()
    f1.visibile_cliente = True
    _sync_foto_archivio(db, b.id, ["u/9.jpg"]); db.commit()

    r = sposta_foto_cantiere(a.id, FotoSpostaBody(foto_ids=[f1.id, f2.id], cantiere_id=b.id), db, ADMIN)
    assert r["spostate"] == 2 and r["cantiere"] == "Retecasa"
    in_b = db.query(FotoCantiere).filter(FotoCantiere.cantiere_id == b.id).order_by(FotoCantiere.ordine).all()
    assert [f.url for f in in_b] == ["u/9.jpg", "u/1.jpg", "u/2.jpg"]
    assert not any(f.visibile_cliente for f in in_b)          # altro cliente: nascoste
    assert in_b[1].nota == "Da diario"
    # il riallineamento dal diario del cantiere di partenza non le ricrea
    assert _sync_foto_archivio(db, a.id, urls) == 0
    assert [f.url for f in db.query(FotoCantiere).filter(FotoCantiere.cantiere_id == a.id)] == ["u/3.jpg"]


def test_sposta_controlli(monkeypatch):
    db, a, b = _setup(monkeypatch)
    _sync_foto_archivio(db, a.id, ["u/1.jpg"]); db.commit()
    f = db.query(FotoCantiere).first()
    with pytest.raises(HTTPException):
        sposta_foto_cantiere(a.id, FotoSpostaBody(foto_ids=[f.id], cantiere_id=a.id), db, ADMIN)
    with pytest.raises(HTTPException):
        sposta_foto_cantiere(a.id, FotoSpostaBody(foto_ids=[f.id], cantiere_id=b.id), db,
                             SimpleNamespace(id=2, ruolo=SimpleNamespace(value="artigiano")))
    # già presente (eliminata in passato) nel cantiere giusto: torna lì, senza doppioni
    db.add(FotoCantiereEliminata(cantiere_id=b.id, url="u/1.jpg")); db.commit()
    sposta_foto_cantiere(a.id, FotoSpostaBody(foto_ids=[f.id], cantiere_id=b.id), db, ADMIN)
    assert db.query(FotoCantiere).filter(FotoCantiere.cantiere_id == b.id).count() == 1
    assert not db.query(FotoCantiereEliminata).filter(FotoCantiereEliminata.cantiere_id == b.id).count()


def test_foto_da_rapportino_fuori_cantiere(monkeypatch):
    """Rapportino fuori cantiere: le foto si mandano nel Tab Foto di un cantiere, il rapportino resta com'è."""
    from app.models.rapportino import RapportinoOperativo
    from app.models.utente import Utente
    from app.routers.rapportini import manda_foto_a_cantiere, FotoACantiereBody, _rap_dict
    db, a, b = _setup(monkeypatch)
    op = Utente(nome="Marco", cognome="Milella", email="m@t.it", password_hash="x", ruolo="artigiano")
    db.add(op); db.flush()
    r = RapportinoOperativo(operativo_id=op.id, cantiere_id=None, fuori_cantiere=True, data_lavoro="2026-12-03",
                            stato="validato", foto_avanzamento_urls=["u/a.jpg", "u/b.jpg"], foto_extra_urls=["u/c.jpg"])
    db.add(r); db.commit()
    admin = SimpleNamespace(id=1, ruolo=__import__("app.models.utente", fromlist=["RuoloUtente"]).RuoloUtente.admin)
    out = manda_foto_a_cantiere(r.id, FotoACantiereBody(cantiere_id=a.id, foto_urls=["u/a.jpg", "u/c.jpg", "u/estranea.jpg"]), db, admin)
    assert out["mandate"] == 2 and out["cantiere"] == "Boeche"
    foto = db.query(FotoCantiere).filter(FotoCantiere.cantiere_id == a.id).all()
    assert {f.url for f in foto} == {"u/a.jpg", "u/c.jpg"}
    assert all(not f.visibile_cliente and f.nota == "Da rapportino Marco Milella del 03/12/2026" for f in foto)
    assert r.fuori_cantiere and r.cantiere_id is None           # il rapportino non cambia
    assert _rap_dict(r, db)["foto_mandate"] == {"u/a.jpg": ["Boeche"], "u/c.jpg": ["Boeche"]}
    # rimandarle non crea doppioni
    assert manda_foto_a_cantiere(r.id, FotoACantiereBody(cantiere_id=a.id, foto_urls=["u/a.jpg"]), db, admin)["mandate"] == 0
