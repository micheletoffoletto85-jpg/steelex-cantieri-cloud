from datetime import date, timedelta
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel

from app.database import get_db
from app.models.assegnazione import AssegnazioneOperatore, ORA_INIZIO_STANDARD, ora_effettiva
from app.models.artigiano import Artigiano
from app.models.cantiere import Cantiere
from app.models.utente import Utente
from app.auth import get_current_user

router = APIRouter(prefix="/assegnazioni", tags=["Assegnazioni"])

RUOLI_ADMIN = {"admin", "capo_cantiere", "capo_cantiere_sub", "amministrazione", "direzione_lavori"}
RUOLI_OPERATIVI = {"artigiano", "capo_cantiere", "capo_cantiere_sub"}
# Ruoli ufficio: non lavorano in cantiere ma vanno comunque nel Gantt per segnare
# ferie / permessi / corsi (prima non comparivano e non era possibile registrarle)
RUOLI_UFFICIO = {"admin", "amministrazione"}

# Programmazione libera: attività fuori cantiere
TIPI_ASSEGNAZIONE = {"cantiere", "ferie", "corso", "permesso", "altro"}


def _dict(a: AssegnazioneOperatore) -> dict:
    if a.artigiano_id:
        nome = f"{a.artigiano.nome} {a.artigiano.cognome}" if a.artigiano else None
    elif a.utente_id:
        nome = f"{a.utente.nome} {a.utente.cognome}" if a.utente else None
    else:
        nome = None
    return {
        "id": a.id,
        "artigiano_id": a.artigiano_id,
        "utente_id": a.utente_id,
        "nome": nome,
        "data": a.data.isoformat() if a.data else None,
        "turno": a.turno,
        "tipo": a.tipo or "cantiere",
        "cantiere_id": a.cantiere_id,
        "cantiere_nome": a.cantiere.nome if a.cantiere else None,
        "lavorazione": a.lavorazione,
        "note": a.note,
        "ora_inizio": a.ora_inizio,
        "ora_effettiva": ora_effettiva(a),
    }


@router.get("/operatori")
def lista_operatori(
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    """Lista unificata: artigiani attivi + utenti operativi interni."""
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)

    artigiani = (
        db.query(Artigiano)
        .filter(Artigiano.attivo == True)
        .order_by(Artigiano.cognome, Artigiano.nome)
        .all()
    )
    # ID utenti già presenti in rubrica artigiani → non duplicare
    utenti_in_rubrica = {a.utente_id for a in artigiani if a.utente_id}
    utenti_op = (
        db.query(Utente)
        .filter(
            Utente.ruolo.in_(list(RUOLI_OPERATIVI)),
            Utente.attivo == True,
            ~Utente.id.in_(utenti_in_rubrica) if utenti_in_rubrica else True,
        )
        .order_by(Utente.cognome, Utente.nome)
        .all()
    )
    utenti_ufficio = (
        db.query(Utente)
        .filter(
            Utente.ruolo.in_(list(RUOLI_UFFICIO)),
            Utente.attivo == True,
            ~Utente.id.in_(utenti_in_rubrica) if utenti_in_rubrica else True,
        )
        .order_by(Utente.cognome, Utente.nome)
        .all()
    )

    result = []
    for a in artigiani:
        result.append({
            "tipo": "artigiano",
            "id": a.id,
            "nome": f"{a.nome} {a.cognome}",
            "azienda": a.azienda,
            "categoria": a.categoria,
        })
    for u in utenti_op:
        result.append({
            "tipo": "utente",
            "id": u.id,
            "nome": f"{u.nome} {u.cognome}",
            "azienda": None,
            "categoria": u.ruolo.replace("_", " "),
        })
    for u in utenti_ufficio:
        # stesso tipo "utente" degli operativi interni (così assMap/payload/impegnati
        # funzionano senza casi speciali) — la categoria li distingue in UI
        result.append({
            "tipo": "utente",
            "id": u.id,
            "nome": f"{u.nome} {u.cognome}",
            "azienda": None,
            "categoria": u.ruolo.replace("_", " "),
        })
    return result


