# Bolle lette riga per riga → spese; pagina Lavoro operatori (port FR)
import asyncio
import io
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import utente, cantiere, diario, documento, economico, notifica, raccolta_docs, nota_campo, fornitore_rating, artigiano, non_conformita, notifica_inapp, rapportino, programmazione, assegnazione, ore_lavorate, foto_cantiere  # noqa: F401
from app.database import Base
from app.models.cantiere import Cantiere
from app.models.economico import PreventivoCantiere, RigaSpesa, Spesa
from app.models.assegnazione import AssegnazioneOperatore
from app.models.utente import Utente
from app import bolle as B
from app.routers import bolle as RB
from app.routers import lavoro_operatore as RL

LETTO_IA = {
    "tipo_documento": "bolla", "numero_documento": "DDT 12", "data": "2026-12-09", "fornitore": "Edil Srl",
    "imponibile": 130.0, "iva_perc": 22, "totale": 158.6,
    "righe": [
        {"codice": "L13", "descrizione": "LASTRA 13 120X200", "quantita": 10, "um": "PZ",
         "prezzo_unitario": 6.0, "sconto": None, "importo": None, "tipo": "materiale"},
        {"codice": None, "descrizione": "PUNTA SDS 6", "quantita": 2, "um": "PZ",
         "prezzo_unitario": None, "sconto": None, "importo": 10.0, "tipo": "attrezzatura"},
        {"codice": None, "descrizione": "TRASPORTO", "quantita": 1, "um": None,
         "prezzo_unitario": None, "sconto": None, "importo": None, "tipo": "servizio"},
    ],
}


def _db(monkeypatch):
    import app.routers.cantieri as rc
    import app.routers.economico as re_
    monkeypatch.setattr(rc, "_check_accesso", lambda c, u: None)
    monkeypatch.setattr(re_, "_check", lambda cid, db, u: None)
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    c = Cantiere(nome="Rossi", cliente="Rossi", indirizzo="Via Roma 1", citta="Thiene")
    op = Utente(email="op@x.it", nome="Ion", cognome="Pop", password_hash="x", ruolo="artigiano")
    db.add_all([c, op]); db.flush()
    return db, c, op


def _upload(nome="bolla.jpg"):
    from starlette.datastructures import UploadFile
    return UploadFile(file=io.BytesIO(b"fake"), filename=nome)


def test_normalizza_righe():
    letto = B.normalizza(LETTO_IA)
    r = letto["righe"]
    assert [x["tipo"] for x in r] == ["materiale", "attrezzatura", "servizio"]
    assert r[0]["importo"] == 60.0 and r[1]["prezzo_unitario"] == 5.0
    assert letto["righe_senza_prezzo"] == 1 and letto["somma_righe"] == 70.0
    assert B.importi_spesa(letto) == (158.6, 130.0)
    assert B.descrizione_breve(letto) == "LASTRA 13 120X200; PUNTA SDS 6; TRASPORTO"


def test_operatore_carica_bolla_va_in_spese(monkeypatch):
    db, c, op = _db(monkeypatch)
    monkeypatch.setattr(B, "chiedi_ia", lambda imm: LETTO_IA)
    monkeypatch.setattr(B, "immagini_documento", lambda cont, ext: [("image/jpeg", b"x")])
    import app.storage
    monkeypatch.setattr(app.storage, "salva_file", lambda cont, cart, ext: (f"/uploads/{cart}/a{ext}", "k"))
    notifiche = []
    import app.routers.notifiche as N
    monkeypatch.setattr(N, "notifica_cantiere", lambda *a, **k: notifiche.append(k))
    out = asyncio.run(RB.carica_documento(c.id, _upload(), db, op))
    assert out["origine"] == "bolla_operatore" and out["da_verificare"]
    assert "prezzo_unitario" not in out["righe"][0]        # l'operatore non vede i prezzi
    assert notifiche and notifiche[0]["ruoli"] == ["admin", "amministrazione"]
    admin = Utente(id=99, email="a@x.it", nome="Mi", cognome="T", password_hash="x", ruolo="admin")
    spese = RB.spese_con_righe(c.id, db, admin)
    assert len(spese) == 1 and spese[0]["creato_da_nome"] == "Ion Pop"
    assert spese[0]["importo"] == 158.6 and spese[0]["imponibile"] == 130.0
    assert [r["importo"] for r in spese[0]["righe"]] == [60.0, 10.0, None]
    RB.segna_verificata(c.id, spese[0]["id"], RB.VerificaIn(), db, admin)
    assert db.query(Spesa).one().da_verificare is False
    assert db.query(RigaSpesa).count() == 3


