from sqlalchemy import Column, Integer, String, Text, Boolean, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.database import Base


class FotoCantiere(Base):
    """Galleria foto curata del cantiere — ordine e visibilità cliente gestiti dallo staff.
    Indipendente da diario/pin (che restano il registro giornaliero, non toccato).

    NB: importare questo modello SOLO con import locali dentro le funzioni dei
    router (mai a livello di modulo/main.py) — altrimenti Base.metadata.create_all()
    lo crea prima che ci arrivi la migrazione Alembic 0003, che fallisce trovandolo
    già esistente. Vedi commento in main.py sulla lista modelli congelata."""
    __tablename__ = "foto_cantiere"

    id = Column(Integer, primary_key=True, index=True)
    cantiere_id = Column(Integer, ForeignKey("cantieri.id"), nullable=False, index=True)
    url = Column(String, nullable=False)
    ordine = Column(Integer, default=0, nullable=False)
    visibile_cliente = Column(Boolean, default=False, nullable=False)
    nota = Column(Text)
    autore_id = Column(Integer, ForeignKey("utenti.id"))
    creato_il = Column(DateTime(timezone=True), server_default=func.now())

    autore = relationship("Utente")


class FotoCantiereEliminata(Base):
    """Foto tolta dal Tab Foto: il riallineamento automatico dai diari la salta,
    così non ricompare al ricaricamento (migrazione Alembic 0021).
    Stesse regole d'import locale di FotoCantiere."""
    __tablename__ = "foto_cantiere_eliminate"
    __table_args__ = (UniqueConstraint("cantiere_id", "url", name="uq_foto_eliminate_cantiere_url"),)

    id = Column(Integer, primary_key=True)
    cantiere_id = Column(Integer, ForeignKey("cantieri.id", ondelete="CASCADE"), nullable=False, index=True)
    url = Column(String, nullable=False)
    eliminata_il = Column(DateTime(timezone=True), server_default=func.now())


class StatoDiFatto(Base):
    """Foto e video dello stato di fatto caricati da admin/amministrazione/capo
    cantiere (sopralluogo): gli operatori li vedono nella scheda "Lavoro" del
    cantiere (migrazione 0028). Stesse regole d'import locale di FotoCantiere."""
    __tablename__ = "stato_di_fatto"

    id = Column(Integer, primary_key=True, index=True)
    cantiere_id = Column(Integer, ForeignKey("cantieri.id", ondelete="CASCADE"), nullable=False, index=True)
    url = Column(String, nullable=False)
    chiave = Column(String)                      # chiave R2 per poterlo cancellare
    tipo = Column(String(10), nullable=False, default="foto")   # foto | video
    nota = Column(Text)
    autore_id = Column(Integer, ForeignKey("utenti.id"))
    creato_il = Column(DateTime(timezone=True), server_default=func.now())

    autore = relationship("Utente")