@router.get("")
def lista_assegnazioni(
    anno: Optional[int] = None,
    mese: Optional[int] = None,
    data_inizio: Optional[date] = None,
    data_fine: Optional[date] = None,
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    if data_inizio and data_fine:
        primo, ultimo = data_inizio, data_fine
    elif anno and mese:
        from calendar import monthrange
        primo = date(anno, mese, 1)
        ultimo = date(anno, mese, monthrange(anno, mese)[1])
    else:
        raise HTTPException(422, "Specificare anno+mese oppure data_inizio+data_fine")
    rows = (
        db.query(AssegnazioneOperatore)
        .filter(AssegnazioneOperatore.data >= primo, AssegnazioneOperatore.data <= ultimo)
        .all()
    )
    return [_dict(r) for r in rows]


class AssegnazioneBody(BaseModel):
    artigiano_id: Optional[int] = None
    utente_id: Optional[int] = None
    data: date
    turno: str
    tipo: Optional[str] = "cantiere"
    cantiere_id: Optional[int] = None
    lavorazione: Optional[str] = None
    note: Optional[str] = None
    # "HH:MM"; vuoto/null = orario standard. Se il campo non viene mandato resta com'è
    ora_inizio: Optional[str] = None


def _norm_ora(v: Optional[str]) -> Optional[str]:
    """'7.30' / '7:30' / '07:30' -> '07:30'; vuoto o uguale allo standard -> None."""
    if v is None or not str(v).strip():
        return None
    t = str(v).strip().replace(".", ":")
    try:
        h, m = t.split(":") if ":" in t else (t, "0")
        h, m = int(h), int(m)
    except ValueError:
        raise HTTPException(422, "Orario non valido (es. 07:30)")
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise HTTPException(422, "Orario non valido (es. 07:30)")
    ora = f"{h:02d}:{m:02d}"
    return None if ora == ORA_INIZIO_STANDARD else ora


def _applica(db: Session, body: AssegnazioneBody, user: Utente) -> dict:
    """Upsert di una singola cella (operatore, data, turno) — senza commit.
    Una cella "vuota" (tipo cantiere senza cantiere/lavorazione/note) viene cancellata."""
    if body.turno not in ("M", "P"):
        raise HTTPException(422, "turno deve essere 'M' o 'P'")
    if not body.artigiano_id and not body.utente_id:
        raise HTTPException(422, "artigiano_id o utente_id obbligatorio")
    tipo = body.tipo or "cantiere"
    if tipo not in TIPI_ASSEGNAZIONE:
        raise HTTPException(422, f"tipo deve essere uno di: {', '.join(sorted(TIPI_ASSEGNAZIONE))}")

    q = db.query(AssegnazioneOperatore).filter(
        AssegnazioneOperatore.data == body.data,
        AssegnazioneOperatore.turno == body.turno,
    )
    if body.artigiano_id:
        q = q.filter(AssegnazioneOperatore.artigiano_id == body.artigiano_id)
    else:
        q = q.filter(AssegnazioneOperatore.utente_id == body.utente_id)

    existing = q.first()
    manda_ora = "ora_inizio" in body.model_fields_set
    nuova_ora = _norm_ora(body.ora_inizio) if manda_ora else (existing.ora_inizio if existing else None)
    ora_prima = existing.ora_inizio if existing else None

    # Una cella "vuota" è tipo cantiere senza cantiere né lavorazione né note;
    # le attività libere (ferie, corso...) restano valide anche senza cantiere
    vuota = tipo == "cantiere" and body.cantiere_id is None and body.lavorazione is None and body.note is None

    if existing:
        if vuota:
            db.delete(existing)
            return {"deleted": True}
        existing.tipo = tipo
        existing.cantiere_id = body.cantiere_id if tipo == "cantiere" else None
        existing.lavorazione = body.lavorazione
        existing.note = body.note
        existing.ora_inizio = nuova_ora
        # Orario cambiato su un turno già programmato → l'operatore va avvisato
        if manda_ora and nuova_ora != ora_prima and ora_effettiva(existing):
            return {"row": existing, "cambio_ora": True}
        return {"row": existing}
    if vuota:
        return {"noop": True}
    row = AssegnazioneOperatore(
        artigiano_id=body.artigiano_id,
        utente_id=body.utente_id,
        data=body.data,
        turno=body.turno,
        tipo=tipo,
        cantiere_id=body.cantiere_id if tipo == "cantiere" else None,
        lavorazione=body.lavorazione,
        note=body.note,
        ora_inizio=nuova_ora,
        creato_da=user.id,
    )
    db.add(row)
    # Turno nuovo con orario diverso dallo standard: anche questo va comunicato
    if nuova_ora and ora_effettiva(row):
        return {"row": row, "cambio_ora": True}
    return {"row": row}


def avvisa_cambi_orario(db: Session, cambi: list) -> int:
    """Una notifica per operatore con i nuovi orari di inizio (solo da oggi in avanti)."""
    oggi = date.today()
    cambi = [r for r in cambi if r.data >= oggi]
    if not cambi:
        return 0
    link = {a.id: a.utente_id for a in db.query(Artigiano)
            .filter(Artigiano.id.in_({r.artigiano_id for r in cambi if r.artigiano_id} or {0})).all()}
    per_utente = {}
    for r in cambi:
        uid = r.utente_id or link.get(r.artigiano_id)
        if uid:
            per_utente.setdefault(uid, {})[(r.data, r.turno)] = r
    from app.routers.notifiche import invia_notifica
    for uid, turni in per_utente.items():
        righe = []
        for (d, t), r in sorted(turni.items()):
            giorno = f"{GIORNI_LABEL[d.isoweekday() - 1]} {d.strftime('%d/%m')}"
            dove = f" · {r.cantiere.nome}" if r.cantiere else ""
            quando = "" if t == "M" else " (pomeriggio)"
            righe.append(f"{giorno}{quando}: inizio alle {ora_effettiva(r)}{dove}")
        invia_notifica(db, [uid], "⏰ Cambio orario", "\n".join(righe), "/")
    return len(per_utente)


@router.put("")
def upsert_assegnazione(
    body: AssegnazioneBody,
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    esito = _applica(db, body, user)
    db.commit()
    if "row" in esito:
        db.refresh(esito["row"])
        if esito.get("cambio_ora"):
            avvisa_cambi_orario(db, [esito["row"]])
        return _dict(esito["row"])
    return esito


class BulkBody(BaseModel):
    celle: List[AssegnazioneBody]


@router.put("/bulk")
def upsert_bulk(
    body: BulkBody,
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    """Salva più celle in una sola transazione (selezione multipla dal Gantt):
    o passano tutte o nessuna, e un solo avviso di cambio orario per operatore."""
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    if not body.celle:
        return {"salvate": 0, "rimosse": 0, "avvisati_orario": 0}
    if len(body.celle) > 2000:
        raise HTTPException(422, "Troppe celle in una sola operazione")
    # Una cella ripetuta nella stessa richiesta violerebbe l'indice univoco: tengo l'ultima
    uniche = {}
    for c in body.celle:
        uniche[(c.artigiano_id, c.utente_id, c.data, c.turno)] = c
    salvate = rimosse = 0
    cambi = []
    try:
        for c in uniche.values():
            esito = _applica(db, c, user)
            db.flush()
            if esito.get("cambio_ora"):
                cambi.append(esito["row"])
            if "row" in esito:
                salvate += 1
            elif esito.get("deleted"):
                rimosse += 1
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    avvisati = avvisa_cambi_orario(db, cambi)
    return {"salvate": salvate, "rimosse": rimosse, "avvisati_orario": avvisati}


GIORNI_LABEL = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]
TIPI_LIBERI_LABEL = {"ferie": "Ferie", "corso": "Corso", "permesso": "Permesso", "altro": "Fuori cantiere"}


class PubblicaBody(BaseModel):
    anno: int
    settimana: int


@router.post("/pubblica-settimana")
def pubblica_settimana(
    body: PubblicaBody,
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    """Notifica a ogni operatore il suo programma della settimana, letto dal Gantt.

    Gli artigiani della rubrica senza account collegato non possono ricevere
    notifiche: il loro numero è riportato in `senza_account`.
    """
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    try:
        lunedi = date.fromisocalendar(body.anno, body.settimana, 1)
    except ValueError:
        raise HTTPException(422, "Settimana non valida")

    rows = (
        db.query(AssegnazioneOperatore)
        .filter(
            AssegnazioneOperatore.data >= lunedi,
            AssegnazioneOperatore.data <= lunedi + timedelta(days=6),
        )
        .all()
    )
    if not rows:
        raise HTTPException(404, "Nessuna assegnazione in questa settimana")

    # Risolve l'account utente di ogni assegnazione (diretto o via rubrica artigiani)
    artigiano_ids = {r.artigiano_id for r in rows if r.artigiano_id}
    link_utente = {}
    if artigiano_ids:
        for a in db.query(Artigiano).filter(Artigiano.id.in_(artigiano_ids)).all():
            if a.utente_id:
                link_utente[a.id] = a.utente_id

    per_utente = {}      # uid -> {data -> {turno -> testo}}
    senza_account = set()
    for r in rows:
        uid = r.utente_id or link_utente.get(r.artigiano_id)
        if not uid:
            if r.artigiano_id:
                senza_account.add(r.artigiano_id)
            continue
        dove = r.cantiere.nome if r.cantiere else TIPI_LIBERI_LABEL.get(r.tipo or "cantiere", "—")
        testo = dove + (f" ({r.lavorazione})" if r.lavorazione else "")
        ora = ora_effettiva(r)
        if ora:
            testo += f" ore {ora}"
        per_utente.setdefault(uid, {}).setdefault(r.data, {})[r.turno] = testo

    from app.routers.notifiche import invia_notifica
    notificati = 0
    for uid, giorni in per_utente.items():
        righe = []
        for d in sorted(giorni):
            turni = giorni[d]
            label = GIORNI_LABEL[d.isoweekday() - 1]
            if "M" in turni and "P" in turni and turni["M"] != turni["P"]:
                righe.append(f"{label}: M {turni['M']} · P {turni['P']}")
            else:
                righe.append(f"{label}: {turni.get('M') or turni.get('P')}")
        corpo = f"Settimana {body.settimana}:\n" + "\n".join(righe)
        invia_notifica(db, [uid], "📅 Programma settimana", corpo, "/")
        notificati += 1

    return {"ok": True, "notificati": notificati, "senza_account": len(senza_account)}


@router.delete("/{ass_id}")
def elimina_assegnazione(
    ass_id: int,
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    row = db.query(AssegnazioneOperatore).filter(AssegnazioneOperatore.id == ass_id).first()
    if not row:
        raise HTTPException(404)
    db.delete(row)
    db.commit()
    return {"ok": True}
