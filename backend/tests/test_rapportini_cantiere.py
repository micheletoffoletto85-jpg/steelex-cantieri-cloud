"""Rapportini: luoghi generici (corso, magazzino…) mai abbinati a un cantiere per
l'indirizzo, spostamento fuori cantiere da qualsiasi stato, ritocchi su cantieri conclusi."""
import os

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:1/test")
os.environ.setdefault("SECRET_KEY", "x" * 40)

from types import SimpleNamespace as NS  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.routers import rapportini as R  # noqa: E402

CONDOMINIO = NS(id=2, nome="Condominio maria", indirizzo="Corso felice e fortunato 79")
MOSSANO = NS(id=7, nome="Mossano", indirizzo="via degli alpini")


@pytest.mark.parametrize("luogo", ["corso", "Corso", "magazzino", "ufficio", "trasferta", "corso formazione"])
def test_luoghi_generici_restano_fuori_cantiere(luogo):
    assert R._match_cantiere(luogo, [CONDOMINIO, MOSSANO]) is None


def test_indirizzo_vale_solo_per_la_parte_che_identifica():
    assert R._match_cantiere("corso felice", [CONDOMINIO, MOSSANO]) == 2
    assert R._match_cantiere("via degli alpini", [CONDOMINIO, MOSSANO]) == 7
    assert R._match_cantiere("via", [CONDOMINIO, MOSSANO]) is None
    # il nome continua a funzionare come prima
    assert R._match_cantiere("condominio maria", [CONDOMINIO, MOSSANO]) == 2
    assert R._match_cantiere("Mosano", [CONDOMINIO, MOSSANO]) == 7


# ── Spostamento fuori cantiere e ritocchi (DB in memoria) ─────────────────────

@pytest.fixture()
def db():
    import importlib, pkgutil
    import app.models
    from app.database import Base
    for m in pkgutil.iter_modules(app.models.__path__):   # registra tutte le tabelle
        importlib.import_module(f"app.models.{m.name}")
    eng = create_engine("sqlite://")
    try:
        Base.metadata.create_all(eng)
    except Exception as e:  # schema con tipi solo-Postgres
        pytest.skip(f"schema non creabile su sqlite: {e}")
    s = sessionmaker(bind=eng)()
    yield s
    s.close()


def _setup(db):
    from app.models.utente import Utente
    from app.models.cantiere import Cantiere
    admin = Utente(id=1, nome="Admin", cognome="STX", email="a@x.it", ruolo="admin", password_hash="x")
    op = Utente(id=5, nome="Marco", cognome="Milella", email="m@x.it", ruolo="artigiano", password_hash="x")
    aperto = Cantiere(id=2, nome="Condominio maria", cliente="Condominio", indirizzo="Corso felice e fortunato 79", stato="in_corso")
    chiuso = Cantiere(id=6, nome="Cortese", cliente="Cortese", stato="completato")
    db.add_all([admin, op, aperto, chiuso])
    db.commit()
    return admin


def _rapportino(db, **kw):
    from app.models.rapportino import RapportinoOperativo
    r = RapportinoOperativo(operativo_id=5, data_lavoro="2026-11-18", ore_lavorate=8,
                            descrizione_lavori="Corso presso 626 Service", riassunto="Corso 626",
                            stato="inviato", **kw)
    db.add(r)
    db.commit()
    return r


def test_validato_sul_cantiere_sbagliato_si_sposta_fuori(db):
    from app.models.diario import DiarioGiornaliero, OreExtra
    from app.models.ore_lavorate import OreLavorate
    admin = _setup(db)
    r = _rapportino(db, cantiere_id=2, fuori_cantiere=False)
    R._esegui_validazione(db, r, 2, admin)
    db.commit()
    assert r.diario_id and db.query(OreExtra).filter(OreExtra.cantiere_id == 2).count() > 0

    out = R.assegna_cantiere_rapportino(r.id, R.AssegnaBody(cantiere_id=None), db=db, user=admin)
    assert out["fuori_cantiere"] is True and out["cantiere_id"] is None
    assert db.query(DiarioGiornaliero).filter(DiarioGiornaliero.cantiere_id == 2).count() == 0
    assert db.query(OreExtra).filter(OreExtra.cantiere_id == 2).count() == 0
    # le ore restano nel registro personale, senza cantiere
    righe = db.query(OreLavorate).filter(OreLavorate.rapportino_id == r.id).all()
    assert righe and float(righe[0].ore) == 8


def test_da_validare_si_valida_fuori_cantiere(db):
    admin = _setup(db)
    r = _rapportino(db, cantiere_id=2, fuori_cantiere=False)
    out = R.valida_rapportino(r.id, R.ValidaBody(fuori_cantiere=True), db=db, user=admin)
    assert out["stato"] == "validato" and out["cantiere_id"] is None and out["fuori_cantiere"] is True


