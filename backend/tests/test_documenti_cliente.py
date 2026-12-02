"""Archivio: il cliente vede la cartella "Documenti Cliente" + i singoli documenti che
lo staff condivide con lui; gli altri restano nascosti. Solo lo staff interno condivide.
Contatti squadra: il cliente li vede, ma non gli altri clienti."""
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
from app.models.utente import Utente, RuoloUtente
from app.routers import archivio, cantieri


@pytest.fixture
def ambiente():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    Sess = sessionmaker(bind=eng)
    db = Sess()
    admin = Utente(nome="A", cognome="D", email="a@x.it", password_hash="x", ruolo=RuoloUtente.admin)
    cliente = Utente(nome="C", cognome="L", email="c@x.it", password_hash="x", ruolo=RuoloUtente.cliente)
    altro = Utente(nome="O", cognome="C", email="o@x.it", password_hash="x", ruolo=RuoloUtente.cliente)
    art = Utente(nome="R", cognome="T", email="r@x.it", password_hash="x", ruolo=RuoloUtente.artigiano)
    db.add_all([admin, cliente, altro, art]); db.commit()
    c = Cantiere(nome="Casa", cliente="Rossi")
    c.artigiani.extend([cliente, altro, art])
    db.add(c); db.commit()
    db.add_all([
        archivio.ArchivioDocs(cantiere_id=c.id, nome="Relazione", categoria="relazioni_disegni", file_url="https://x/1.pdf"),
        archivio.ArchivioDocs(cantiere_id=c.id, nome="Contratto", categoria="cliente", file_url="https://x/2.pdf"),
        archivio.ArchivioDocs(cantiere_id=c.id, nome="POS", categoria="sicurezza", file_url="https://x/3.pdf"),
    ])
    db.commit()
    ids = {"admin": admin.id, "cliente": cliente.id, "artigiano": art.id, "cantiere": c.id}
    db.close()

    app = FastAPI()
    app.include_router(archivio.router)
    app.include_router(cantieri.router)
    stato = {"utente": ids["cliente"]}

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


def _nomi(c, cid):
    r = c.get(f"/cantieri/{cid}/archivio")
    assert r.status_code == 200, r.text
    return sorted(d["nome"] for d in r.json())


def test_cliente_vede_solo_condivisi(ambiente):
    c, ids, stato = ambiente
    cid = ids["cantiere"]
    assert _nomi(c, cid) == ["Contratto"]
    # il cliente non può condividersi documenti da solo
    assert c.patch(f"/cantieri/{cid}/archivio/1", json={"visibile_cliente": True}).status_code == 403
    stato["utente"] = ids["admin"]
    r = c.patch(f"/cantieri/{cid}/archivio/1", json={"visibile_cliente": True})
    assert r.status_code == 200 and r.json()["visibile_cliente"] is True
    stato["utente"] = ids["cliente"]
    assert _nomi(c, cid) == ["Contratto", "Relazione"]
    stato["utente"] = ids["admin"]
    c.patch(f"/cantieri/{cid}/archivio/1", json={"visibile_cliente": False})
    stato["utente"] = ids["cliente"]
    assert _nomi(c, cid) == ["Contratto"]


def test_team_cliente_solo_contatti_scelti(ambiente):
    """Il cliente vede solo i membri scelti come contatti utili (mai gli altri clienti)."""
    c, ids, stato = ambiente
    cid = ids["cantiere"]
    assert c.get(f"/cantieri/{cid}/team").json() == []
    # il cliente non può scegliersi i contatti
    assert c.patch(f"/cantieri/{cid}/artigiani/{ids['artigiano']}", json={"contatto_cliente": True}).status_code == 403
    stato["utente"] = ids["admin"]
    # l'admin può aggiungere se stesso al team e mostrarsi al cliente
    assert c.post(f"/cantieri/{cid}/artigiani", json={"utente_id": ids["admin"]}).status_code == 201
    assert ids["admin"] in [u["id"] for u in c.get("/cantieri/utenti/artigiani").json()]
    for uid in (ids["artigiano"], ids["admin"]):
        assert c.patch(f"/cantieri/{cid}/artigiani/{uid}", json={"contatto_cliente": True}).status_code == 200
    assert sorted(c.get(f"/cantieri/{cid}/contatti-cliente").json()) == sorted([ids["artigiano"], ids["admin"]])
    stato["utente"] = ids["cliente"]
    team = c.get(f"/cantieri/{cid}/team").json()
    assert sorted(m["ruolo"] for m in team) == ["admin", "artigiano"]
    stato["utente"] = ids["admin"]
    c.patch(f"/cantieri/{cid}/artigiani/{ids['artigiano']}", json={"contatto_cliente": False})
    stato["utente"] = ids["cliente"]
    assert [m["ruolo"] for m in c.get(f"/cantieri/{cid}/team").json()] == ["admin"]
