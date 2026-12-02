from sqlalchemy import Column, Integer, String, Float, Date, DateTime, Enum, ForeignKey, Text, Table, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
import enum
from app.database import Base

# Tabella associativa artigiani ↔ cantieri
cantiere_artigiani = Table(
    "cantiere_artigiani",
    Base.metadata,
    Column("cantiere_id", Integer, ForeignKey("cantieri.id", ondelete="CASCADE"), primary_key=True),
    Column("utente_id", Integer, ForeignKey("utenti.id", ondelete="CASCADE"), primary_key=True),
    # True = il cliente vede nome, telefono ed email di questo membro nei "Contatti utili"
    Column("contatto_cliente", Boolean, nullable=False, default=False, server_default="false"),
)

class StatoCantiere(str, enum.Enum):
    preventivo = "preventivo"
    in_corso = "in_corso"
    sospeso = "sospeso"
    completato = "completato"
    annullato = "annullato"

class Cantiere(Base):
    __tablename__ = "cantieri"

    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    cliente = Column(String, nullable=False)
    indirizzo = Column(String)
    citta = Column(String)
    provincia = Column(String(2))
    stato = Column(Enum(StatoCantiere, native_enum=False), default=StatoCantiere.preventivo)
    avanzamento = Column(Float, default=0.0)  # 0-100%
    data_inizio = Column(Date)
    data_fine_prevista = Column(Date)
    data_fine_reale = Column(Date)
    budget = Column(Float, default=0.0)
    margine_obiettivo = Column(Float, nullable=True)  # % di margine sul fatturato concordato col commerciale
    note = Column(Text)
    responsabile_id = Column(Integer, ForeignKey("utenti.id"))
    creato_il = Column(DateTime(timezone=True), server_default=func.now())
    aggiornato_il = Column(DateTime(timezone=True), onupdate=func.now())

    responsabile = relationship("Utente", back_populates="cantieri", foreign_keys=[responsabile_id])
    artigiani = relationship("Utente", secondary=cantiere_artigiani, backref="cantieri_assegnati")
    diari = relationship("DiarioGiornaliero", back_populates="cantiere", cascade="all, delete-orphan")
    documenti = relationship("Documento", back_populates="cantiere", cascade="all, delete-orphan")
    ordini = relationship("OrdineAcquisto", back_populates="cantiere", cascade="all, delete-orphan")
    fatture = relationship("FatturaFornitore", back_populates="cantiere", cascade="all, delete-orphan")
    sal = relationship("SAL", back_populates="cantiere", cascade="all, delete-orphan")
    preventivi = relationship("PreventivoCantiere", back_populates="cantiere", cascade="all, delete-orphan")
    bolle = relationship("BollaConsegna", back_populates="cantiere", cascade="all, delete-orphan")
    fasi = relationship("FaseLavoro", back_populates="cantiere", cascade="all, delete-orphan")
    spese = relationship("Spesa", back_populates="cantiere", cascade="all, delete-orphan")
