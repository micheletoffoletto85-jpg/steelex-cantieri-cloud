# Orario di inizio nel Gantt operatori: standard 07:30, variazioni comunicate all'operatore
from datetime import date, timedelta
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import utente, cantiere, diario, documento, economico, notifica, raccolta_docs, nota_campo, fornitore_rating, artigiano, non_conformita, notifica_inapp, rapportino, programmazione, assegnazione  # noqa: F401
from app.database import Base
from app.models.cantiere import Cantiere
from app.models.utente import Utente
from app.models.artigiano import Artigiano
from app.models.assegnazione import AssegnazioneOperatore, ora_effettiva
from app.routers import assegnazioni as R
from app.routers.programmazione import _ass_info


def _setup(monkeypatch):
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng, tables=[
        Utente.__table__, Cantiere.__table__, Artigiano.__table__, AssegnazioneOperatore.__table__,
    ])
    db = sessionmaker(bind=eng)()
    admin = Utente(nome="m", cognome="T", email="m@t.it", password_hash="x", ruolo="admin", attivo=True)
    op = Utente(nome="Marco", cognome="M", email="o@t.it", password_hash="x", ruolo="artigiano", attivo=True)
    c = Cantiere(nome="Retecasa", cliente="R")
    db.add_all([admin, op, c]); db.commit()
    inviate = []
    import app.routers.notifiche as N
    monkeypatch.setattr(N, "invia_notifica", lambda db_, uids, titolo, corpo, url="/", **k: inviate.append((uids, titolo, corpo)))
    return db, admin, op, c, inviate


def _cella(op, c, giorno, turno="M", **extra):
    return R.AssegnazioneBody(utente_id=op.id, data=giorno, turno=turno, tipo="cantiere", cantiere_id=c.id, **extra)


def test_standard_mattino_e_normalizzazione():
    a = AssegnazioneOperatore(turno="M", tipo="cantiere", cantiere_id=1)
    assert ora_effettiva(a) == "07:30"
    a.turno = "P"
    assert ora_effettiva(a) is None
    a.ora_inizio = "13:30"
    assert ora_effettiva(a) == "13:30"
    a.tipo = "ferie"
    assert ora_effettiva(a) is None
    assert R._norm_ora("7.00") == "07:00"
    assert R._norm_ora("7:30") is None     # uguale allo standard = nessuna variazione
    assert R._norm_ora("") is None


def test_cambio_orario_avvisa_l_operatore(monkeypatch):
    db, admin, op, c, inviate = _setup(monkeypatch)
    domani = date.today() + timedelta(days=1)
    # turno nuovo all'orario standard: nessun avviso
    r = R.upsert_bulk(R.BulkBody(celle=[_cella(op, c, domani)]), db, admin)
    assert r["avvisati_orario"] == 0 and not inviate
    # cambio a 06:30 → avviso
    r = R.upsert_bulk(R.BulkBody(celle=[_cella(op, c, domani, ora_inizio="6:30")]), db, admin)
    assert r["avvisati_orario"] == 1
    assert inviate[-1][0] == [op.id] and "06:30" in inviate[-1][2] and "Retecasa" in inviate[-1][2]
    # salvo di nuovo la cella senza mandare l'ora (es. cambio lavorazione): l'ora resta, niente avviso
    n = len(inviate)
    R.upsert_bulk(R.BulkBody(celle=[_cella(op, c, domani, lavorazione="Rasatura")]), db, admin)
    riga = db.query(AssegnazioneOperatore).one()
    assert riga.ora_inizio == "06:30" and len(inviate) == n
    info = _ass_info(riga)
    assert info["ora_inizio"] == "06:30" and info["ora_variata"]
    # ritorno allo standard → avviso col nuovo orario
    R.upsert_bulk(R.BulkBody(celle=[_cella(op, c, domani, ora_inizio=None)]), db, admin)
    assert riga.ora_inizio is None and "07:30" in inviate[-1][2]


def test_giorni_passati_non_avvisano(monkeypatch):
    db, admin, op, c, inviate = _setup(monkeypatch)
    ieri = date.today() - timedelta(days=1)
    r = R.upsert_bulk(R.BulkBody(celle=[_cella(op, c, ieri, ora_inizio="08:00")]), db, admin)
    assert r["avvisati_orario"] == 0 and not inviate


def test_programma_settimana_con_orario(monkeypatch):
    db, admin, op, c, inviate = _setup(monkeypatch)
    lun = date.today() + timedelta(days=7 - date.today().weekday())
    R.upsert_bulk(R.BulkBody(celle=[_cella(op, c, lun), _cella(op, c, lun + timedelta(days=1), ora_inizio="08:00")]), db, admin)
    anno, sett, _ = lun.isocalendar()
    inviate.clear()
    R.pubblica_settimana(R.PubblicaBody(anno=anno, settimana=sett), db, admin)
    corpo = inviate[0][2]
    righe = corpo.splitlines()
    assert righe[1].startswith("Lun:") and righe[1].endswith("Retecasa ore 07:30")
    assert righe[2].startswith("Mar:") and righe[2].endswith("Retecasa ore 08:00")
