"""Bolle e fatture: foto → spesa del cantiere con le righe voce per voce (port FR).

- Gli operatori (artigiano, operativo, capocantiere sub) caricano la foto della
  bolla dal loro cantiere: la spesa compare nella sezione Spese di admin e
  amministrazione come se l'avesse caricata l'admin, segnata "da verificare".
- Admin/amministrazione/capocantiere usano lo stesso percorso dal tasto "Foto AI".
- Ogni riga stampata diventa una riga in righe_spesa.
"""
import os
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models.cantiere import Cantiere
from app.models.economico import RigaSpesa, Spesa
from app.models.utente import Utente

router = APIRouter(prefix="/cantieri", tags=["Bolle"])

RUOLI_ECONOMIA = {"admin", "amministrazione", "capo_cantiere"}
RUOLI_OPERATORI = {"artigiano", "operativo", "capo_cantiere_sub"}
ESTENSIONI = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".pdf"}
MAX_MB = 20


def ruolo(user) -> str:
    return getattr(user.ruolo, "value", user.ruolo)


def _cantiere(db: Session, cantiere_id: int, user: Utente) -> Cantiere:
    from app.routers.cantieri import _check_accesso
    c = db.query(Cantiere).filter(Cantiere.id == cantiere_id).first()
    if not c:
        raise HTTPException(404, "Cantiere non trovato")
    _check_accesso(c, user)
    return c


def _riga_out(r: RigaSpesa, con_prezzi: bool = True) -> dict:
    d = {"id": r.id, "ordine": r.ordine, "codice": r.codice, "descrizione": r.descrizione,
         "quantita": r.quantita, "um": r.um, "tipo": r.tipo}
    if con_prezzi:
        d.update({"prezzo_unitario": r.prezzo_unitario, "sconto": r.sconto, "importo": r.importo})
    return d


def righe_per_spese(db: Session, spese_ids: list, con_prezzi: bool = True) -> dict:
    """{spesa_id: [righe]} in una sola query."""
    if not spese_ids:
        return {}
    out = {}
    for r in (db.query(RigaSpesa).filter(RigaSpesa.spesa_id.in_(spese_ids))
              .order_by(RigaSpesa.spesa_id, RigaSpesa.ordine, RigaSpesa.id).all()):
        out.setdefault(r.spesa_id, []).append(_riga_out(r, con_prezzi))
    return out


def spesa_out(db: Session, s: Spesa, righe: Optional[list] = None) -> dict:
    autore = db.query(Utente).filter(Utente.id == s.creato_da).first() if s.creato_da else None
    return {
        "id": s.id, "cantiere_id": s.cantiere_id, "descrizione": s.descrizione, "fornitore": s.fornitore,
        "categoria": getattr(s.categoria, "value", s.categoria), "importo": s.importo,
        "imponibile": s.imponibile, "data": s.data.isoformat() if s.data else None, "note": s.note,
        "allegato_url": s.allegato_url, "allegato_tipo": s.allegato_tipo,
        "origine": s.origine, "numero_documento": s.numero_documento, "tipo_documento": s.tipo_documento,
        "da_verificare": bool(s.da_verificare),
        "creato_da_nome": f"{autore.nome} {autore.cognome or ''}".strip() if autore else None,
        "creato_da_ruolo": ruolo(autore) if autore else None,
        "creato_il": s.creato_il.isoformat() if s.creato_il else None,
        "righe": righe if righe is not None else righe_per_spese(db, [s.id]).get(s.id, []),
    }


@router.post("/{cantiere_id}/spese/da-documento", status_code=201)
async def carica_documento(cantiere_id: int, file: UploadFile = File(...),
                           db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    """Foto o PDF di bolla/fattura → spesa con le righe lette una per una."""
    r = ruolo(user)
    if r not in RUOLI_ECONOMIA | RUOLI_OPERATORI:
        raise HTTPException(403, "Caricamento bolle non disponibile per il tuo profilo")
    c = _cantiere(db, cantiere_id, user)
    ext = os.path.splitext((file.filename or "").lower())[1] or ".jpg"
    if ext not in ESTENSIONI:
        raise HTTPException(400, "Carica una foto (JPG, PNG, HEIC) o un PDF")
    contenuto = await file.read()
    if not contenuto:
        raise HTTPException(400, "File vuoto")
    if len(contenuto) > MAX_MB * 1024 * 1024:
        raise HTTPException(413, f"File troppo grande (max {MAX_MB} MB)")

    from app import bolle
    try:
        letto = bolle.leggi(contenuto, file.filename or f"bolla{ext}")
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, f"Non riesco a leggere il documento: {e}")

    # il file originale resta sempre allegato alla spesa
    from app.storage import salva_file
    url, _ = salva_file(contenuto, f"spese/{cantiere_id}", ext)

    importo, imponibile = bolle.importi_spesa(letto)
    operatore = r in RUOLI_OPERATORI
    note = []
    if letto["righe_senza_prezzo"]:
        note.append(f"{letto['righe_senza_prezzo']} righe senza prezzo: da completare con la fattura.")
    if operatore:
        note.append(f"Caricata da {user.nome} {user.cognome or ''}".strip() + ".")
    try:
        data_doc = date.fromisoformat(letto["data"]) if letto["data"] else date.today()
    except ValueError:
        data_doc = date.today()
    s = Spesa(
        cantiere_id=cantiere_id, descrizione=bolle.descrizione_breve(letto),
        fornitore=letto["fornitore"], categoria="materiali", importo=importo, imponibile=imponibile,
        data=data_doc, note=" ".join(note) or None, allegato_url=url,
        allegato_tipo="pdf" if ext == ".pdf" else "foto",
        origine="bolla_operatore" if operatore else "foto",
        numero_documento=letto["numero_documento"], tipo_documento=letto["tipo_documento"],
        da_verificare=True, creato_da=user.id,
    )
    db.add(s)
    db.flush()
    for riga in letto["righe"]:
        db.add(RigaSpesa(spesa_id=s.id, **{k: riga[k] for k in (
            "ordine", "codice", "descrizione", "quantita", "um", "prezzo_unitario", "sconto", "importo", "tipo")}))
    db.commit()
    db.refresh(s)

    if operatore:
        try:
            from app.routers.notifiche import notifica_cantiere
            notifica_cantiere(
                db, cantiere_id, ruoli=["admin", "amministrazione"],
                titolo="🧾 Bolla caricata da un operatore",
                corpo=f"{user.nome}: {letto['fornitore'] or 'fornitore'} · {len(letto['righe'])} righe"
                      f" · {c.nome[:40]} — da verificare in Spese",
                escludi_id=user.id, url=f"/cantieri/{cantiere_id}#economia",
            )
        except Exception:  # noqa: BLE001 — la notifica non deve far perdere la bolla
            pass
    return spesa_out(db, s, righe_per_spese(db, [s.id], con_prezzi=not operatore).get(s.id, []))


