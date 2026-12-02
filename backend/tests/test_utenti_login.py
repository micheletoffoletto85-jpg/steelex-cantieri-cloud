"""Scheda Utenti + login: un cliente creato dall'admin deve poter entrare
anche se l'email è stata scritta con maiuscole/spazi (tastiera del telefono),
l'admin deve poter correggere l'email e leggere la password impostata."""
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

from app.auth import require_admin
from app.database import get_db
from app.models.utente import Utente
from app.routers import auth, utenti


@pytest.fixture
def client():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Utente.__table__.create(eng)
    Sess = sessionmaker(bind=eng)
    app = FastAPI()
    app.state.limiter = auth.limiter
    auth.limiter.enabled = False
    app.include_router(auth.router)
    app.include_router(utenti.router)

    def db():
        s = Sess()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[get_db] = db
    app.dependency_overrides[require_admin] = lambda: type("Admin", (), {"id": 999})()
    return TestClient(app)


def _crea(c, email, password="Cliente2026"):
    return c.post("/utenti", json={"nome": "Mario", "cognome": "Rossi", "email": email,
                                   "password": password, "ruolo": "cliente"})


def test_email_normalizzata_e_login_senza_maiuscole(client):
    r = _crea(client, " Mario.Rossi@Gmail.com ")
    assert r.status_code == 201
    assert r.json()["email"] == "mario.rossi@gmail.com"
    for em in ("mario.rossi@gmail.com", "Mario.Rossi@Gmail.com", " mario.rossi@gmail.com "):
        assert client.post("/auth/login", json={"email": em, "password": "Cliente2026"}).status_code == 200
    assert client.post("/auth/login", json={"email": "mario.rossi@gmail.com", "password": "cliente2026"}).status_code == 401


def test_email_doppia_anche_con_maiuscole(client):
    assert _crea(client, "a@b.it").status_code == 201
    assert _crea(client, "A@B.it ").status_code == 400


def test_password_con_spazi_e_vedi_password(client):
    uid = _crea(client, "c@d.it", " Cliente2026 ").json()["id"]
    assert client.post("/auth/login", json={"email": "c@d.it", "password": "Cliente2026"}).status_code == 200
    assert client.post("/auth/login", json={"email": "c@d.it", "password": "Cliente2026 "}).status_code == 200
    r = client.post(f"/utenti/{uid}/mostra-password")
    assert r.status_code == 200 and r.json()["password"] == "Cliente2026"


def test_admin_corregge_email(client):
    uid = _crea(client, "sbagliata@x.it").json()["id"]
    _crea(client, "altro@x.it")
    assert client.put(f"/utenti/{uid}", json={"email": "Altro@X.it"}).status_code == 400
    r = client.put(f"/utenti/{uid}", json={"email": " Giusta@X.it", "password": "Nuova2026"})
    assert r.status_code == 200 and r.json()["email"] == "giusta@x.it"
    assert client.post("/auth/login", json={"email": "giusta@x.it", "password": "Nuova2026"}).status_code == 200
    assert client.post(f"/utenti/{uid}/mostra-password").json()["password"] == "Nuova2026"


def test_email_non_valida(client):
    assert _crea(client, "mario rossi").status_code == 422
