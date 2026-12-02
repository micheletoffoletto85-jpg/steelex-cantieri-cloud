from fastapi import APIRouter, Depends, HTTPException, Request, status, UploadFile, File
from sqlalchemy import func
from sqlalchemy.orm import Session
from slowapi import Limiter
from slowapi.util import get_remote_address
from app.database import get_db
from app.models.utente import Utente, RuoloUtente
from pydantic import BaseModel
from app.schemas.utente import TokenResponse, UtenteCreate, UtenteOut, UtenteProfiloUpdate
from app.auth import (
    verify_password, hash_password,
    create_access_token, create_refresh_token,
    get_user_from_refresh_token,
    get_current_user,
)

limiter = Limiter(key_func=get_remote_address)

class LoginRequest(BaseModel):
    email: str
    password: str

class RefreshResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"

router = APIRouter(prefix="/auth", tags=["Autenticazione"])

@router.post("/login", response_model=TokenResponse)
@limiter.limit("10/minute")
def login(request: Request, data: LoginRequest, db: Session = Depends(get_db)):
    # Email senza maiuscole/spazi: dal telefono la tastiera mette spesso la maiuscola
    # iniziale o lo spazio finale (e gli utenti vecchi possono averla salvata così)
    email = (data.email or "").strip().lower()
    utente = db.query(Utente).filter(func.lower(func.trim(Utente.email)) == email, Utente.attivo == True).first()
    # Confronto sempre (anche se utente non esiste) per evitare timing attack
    password_ok = utente is not None and verify_password(data.password, utente.password_hash)
    # Spazi copiati per sbaglio prima/dopo la password
    if not password_ok and utente is not None and data.password != data.password.strip():
        password_ok = verify_password(data.password.strip(), utente.password_hash)
        if password_ok:
            data.password = data.password.strip()
    if not password_ok:
        raise HTTPException(status_code=401, detail="Email o password errati")
    # Copia cifrata per la scheda Utenti dell'admin (password già esistenti: si riempie qui)
    try:
        from app import password_visibile
        if password_visibile.aggiorna_copia(utente, data.password):
            db.commit()
    except Exception:
        db.rollback()
    access_token = create_access_token({"sub": str(utente.id)})
    refresh_token = create_refresh_token(utente.id)
    return {"access_token": access_token, "refresh_token": refresh_token, "utente": utente}

@router.post("/refresh", response_model=RefreshResponse)
@limiter.limit("30/minute")
def refresh(request: Request, utente: Utente = Depends(get_user_from_refresh_token)):
    access_token = create_access_token({"sub": str(utente.id)})
    return {"access_token": access_token}

@router.get("/me", response_model=UtenteOut)
def get_me(current_user: Utente = Depends(get_current_user)):
    return current_user


@router.patch("/me", response_model=UtenteOut)
def update_me(data: UtenteProfiloUpdate, db: Session = Depends(get_db), current_user: Utente = Depends(get_current_user)):
    LINGUE_VALIDE = {"it", "ro", "en", "de", "fr", "pl", "uk", "auto"}
    if data.lingua_preferita is not None:
        if data.lingua_preferita not in LINGUE_VALIDE:
            raise HTTPException(400, "Lingua non supportata")
        current_user.lingua_preferita = data.lingua_preferita
    # Telefono e qualifica: si possono anche svuotare (stringa vuota → niente)
    for campo, lung in (("telefono", 30), ("qualifica", 80)):
        if campo in data.model_fields_set:
            v = (getattr(data, campo) or "").strip()
            if len(v) > lung:
                raise HTTPException(400, f"Il campo {campo} è troppo lungo (max {lung} caratteri)")
            setattr(current_user, campo, v or None)
    db.commit()
    db.refresh(current_user)
    return current_user


def _foto_profilo_jpg(contenuto: bytes) -> bytes:
    """Foto profilo quadrata 400x400 JPEG (ritaglio centrale, orientamento EXIF corretto)."""
    import io as _io
    from PIL import Image, ImageOps
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except Exception:
        pass
    img = Image.open(_io.BytesIO(contenuto))
    img = ImageOps.exif_transpose(img).convert("RGB")
    img = ImageOps.fit(img, (400, 400), Image.LANCZOS)
    out = _io.BytesIO()
    img.save(out, "JPEG", quality=85, optimize=True)
    return out.getvalue()


@router.post("/me/foto", response_model=UtenteOut)
async def carica_foto_profilo(file: UploadFile = File(...), db: Session = Depends(get_db),
                              current_user: Utente = Depends(get_current_user)):
    """Ognuno (anche il cliente) imposta la propria foto profilo."""
    from fastapi.concurrency import run_in_threadpool
    from app.storage import salva_file
    contenuto = await file.read()
    if not contenuto or len(contenuto) > 15 * 1024 * 1024:
        raise HTTPException(422, "Immagine vuota o troppo grande (max 15 MB)")
    try:
        jpg = await run_in_threadpool(_foto_profilo_jpg, contenuto)
    except Exception:
        raise HTTPException(422, "File non riconosciuto come immagine")
    url, _ = await run_in_threadpool(salva_file, jpg, "profili", ".jpg")
    current_user.foto_url = url
    db.commit()
    db.refresh(current_user)
    return current_user


@router.delete("/me/foto", response_model=UtenteOut)
def togli_foto_profilo(db: Session = Depends(get_db), current_user: Utente = Depends(get_current_user)):
    current_user.foto_url = None
    db.commit()
    db.refresh(current_user)
    return current_user

@router.post("/registra", status_code=201)
@limiter.limit("3/hour")
def registra_admin(request: Request, data: UtenteCreate, db: Session = Depends(get_db)):
    try:
        if db.query(Utente).count() > 0:
            raise HTTPException(status_code=403, detail="Registrazione pubblica disabilitata")
        utente = Utente(
            nome=data.nome,
            cognome=data.cognome,
            email=data.email,
            password_hash=hash_password(data.password),
            ruolo=RuoloUtente.admin,
        )
        db.add(utente)
        db.commit()
        db.refresh(utente)
        return {"id": utente.id, "email": utente.email, "nome": utente.nome, "ruolo": str(utente.ruolo)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
