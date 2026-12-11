"""Stato di fatto del cantiere: com'era prima di iniziare (port FR).

Foto e video che admin, amministrazione o capo cantiere fanno al sopralluogo.
Gli operatori li vedono nella scheda "Lavoro" del cantiere, subito dopo
posizione e meteo. Cliente e fornitore non li vedono.
"""
import os

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models.utente import Utente

router = APIRouter(prefix="/cantieri", tags=["Stato di fatto"])

RUOLI_CARICA = {"admin", "amministrazione", "capo_cantiere"}
RUOLI_NEGATI = {"cliente", "fornitore"}
ESTENSIONI_VIDEO = {".mp4": "video/mp4", ".mov": "video/quicktime", ".m4v": "video/mp4", ".webm": "video/webm",
                    ".3gp": "video/3gpp"}
MAX_MB = 50


def ruolo(user) -> str:
    return getattr(user.ruolo, "value", user.ruolo)


def _accesso(db: Session, cantiere_id: int, user: Utente):
    """Stesso controllo delle altre sezioni del cantiere; cliente e fornitore esclusi."""
    from app.models.cantiere import Cantiere
    from app.routers.cantieri import _check_accesso
    c = db.query(Cantiere).filter(Cantiere.id == cantiere_id).first()
    if not c:
        raise HTTPException(404, "Cantiere non trovato")
    _check_accesso(c, user)
    if ruolo(user) in RUOLI_NEGATI:
        raise HTTPException(403, "Sezione non disponibile")


def _out(x) -> dict:
    return {"id": x.id, "url": x.url, "tipo": x.tipo, "nota": x.nota, "fonte": "caricato",
            "autore": f"{x.autore.nome} {x.autore.cognome}".strip() if x.autore else None,
            "autore_id": x.autore_id,
            "data": x.creato_il.date().isoformat() if x.creato_il else None}


def elenco(db, cantiere_id: int) -> list:
    from app.models.foto_cantiere import StatoDiFatto
    caricati = (db.query(StatoDiFatto).filter(StatoDiFatto.cantiere_id == cantiere_id)
                .order_by(StatoDiFatto.creato_il.desc(), StatoDiFatto.id.desc()).all())
    return [_out(x) for x in caricati]


@router.get("/{cantiere_id}/stato-di-fatto")
def lista(cantiere_id: int, db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    _accesso(db, cantiere_id, user)
    return {"elementi": elenco(db, cantiere_id), "puo_caricare": ruolo(user) in RUOLI_CARICA}


@router.post("/{cantiere_id}/stato-di-fatto")
async def carica(cantiere_id: int, file: UploadFile = File(...), nota: str = Form(""),
                 db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    _accesso(db, cantiere_id, user)
    if ruolo(user) not in RUOLI_CARICA:
        raise HTTPException(403, "Lo stato di fatto lo caricano admin, amministrazione e capo cantiere")
    from app.models.foto_cantiere import StatoDiFatto
    from app import storage
    from starlette.concurrency import run_in_threadpool

    contenuto = await file.read()
    if len(contenuto) > MAX_MB * 1024 * 1024:
        raise HTTPException(413, f"File troppo grande (massimo {MAX_MB} MB): accorcia il video")
    ext = os.path.splitext(file.filename or "")[1].lower()
    ct = (file.content_type or "").split(";")[0].strip().lower()
    if ext in ESTENSIONI_VIDEO or ct.startswith("video/"):
        tipo = "video"
        ext = ext if ext in ESTENSIONI_VIDEO else {"video/quicktime": ".mov", "video/webm": ".webm"}.get(ct, ".mp4")
        content_type = ESTENSIONI_VIDEO[ext]
    elif ct.startswith("image/") or ext in {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}:
        tipo, content_type = "foto", None
        ext = ext or ".jpg"
    else:
        raise HTTPException(415, "Carica una foto o un video")
    url, chiave = await run_in_threadpool(storage.salva_file, contenuto, f"stato_di_fatto/{cantiere_id}", ext, content_type)
    x = StatoDiFatto(cantiere_id=cantiere_id, url=url, chiave=chiave, tipo=tipo,
                     nota=(nota or "").strip()[:500] or None, autore_id=user.id)
    db.add(x)
    db.commit()
    db.refresh(x)
    return _out(x)


@router.delete("/{cantiere_id}/stato-di-fatto/{elemento_id}")
def elimina(cantiere_id: int, elemento_id: int, db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    _accesso(db, cantiere_id, user)
    from app.models.foto_cantiere import StatoDiFatto
    x = (db.query(StatoDiFatto)
         .filter(StatoDiFatto.id == elemento_id, StatoDiFatto.cantiere_id == cantiere_id).first())
    if x is None:
        raise HTTPException(404, "Non trovato")
    if not (ruolo(user) in {"admin", "amministrazione"} or (ruolo(user) in RUOLI_CARICA and x.autore_id == user.id)):
        raise HTTPException(403, "Può toglierlo solo chi l'ha caricato o l'amministrazione")
    chiave = x.chiave
    db.delete(x)
    db.commit()
    if chiave:
        try:
            from app import storage
            storage.elimina_file(chiave)
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True}
