from sqlalchemy import Column, Integer, String, Boolean, DateTime, Enum, Float, JSON, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
import enum
from app.database import Base

class RuoloUtente(str, enum.Enum):
    admin = "admin"
    capo_cantiere = "capo_cantiere"                  # interno STEELEX — vede tutto
    capo_cantiere_sub = "capo_cantiere_sub"          # subappaltato — no economia
    direzione_lavori = "direzione_lavori"            # DL esterno — no economia
    architetto = "architetto"                        # solo lettura, no economia
    responsabile_sicurezza = "responsabile_sicurezza"  # solo lettura, no economia
    amministrazione = "amministrazione"              # lettura + scrittura, sempre presente
    artigiano = "artigiano"
    operativo = "operativo"                            # dipendente interno — solo rapportini
    fornitore = "fornitore"
    cliente = "cliente"

# Professioni disponibili per ruolo fornitore/artigiano
PROFESSIONI = [
    "Muratore", "Carpentiere in legno", "Carpentiere metallico",
    "Elettricista", "Idraulico / Termoidraulico", "Installatore serramenti",
    "Tinteggiatore / Decoratore", "Piastrellista", "Pavimentatore",
    "Saldatore", "Ponteggiatore", "Trasportatore", "Noleggio attrezzature",
    "Geometra", "Ingegnere / Architetto", "Altro",
]

class Utente(Base):
    __tablename__ = "utenti"

    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    cognome = Column(String, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    telefono = Column(String(30), nullable=True)
    password_hash = Column(String, nullable=False)
    ruolo = Column(Enum(RuoloUtente, native_enum=False), default=RuoloUtente.capo_cantiere)
    tipo_professione = Column(String, nullable=True)
    costo_orario = Column(Float, nullable=True)   # €/h — costo della manodopera di questo operatore
    attivo = Column(Boolean, default=True)
    lingua_preferita = Column(String(10), nullable=False, server_default="it")
    # Categorie di notifiche spente dall'utente (vedi app/categorie_notifiche.py) — vuoto = tutte attive
    notifiche_disattivate = Column(JSON, nullable=True)
    # Copia cifrata della password, leggibile solo dall'admin per i recuperi (app/password_visibile.py)
    password_cifrata = Column(Text, nullable=True)
    # Foto profilo (impostata dall'utente) e qualifica libera: nei contatti utili del cliente
    # si vede la qualifica se c'è, altrimenti l'etichetta del ruolo
    foto_url = Column(String(500), nullable=True)
    qualifica = Column(String(80), nullable=True)
    creato_il = Column(DateTime(timezone=True), server_default=func.now())
    aggiornato_il = Column(DateTime(timezone=True), onupdate=func.now())

    cantieri = relationship("Cantiere", back_populates="responsabile")
    diari = relationship("DiarioGiornaliero", back_populates="autore")