def test_ritocco_su_cantiere_concluso(db):
    from app.models.diario import DiarioGiornaliero
    admin = _setup(db)
    r = _rapportino(db, cantiere_id=None, fuori_cantiere=True)
    out = R.assegna_cantiere_rapportino(r.id, R.AssegnaBody(cantiere_id=6), db=db, user=admin)
    assert out["ritocco"] is True
    R._esegui_validazione(db, r, 6, admin)
    db.commit()
    d = db.query(DiarioGiornaliero).filter(DiarioGiornaliero.id == r.diario_id).first()
    assert d.cantiere_id == 6
    assert "Ritocco su cantiere concluso" in (d.attivita or "")
    assert [c["id"] for c in R.lista_cantieri_conclusi(db=db, user=admin)] == [6]


def test_multi_cantiere_non_si_valida_senza_dividere(db):
    """"Valida" su un rapportino a più cantieri registrava solo il primo e le ore
    degli altri sparivano. Ora serve dividerlo o confermarlo apposta."""
    from fastapi import HTTPException
    admin = _setup(db)
    segs = [{"cantiere": "Condominio maria", "cantiere_id": 2, "ore": 5},
            {"cantiere": "Isola Vicentina", "cantiere_id": None, "ore": 3}]
    r = _rapportino(db, cantiere_id=2, fuori_cantiere=False, multi_cantiere=True, segmenti_cantieri=segs)
    with pytest.raises(HTTPException) as e:
        R.valida_rapportino(r.id, R.ValidaBody(), db=db, user=admin)
    assert e.value.status_code == 409 and r.stato == "inviato"
    out = R.valida_rapportino(r.id, R.ValidaBody(ignora_divisione=True), db=db, user=admin)
    assert out["stato"] == "validato"


def test_viaggio_per_lo_stesso_cantiere_si_valida_senza_dividere(db):
    """Flavian 09/12 (FR n. 382): giornata su un cantiere con un viaggio da Tecnomat per
    le porte. L'IA aveva fatto del viaggio un blocco "trasferta": non è un secondo
    cantiere, il rapportino si valida direttamente."""
    admin = _setup(db)
    segs = [{"cantiere": "Condominio maria", "cantiere_id": 2, "ore": 9},
            {"cantiere": "trasferta", "cantiere_id": None, "ore": None,
             "riassunto": "Viaggio per acquistare le porte da Tecnomat"}]
    r = _rapportino(db, cantiere_id=2, fuori_cantiere=False, multi_cantiere=True, segmenti_cantieri=segs)
    out = R.valida_rapportino(r.id, R.ValidaBody(), db=db, user=admin)
    assert out["stato"] == "validato" and out["cantiere_id"] == 2 and r.multi_cantiere is False


def test_viaggio_senza_cantiere_non_diventa_altro_cantiere():
    dati = {"ore": 9, "lavorazioni": ["Montaggio struttura"],
            "altri_cantieri": [{"cantiere": "Trasferta", "ore": None, "lavorazioni": ["Acquisto porte"],
                                "testo": "Viaggio di 2 ore per le porte da Tecnomat. Il ritorno ha preso 55 minuti."}]}
    assert R._togli_viaggi_stesso_cantiere(dati, 39) == []
    assert dati["ore"] == 9 and "Acquisto porte" in dati["lavorazioni"]
    assert dati["ore_viaggio"] == 0.92      # il ritorno a casa sì, il giro dal fornitore no
    assert len(R._togli_viaggi_stesso_cantiere({"altri_cantieri": [{"cantiere": "trasferta"}]}, None)) == 1
    assert len(R._togli_viaggi_stesso_cantiere({"altri_cantieri": [{"cantiere": "ufficio", "ore": 2}]}, 39)) == 1


def test_viaggio_casa():
    assert R._viaggio_casa("Il ritorno ha preso 55 minuti.") == 0.92
    assert R._viaggio_casa("Andata un'ora e ritorno mezz'ora") == 1.5
    assert R._viaggio_casa("Viaggio di 2 ore per le porte da Tecnomat.") is None
    assert R._viaggio_casa("Rientro a casa 1 ora e 15 minuti") == 1.25


def test_blocco_ritorno_senza_luogo_non_e_altro_cantiere():
    """"Un'ora di ritorno e carico sedie per uffici" staccato dall'IA con cantiere vuoto:
    non è un secondo cantiere, e l'ora di ritorno non diventa lavoro. (port FR 30220db)"""
    from app.routers.rapportini import e_blocco_viaggio, _togli_viaggi_stesso_cantiere
    blocco = {"cantiere": None, "cantiere_id": None, "ore": 1,
              "testo": "Un'ora di ritorno e carico sedie per uffici.", "lavorazioni": ["Carico sedie per uffici"]}
    assert e_blocco_viaggio(blocco)
    assert e_blocco_viaggio({"cantiere": "Viaggio di ritorno", "ore": 1})
    assert not e_blocco_viaggio({"cantiere": "Magazzino", "ore": 1})
    dati = {"ore": 6.5, "altri_cantieri": [blocco], "lavorazioni": []}
    assert _togli_viaggi_stesso_cantiere(dati, 60) == []
    assert dati["ore"] == 6.5 and dati["ore_viaggio"] == 1.0
    assert "Carico sedie per uffici" in dati["lavorazioni"]
