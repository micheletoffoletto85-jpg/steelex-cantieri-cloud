"""Il mio profilo: ognuno (anche il cliente) aggiorna telefono, qualifica e foto profilo.
La qualifica e la foto arrivano al cliente nei contatti utili."""
import importlib
import io
import pkgutil

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from PIL import Image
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
from app.routers import auth, cantieri


@pytest.fixture
def ambiente(monkeypatch):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    Sess = sessionmaker(bind=eng)
    db = Sess()
    admin = Utente(nome="Michele", cognome="T", email="m@x.it", password_hash="x", ruolo=RuoloUtente.admin)
    cliente = Utente(nome="C", cognome="L", email="c@x.it", password_hash="x", ruolo=RuoloUtente.cliente)
    db.add_all([admin, cliente]); db.commit()
    c = Cantiere(nome="Casa", cliente="Rossi")
    c.artigiani.extend([admin, cliente])
    db.add(c); db.commit()
    ids = {"admin": admin.id, "cliente": cliente.id, "cantiere": c.id}
    db.close()

    salvati = []

    def finto_salva(contenuto, cartella, est):
        salvati.append((cartella, contenuto[:3]))
        return f"https://r2.test/{cartella}/x{len(salvati)}{est}", "k"
    monkeypatch.setattr("app.storage.salva_file", finto_salva)

    app = FastAPI()
    app.state.limiter = auth.limiter
    app.include_router(auth.router)
    app.include_router(cantieri.router)
    stato = {"utente": ids["cliente"]}

    def gdb():
        s = Sess()
        try:
            yield s
        finally:
            s.close()

    def utente(db=Depends(get_db)):
        # stessa sessione della richiesta, come la dipendenza vera
        return db.get(Utente, stato["utente"])
    app.dependency_overrides[get_db] = gdb
    app.dependency_overrides[get_current_user] = utente
    return TestClient(app), ids, stato, salvati


def _jpg(w=900, h=600):
    b = io.BytesIO()
    Image.new("RGB", (w, h), (200, 100, 0)).save(b, "JPEG")
    return b.getvalue()


def test_cliente_aggiorna_telefono_e_foto(ambiente):
    c, ids, _, salvati = ambiente
    r = c.patch("/auth/me", json={"telefono": " 333 1234567 "})
    assert r.status_code == 200 and r.json()["telefono"] == "333 1234567"
    r = c.post("/auth/me/foto", files={"file": ("io.jpg", _jpg(), "image/jpeg")})
    assert r.status_code == 200, r.text
    assert r.json()["foto_url"].startswith("https://r2.test/profili/")
    assert salvati[-1] == ("profili", b"\xff\xd8\xff")  # salvata come JPEG
    assert c.delete("/auth/me/foto").json()["foto_url"] is None
    assert c.post("/auth/me/foto", files={"file": ("x.txt", b"ciao", "text/plain")}).status_code == 422


def test_qualifica_nei_contatti_del_cliente(ambiente):
    c, ids, stato, _ = ambiente
    cid = ids["cantiere"]
    stato["utente"] = ids["admin"]
    assert c.patch("/auth/me", json={"qualifica": "Titolare"}).json()["qualifica"] == "Titolare"
    c.patch(f"/cantieri/{cid}/artigiani/{ids['admin']}", json={"contatto_cliente": True})
    stato["utente"] = ids["cliente"]
    team = c.get(f"/cantieri/{cid}/team").json()
    assert [(m["nome"], m["qualifica"]) for m in team] == [("Michele", "Titolare")]
    # qualifica svuotata → torna l'etichetta del ruolo (qualifica nulla)
    stato["utente"] = ids["admin"]
    assert c.patch("/auth/me", json={"qualifica": ""}).json()["qualifica"] is None
