"""Pagina "Lavoro" del cantiere per gli operatori: cosa c'è da fare, chiaro (port FR).

Una sola chiamata con tutto quello che serve in cantiere:
- i miei prossimi turni su questo cantiere (dal Gantt Operatori);
- la lista delle lavorazioni da compiere: le voci del preventivo accettato COSÌ
  COME SONO SCRITTE (titolo breve + testo completo), senza prezzi — più i lavori
  extra accettati. Nessuna riscrittura dell'IA: niente interpretazioni.
Posizione e meteo li mostra il frontend (MeteoMappa) dall'indirizzo del cantiere.
"""
import re
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models.utente import Utente

router = APIRouter(prefix="/cantieri", tags=["Lavoro operatore"])

GIORNI_AVANTI = 14
LUNGHEZZA_TITOLO = 150
# "1 fornitura"/"1 a corpo" non dice nulla all'operatore: solo le misure vere
MISURE = {"mq", "m2", "ml", "m", "mc", "kg", "nr", "n", "pz", "cad", "h", "ore"}


def titolo_breve(descrizione: str) -> str:
    """Cosa fare, in breve: la prima frase della voce, accorciata. Il testo completo resta."""
    t = re.sub(r"\s+", " ", str(descrizione or "")).strip()
    frase = re.split(r";|\.\s|:\s", t)[0].strip(" .,;")
    return frase if len(frase) <= LUNGHEZZA_TITOLO else frase[:LUNGHEZZA_TITOLO].rsplit(" ", 1)[0].rstrip(",;") + "…"


def _num(x) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def _miei_turni(db: Session, cantiere_id: int, user: Utente) -> list:
    from app.models.artigiano import Artigiano
    from app.models.assegnazione import AssegnazioneOperatore
    oggi = date.today()
    condizioni = [AssegnazioneOperatore.utente_id == user.id]
    art_ids = [a.id for a in db.query(Artigiano).filter(Artigiano.utente_id == user.id).all()]
    if art_ids:
        condizioni.append(AssegnazioneOperatore.artigiano_id.in_(art_ids))
    righe = (db.query(AssegnazioneOperatore)
             .filter(AssegnazioneOperatore.cantiere_id == cantiere_id,
                     AssegnazioneOperatore.data >= oggi,
                     AssegnazioneOperatore.data <= oggi + timedelta(days=GIORNI_AVANTI),
                     or_(*condizioni))
             .order_by(AssegnazioneOperatore.data, AssegnazioneOperatore.turno).all())
    per_giorno = {}
    for a in righe:
        g = per_giorno.setdefault(a.data, {"data": a.data.isoformat(), "turni": []})
        g["turni"].append({"turno": a.turno, "cosa": a.lavorazione, "note": a.note})
    return list(per_giorno.values())


def _voci(p, extra: bool) -> list:
    out = []
    for v in p.voci or []:
        desc = str(v.get("descrizione") or "").strip()
        if not desc or desc.startswith("⚠") or v.get("opzionale"):
            continue
        q = _num(v.get("qt") or v.get("quantita"))
        um = str(v.get("um") or "").strip()
        misura = um.lower().rstrip(".") in MISURE
        d = {"titolo": titolo_breve(desc), "descrizione": desc,
             "quantita": round(q, 2) if (q and misura) else None, "um": um if misura else None}
        if extra:
            d["riferimento"] = p.numero
        out.append(d)
    return out


def _lavorazioni(db: Session, cantiere_id: int) -> dict:
    from app.models.economico import PreventivoCantiere
    prev = (db.query(PreventivoCantiere)
            .filter(PreventivoCantiere.cantiere_id == cantiere_id, PreventivoCantiere.stato == "accettato")
            .order_by(PreventivoCantiere.creato_il).all())
    base = [p for p in prev if (p.tipo or "base") != "extra"]
    extra = [p for p in prev if p.tipo == "extra"]
    return {"voci": [v for p in base for v in _voci(p, False)],
            "extra": [v for p in extra for v in _voci(p, True)],
            "fonte": "preventivo accettato" if base else None}


def _stato_di_fatto(db, cantiere_id: int) -> list:
    from app.routers.stato_di_fatto import elenco
    try:
        return elenco(db, cantiere_id)
    except Exception:  # noqa: BLE001 — la pagina deve aprirsi comunque
        import logging
        logging.getLogger(__name__).exception("Stato di fatto, cantiere %s", cantiere_id)
        return []


@router.get("/{cantiere_id}/lavoro")
def lavoro_cantiere(cantiere_id: int, db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    from app.models.cantiere import Cantiere
    from app.routers.cantieri import _check_accesso
    from app.routers.bolle import RUOLI_ECONOMIA, RUOLI_OPERATORI, ruolo
    c = db.query(Cantiere).filter(Cantiere.id == cantiere_id).first()
    if not c:
        raise HTTPException(404, "Cantiere non trovato")
    _check_accesso(c, user)
    if ruolo(user) in ("cliente", "fornitore"):
        raise HTTPException(403, "Sezione non disponibile")
    return {
        "cantiere": {"id": c.id, "nome": c.nome, "cliente": c.cliente, "indirizzo": c.indirizzo,
                     "citta": c.citta, "provincia": c.provincia, "stato": getattr(c.stato, "value", c.stato)},
        "miei_turni": _miei_turni(db, cantiere_id, user),
        "lavorazioni": _lavorazioni(db, cantiere_id),
        # foto e video del sopralluogo (admin/amministrazione/capo cantiere)
        "stato_di_fatto": _stato_di_fatto(db, cantiere_id),
        "puo_caricare_bolle": ruolo(user) in RUOLI_ECONOMIA | RUOLI_OPERATORI,
    }