def test_ruoli_non_ammessi(monkeypatch):
    db, c, op = _db(monkeypatch)
    cliente = SimpleNamespace(id=5, ruolo=SimpleNamespace(value="cliente"), nome="C", cognome="")
    with pytest.raises(HTTPException):
        asyncio.run(RB.carica_documento(c.id, _upload(), db, cliente))
    with pytest.raises(HTTPException):
        RB.spese_con_righe(c.id, db, op)
    with pytest.raises(HTTPException):
        RL.lavoro_cantiere(c.id, db, cliente)


def test_pagina_lavoro(monkeypatch):
    db, c, op = _db(monkeypatch)
    db.add(PreventivoCantiere(cantiere_id=c.id, stato="accettato", tipo="base", voci=[
        {"descrizione": "Parete in cartongesso doppia lastra. Compresi stucco e nastro.", "qt": 40, "um": "mq",
         "prezzo_unitario": 50},
        {"descrizione": "Opzione non scelta", "qt": 1, "um": "mq", "opzionale": True},
    ]))
    db.add(PreventivoCantiere(cantiere_id=c.id, stato="accettato", tipo="extra", numero="E1", voci=[
        {"descrizione": "Pittura una mano", "qt": 1, "um": "a corpo"}]))
    db.add(PreventivoCantiere(cantiere_id=c.id, stato="bozza", tipo="base", voci=[{"descrizione": "Bozza"}]))
    db.add(AssegnazioneOperatore(utente_id=op.id, data=date.today() + timedelta(days=1), turno="M",
                                 cantiere_id=c.id, lavorazione="Pareti piano terra"))
    db.commit()
    out = RL.lavoro_cantiere(c.id, db, op)
    v = out["lavorazioni"]["voci"]
    assert len(v) == 1 and v[0]["titolo"] == "Parete in cartongesso doppia lastra"
    assert v[0]["descrizione"].endswith("nastro.") and v[0]["quantita"] == 40 and "prezzo_unitario" not in v[0]
    assert out["lavorazioni"]["extra"][0]["quantita"] is None
    assert out["miei_turni"][0]["turni"][0]["cosa"] == "Pareti piano terra"
    assert out["puo_caricare_bolle"]


# ── stato di fatto: foto/video del sopralluogo per gli operatori ─────────────

def test_stato_di_fatto_caricato_dal_capo_cantiere_lo_vede_l_operatore(monkeypatch):
    from starlette.datastructures import UploadFile, Headers
    from app.routers import stato_di_fatto as SF
    import app.storage as ST
    db, c, op = _db(monkeypatch)
    capo = Utente(email="cc@x.it", nome="Marco", cognome="B", password_hash="x", ruolo="capo_cantiere")
    db.add(capo); db.commit()
    salvati = []
    monkeypatch.setattr(ST, "salva_file", lambda cont, cartella, ext, ct=None: salvati.append((ext, ct)) or
                        (f"https://r2/{cartella}/x{ext}", f"{cartella}/x{ext}"))
    up = lambda nome, tipo: UploadFile(file=io.BytesIO(b"123"), filename=nome, headers=Headers({"content-type": tipo}))
    video = asyncio.run(SF.carica(c.id, up("IMG_0001.MOV", "video/quicktime"), "Bagno prima dei lavori", db, capo))
    foto = asyncio.run(SF.carica(c.id, up("p.jpg", "image/jpeg"), "", db, capo))
    assert video["tipo"] == "video" and salvati[0] == (".mov", "video/quicktime")
    assert foto["tipo"] == "foto" and salvati[1] == (".jpg", None)
    # l'operatore non carica, ma lo vede nella pagina Lavoro
    with pytest.raises(HTTPException):
        asyncio.run(SF.carica(c.id, up("p.jpg", "image/jpeg"), "", db, op))
    pagina = RL.lavoro_cantiere(c.id, db, op)
    assert {x["tipo"] for x in pagina["stato_di_fatto"]} == {"foto", "video"}
    assert any(x["nota"] == "Bagno prima dei lavori" for x in pagina["stato_di_fatto"])
    # cliente escluso
    cliente = SimpleNamespace(id=77, ruolo=SimpleNamespace(value="cliente"))
    with pytest.raises(HTTPException):
        SF.lista(c.id, db, cliente)
    # lo toglie chi l'ha caricato (o l'amministrazione), non l'operatore
    monkeypatch.setattr(ST, "elimina_file", lambda *a, **k: None)
    with pytest.raises(HTTPException):
        SF.elimina(c.id, video["id"], db, op)
    SF.elimina(c.id, video["id"], db, capo)
    assert len(SF.lista(c.id, db, op)["elementi"]) == 1