def _solo_economia(db, cantiere_id, user):
    from app.routers.economico import _check
    _check(cantiere_id, db, user)
    if ruolo(user) not in RUOLI_ECONOMIA:
        raise HTTPException(403, "Modulo economico riservato")


@router.get("/{cantiere_id}/spese-dettaglio")
def spese_con_righe(cantiere_id: int, db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    """Spese del cantiere con le righe dei documenti (sezione Spese)."""
    _solo_economia(db, cantiere_id, user)
    spese = (db.query(Spesa).filter(Spesa.cantiere_id == cantiere_id)
             .order_by(Spesa.creato_il.desc()).all())
    righe = righe_per_spese(db, [s.id for s in spese])
    return [spesa_out(db, s, righe.get(s.id, [])) for s in spese]


@router.get("/{cantiere_id}/bolle-mie")
def mie_bolle(cantiere_id: int, db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    """Le bolle che ho caricato su questo cantiere (conferma per l'operatore, senza prezzi)."""
    _cantiere(db, cantiere_id, user)
    spese = (db.query(Spesa).filter(Spesa.cantiere_id == cantiere_id, Spesa.creato_da == user.id,
                                    Spesa.origine.in_(("bolla_operatore", "foto")))
             .order_by(Spesa.creato_il.desc()).limit(20).all())
    righe = righe_per_spese(db, [s.id for s in spese], con_prezzi=False)
    return [{"id": s.id, "data": s.data.isoformat() if s.data else None, "fornitore": s.fornitore,
             "numero_documento": s.numero_documento, "da_verificare": bool(s.da_verificare),
             "allegato_url": s.allegato_url, "righe": righe.get(s.id, [])} for s in spese]


class RigaIn(BaseModel):
    codice: Optional[str] = None
    descrizione: str
    quantita: Optional[float] = None
    um: Optional[str] = None
    prezzo_unitario: Optional[float] = None
    sconto: Optional[str] = None
    importo: Optional[float] = None
    tipo: str = "materiale"


class RigheIn(BaseModel):
    righe: List[RigaIn]
    aggiorna_imponibile: bool = False


def _spesa(db, cantiere_id, spesa_id, user) -> Spesa:
    _solo_economia(db, cantiere_id, user)
    s = db.query(Spesa).filter(Spesa.id == spesa_id, Spesa.cantiere_id == cantiere_id).first()
    if not s:
        raise HTTPException(404, "Spesa non trovata")
    return s


@router.put("/{cantiere_id}/spese/{spesa_id}/righe")
def salva_righe(cantiere_id: int, spesa_id: int, body: RigheIn,
                db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    """Correzione a mano delle righe lette (descrizione, quantità, prezzo, tipo)."""
    from app.bolle import TIPI_RIGA
    s = _spesa(db, cantiere_id, spesa_id, user)
    db.query(RigaSpesa).filter(RigaSpesa.spesa_id == s.id).delete(synchronize_session=False)
    for i, r in enumerate(body.righe):
        if not r.descrizione.strip():
            continue
        imp = r.importo
        if imp is None and r.prezzo_unitario is not None and r.quantita is not None:
            imp = round(r.prezzo_unitario * r.quantita, 2)
        db.add(RigaSpesa(spesa_id=s.id, ordine=i, codice=r.codice, descrizione=r.descrizione.strip()[:500],
                         quantita=r.quantita, um=r.um, prezzo_unitario=r.prezzo_unitario, sconto=r.sconto,
                         importo=imp, tipo=r.tipo if r.tipo in TIPI_RIGA else "materiale"))
    db.flush()
    if body.aggiorna_imponibile:
        s.imponibile = round(sum((r.importo or 0) for r in db.query(RigaSpesa).filter(RigaSpesa.spesa_id == s.id)), 2)
    db.commit()
    return spesa_out(db, s)


class VerificaIn(BaseModel):
    imponibile: Optional[float] = None


@router.post("/{cantiere_id}/spese/{spesa_id}/verificata")
def segna_verificata(cantiere_id: int, spesa_id: int, body: VerificaIn = VerificaIn(),
                     db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    s = _spesa(db, cantiere_id, spesa_id, user)
    if body.imponibile is not None:
        s.imponibile = round(body.imponibile, 2)
    s.da_verificare = False
    db.commit()
    return spesa_out(db, s)
