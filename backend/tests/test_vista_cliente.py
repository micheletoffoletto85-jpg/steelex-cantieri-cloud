"""Vista cliente: il cliente assegnato vede i preventivi ACCETTATI del suo cantiere
(con PDF scaricabile) e le foto delle note condivise; un cliente estraneo no."""
import datetime
import importlib
import pkgutil

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models as _modelli
for _m in pkgutil.iter_modules(_modelli.__path__):
    importlib.import_module("app.models." + _m.name)

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.cantiere import Cantiere
from app.models.diario import DiarioGiornaliero
from app.models.economico import PreventivoCantiere, StatoPreventivo
from app.models.utente import Utente, RuoloUtente
from app.routers import economico


@pytest.fixture
def ambiente():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    Sess = sessionmaker(bind=eng)
    db = Sess()
    cliente = Utente(nome="C", cognome="L", email="c@x.it", password_hash="x", ruolo=RuoloUtente.cliente)
    estraneo = Utente(nome="E", cognome="S", email="e@x.it", password_hash="x", ruolo=RuoloUtente.cliente)
    db.add_all([cliente, estraneo]); db.commit()
    c = Cantiere(nome="Casa Rossi", cliente="Rossi")
    c.artigiani.append(cliente)  # cliente assegnato al cantiere (regola di _check)
    db.add(c); db.commit()
    voci = [{"descrizione": "Parete", "qt": 2, "um": "mq", "costo_unitario": 10, "prezzo_unitario": 20, "totale": 40}]
    db.add_all([
        PreventivoCantiere(cantiere_id=c.id, numero="1/2026", voci=voci, subtotale=40, totale=48.8,
                           stato=StatoPreventivo.accettato, data=datetime.date(2026, 1, 1)),
        PreventivoCantiere(cantiere_id=c.id, numero="2/2026", voci=voci, subtotale=40, totale=48.8,
                           stato=StatoPreventivo.bozza),
        DiarioGiornaliero(cantiere_id=c.id, autore_id=cliente.id, data=datetime.date(2026, 1, 2),
                          attivita="Posa", condividi_cliente=True, foto_urls=["https://x/f1.jpg"]),
    ])
    db.commit()
    ids = (c.id, cliente.id, estraneo.id)
    db.close()

    app = FastAPI()
    app.include_router(economico.router)
    stato = {"utente": ids[1]}

    def gdb():
        s = Sess()
        try:
            yield s
        finally:
            s.close()

    def utente():
        s = Sess()
        u = s.get(Utente, stato["utente"])
        s.expunge(u); s.close()
        return u
    app.dependency_overrides[get_db] = gdb
    app.dependency_overrides[get_current_user] = utente
    return TestClient(app), ids, stato


def test_cliente_vede_solo_preventivo_accettato_e_pdf(ambiente):
    c, (cid, _, _), _ = ambiente
    r = c.get(f"/cantieri/{cid}/preventivi-cliente")
    assert r.status_code == 200, r.text
    lista = r.json()
    assert [p["numero"] for p in lista] == ["1/2026"]
    assert "costo" not in str(lista)
    pdf = c.get(f"/cantieri/{cid}/preventivi-cliente/{lista[0]['id']}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert c.get(f"/cantieri/{cid}/preventivi-cliente/e999/pdf").status_code == 404


def test_foto_note_condivise(ambiente):
    c, (cid, _, _), _ = ambiente
    r = c.get(f"/cantieri/{cid}/aggiornamenti-cliente")
    assert r.status_code == 200, r.text
    assert r.json()["note_condivise"][0]["foto_urls"] == ["https://x/f1.jpg"]


def test_cliente_estraneo_bloccato(ambiente):
    c, (cid, _, estraneo), stato = ambiente
    stato["utente"] = estraneo
    assert c.get(f"/cantieri/{cid}/preventivi-cliente").status_code == 403

