from pydantic import BaseModel, field_validator
from datetime import datetime
from typing import Optional
from app.models.utente import RuoloUtente

RUOLI_VALIDI = {r.value for r in RuoloUtente}


def normalizza_email(v):
    """Email sempre senza spazi e in minuscolo: dal telefono capita spesso
    la maiuscola iniziale o lo spazio finale, e poi il login non la trovava."""
    if v is None:
        return v
    v = str(v).strip().lower()
    if not v or "@" not in v or " " in v:
        raise ValueError("Email non valida")
    return v

class UtenteBase(BaseModel):
    nome: str
    cognome: str
    email: str
    telefono: Optional[str] = None
    ruolo: str = "capo_cantiere"
    tipo_professione: Optional[str] = None
    costo_orario: Optional[float] = None
    qualifica: Optional[str] = None
    foto_url: Optional[str] = None

    @field_validator("ruolo")
    @classmethod
    def ruolo_valido(cls, v: str) -> str:
        if v not in RUOLI_VALIDI:
            raise ValueError(f"Ruolo non valido: {v}. Valori ammessi: {', '.join(RUOLI_VALIDI)}")
        return v

class UtenteCreate(UtenteBase):
    password: str

    @field_validator("email")
    @classmethod
    def email_valida(cls, v: str) -> str:
        return normalizza_email(v)

    @field_validator("password")
    @classmethod
    def password_policy(cls, v: str) -> str:
        v = v.strip()  # spazi copiati per sbaglio prima/dopo
        if len(v) < 8:
            raise ValueError("La password deve essere di almeno 8 caratteri")
        if not any(c.isupper() for c in v):
            raise ValueError("La password deve contenere almeno una lettera maiuscola")
        if not any(c.isdigit() for c in v):
            raise ValueError("La password deve contenere almeno un numero")
        return v

class UtenteUpdate(BaseModel):
    nome: Optional[str] = None
    cognome: Optional[str] = None
    email: Optional[str] = None
    telefono: Optional[str] = None
    ruolo: Optional[str] = None
    attivo: Optional[bool] = None
    password: Optional[str] = None
    tipo_professione: Optional[str] = None
    qualifica: Optional[str] = None
    costo_orario: Optional[float] = None

    @field_validator("ruolo")
    @classmethod
    def ruolo_valido(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in RUOLI_VALIDI:
            raise ValueError(f"Ruolo non valido: {v}")
        return v

    @field_validator("email")
    @classmethod
    def email_valida(cls, v: Optional[str]) -> Optional[str]:
        return normalizza_email(v) if v else None

    @field_validator("password")
    @classmethod
    def password_senza_spazi(cls, v: Optional[str]) -> Optional[str]:
        return v.strip() if v is not None else v

class UtenteOut(UtenteBase):
    id: int
    attivo: bool
    lingua_preferita: str = "it"
    creato_il: datetime

    class Config:
        from_attributes = True


class UtenteProfiloUpdate(BaseModel):
    lingua_preferita: Optional[str] = None
    # dati che ognuno può aggiornare da "Il mio account"
    telefono: Optional[str] = None
    qualifica: Optional[str] = None

class LoginRequest(BaseModel):
    email: str
    password: str

class TokenResponse(BaseModel):
    access_token: str
    refresh_token: Optional[str] = None
    token_type: str = "bearer"
    utente: UtenteOut
