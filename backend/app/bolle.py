"""Bolle e fatture dei fornitori lette dalla foto, RIGA PER RIGA (port FR).

Prima la foto dava un solo totale ("Materiali vari … € 666,88"): impossibile
sapere quanto è costata ogni cosa. Ora l'IA trascrive ogni riga così come è
stampata (codice, descrizione, quantità, unità, prezzo, sconto, importo) —
niente riassunti, niente prezzi inventati — e la classifica: materiale,
attrezzatura, servizio (trasporto, nolo) o altro.
Le righe vanno nella tabella righe_spesa: archivio prezzi dei materiali.
"""
import base64
import io
import json
import logging
import math
import os
import re

log = logging.getLogger(__name__)

_MODELLI = ("claude-sonnet-5-5", "claude-opus-5-5", "claude-sonnet-4-6")
MAX_PAGINE = 4
TIPI_RIGA = ("materiale", "attrezzatura", "servizio", "altro")

PROMPT = """Sei l'impiegata amministrativa di un'impresa edile (Light Steel Frame, cartongesso, cappotti, finiture).
Ti mando la foto di un documento di un fornitore: bolla di consegna (DDT), fattura o scontrino.

Trascrivi il documento ESATTAMENTE come è stampato. Regole:
- Una voce di "righe" per OGNI riga articolo del documento, nello stesso ordine. Non riassumere,
  non unire righe, non saltarne. Righe di solo testo (note, riferimenti ordine) NON sono articoli: saltale.
- codice, descrizione, unità di misura: copiati come stampati (descrizione completa).
- quantita, prezzo_unitario, importo: numeri come stampati. Se un valore NON è stampato o non si
  legge, metti null. NON calcolare e NON inventare prezzi (le bolle spesso non hanno prezzi: va bene null).
- prezzo_unitario e importo sono quelli della riga, IVA esclusa, dopo lo sconto se il documento lo applica.
- sconto: come stampato (es. "30+5", "10%"), altrimenti null.
- tipo della riga:
  "materiale" = si consuma nella lavorazione (lastre, profili, viti, stucco, nastro, pittura, rasante,
  rete, pannelli isolanti, tasselli, collanti…);
  "attrezzatura" = utensili e attrezzi che restano (punte, dischi, batterie, avvitatori, secchi,
  spatole, frattazzi, rulli, pennelli, scale…);
  "servizio" = trasporto, consegna, noleggio, smaltimento;
  "altro" = tutto il resto.
- Intestazione: tipo_documento (bolla | fattura | ricevuta | altro), numero_documento, data (YYYY-MM-DD),
  fornitore (chi vende, NON il destinatario), imponibile, iva_perc, totale: come stampati, null se assenti.
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "tipo_documento": {"type": ["string", "null"]},
        "numero_documento": {"type": ["string", "null"]},
        "data": {"type": ["string", "null"]},
        "fornitore": {"type": ["string", "null"]},
        "imponibile": {"type": ["number", "null"]},
        "iva_perc": {"type": ["number", "null"]},
        "totale": {"type": ["number", "null"]},
        "righe": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "codice": {"type": ["string", "null"]},
                    "descrizione": {"type": "string"},
                    "quantita": {"type": ["number", "null"]},
                    "um": {"type": ["string", "null"]},
                    "prezzo_unitario": {"type": ["number", "null"]},
                    "sconto": {"type": ["string", "null"]},
                    "importo": {"type": ["number", "null"]},
                    "tipo": {"type": "string", "enum": list(TIPI_RIGA)},
                },
                "required": ["codice", "descrizione", "quantita", "um", "prezzo_unitario", "sconto",
                             "importo", "tipo"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["tipo_documento", "numero_documento", "data", "fornitore", "imponibile", "iva_perc",
                 "totale", "righe"],
    "additionalProperties": False,
}


def _num(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x) if math.isfinite(float(x)) else None
    t = str(x).strip().replace("€", "").replace(" ", "")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def _jpeg(img) -> bytes:
    img = img.convert("RGB")
    img.thumbnail((2000, 2000))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85)
    return out.getvalue()


def immagini_documento(contenuto: bytes, ext: str) -> list:
    """File caricato → lista di (media_type, bytes) per l'IA. PDF: fino a
    MAX_PAGINE pagine; foto del telefono rimpicciolite (lato lungo 2000 px)."""
    ext = (ext or "").lower()
    from PIL import Image, ImageOps
    if ext == ".pdf":
        import fitz
        doc = fitz.open(stream=contenuto, filetype="pdf")
        pagine = []
        for i in range(min(len(doc), MAX_PAGINE)):
            pix = doc[i].get_pixmap(dpi=150)
            pagine.append(("image/jpeg", _jpeg(Image.open(io.BytesIO(pix.tobytes("png"))))))
        return pagine
    from app.storage import heic_in_jpg
    contenuto, ext = heic_in_jpg(contenuto, ext)
    try:
        return [("image/jpeg", _jpeg(ImageOps.exif_transpose(Image.open(io.BytesIO(contenuto)))))]
    except Exception:  # noqa: BLE001 — formato che Pillow non apre: si manda com'è
        tipi = {".png": "image/png", ".webp": "image/webp"}
        return [(tipi.get(ext, "image/jpeg"), contenuto)]


def _estrai_json(testo: str) -> dict:
    m = re.search(r"\{.*\}", testo or "", re.S)
    return json.loads(m.group(0) if m else testo)


def chiedi_ia(immagini: list) -> dict:
    """Legge il documento con l'IA. Solleva RuntimeError se nessun modello risponde."""
    from app.config import settings
    if not getattr(settings, "ANTHROPIC_API_KEY", None):
        raise RuntimeError("Lettura automatica non disponibile (chiave IA non impostata)")
    import anthropic
    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=180)
    contenuto = [{"type": "image", "source": {"type": "base64", "media_type": mt,
                                               "data": base64.standard_b64encode(b).decode()}}
                 for mt, b in immagini]
    contenuto.append({"type": "text", "text": PROMPT})
    ultimo = None
    for k, modello in enumerate(_MODELLI):
        opz = dict(model=modello, max_tokens=16000)
        if k < len(_MODELLI) - 1:
            opz["output_config"] = {"format": {"type": "json_schema", "schema": SCHEMA}}
        try:
            msg = client.messages.create(messages=[{"role": "user", "content": contenuto}], **opz)
            if getattr(msg, "stop_reason", None) == "refusal":
                ultimo = f"{modello}: rifiuto"
                continue
            return _estrai_json(next(b.text for b in msg.content if b.type == "text"))
        except Exception as e:  # noqa: BLE001 — modello sovraccarico/formato: si prova il successivo
            ultimo = e
            log.warning("Lettura bolla %s: %s", modello, e)
    raise RuntimeError(f"Lettura non riuscita: {ultimo}")


def normalizza(dati: dict) -> dict:
    """Pulisce la risposta dell'IA: numeri e totali. Non inventa nulla che non sia stampato."""
    righe = []
    for i, r in enumerate(dati.get("righe") or []):
        desc = str(r.get("descrizione") or "").strip()
        if not desc:
            continue
        q, pu, imp = _num(r.get("quantita")), _num(r.get("prezzo_unitario")), _num(r.get("importo"))
        tipo = r.get("tipo") if r.get("tipo") in TIPI_RIGA else "materiale"
        if pu is None and imp is not None and q:
            pu = round(imp / q, 4)
        if imp is None and pu is not None and q is not None:
            imp = round(pu * q, 2)
        righe.append({
            "ordine": i, "codice": (str(r.get("codice")).strip() or None) if r.get("codice") else None,
            "descrizione": desc[:500], "quantita": q, "um": (r.get("um") or None),
            "prezzo_unitario": pu, "sconto": (str(r.get("sconto")).strip() or None) if r.get("sconto") else None,
            "importo": imp, "tipo": tipo,
        })
    somma = round(sum(r["importo"] or 0 for r in righe), 2)
    imponibile = _num(dati.get("imponibile"))
    totale = _num(dati.get("totale"))
    iva = _num(dati.get("iva_perc"))
    if imponibile is None and totale is not None and iva is not None:
        imponibile = round(totale / (1 + iva / 100), 2)
    data = dati.get("data")
    if not (isinstance(data, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", data)):
        data = None
    tipo_doc = str(dati.get("tipo_documento") or "").lower() or None
    return {
        "tipo_documento": tipo_doc if tipo_doc in ("bolla", "fattura", "ricevuta", "altro") else ("altro" if tipo_doc else None),
        "numero_documento": (str(dati.get("numero_documento")).strip() or None) if dati.get("numero_documento") else None,
        "data": data,
        "fornitore": (str(dati.get("fornitore")).strip() or None) if dati.get("fornitore") else None,
        "imponibile": imponibile,
        "iva_perc": iva,
        "totale": totale,
        "righe": righe,
        "somma_righe": somma,
        "righe_senza_prezzo": sum(1 for r in righe if r["importo"] is None),
    }


def descrizione_breve(letto: dict) -> str:
    """Descrizione della spesa: le prime righe come sono scritte, non un riassunto."""
    descr = [r["descrizione"] for r in letto["righe"]]
    if not descr:
        return "Documento fornitore"
    testo = "; ".join(descr[:3])
    if len(descr) > 3:
        testo += f" e altre {len(descr) - 3} righe"
    return testo[:250]


def leggi(contenuto: bytes, nome_file: str, ia=None) -> dict:
    """File (foto/PDF) → documento normalizzato con le righe."""
    ext = os.path.splitext((nome_file or "").lower())[1] or ".jpg"
    return normalizza((ia or chiedi_ia)(immagini_documento(contenuto, ext)))


def importi_spesa(letto: dict) -> tuple:
    """(importo da registrare, imponibile). L'importo è il totale del documento
    (IVA compresa) quando è stampato; l'imponibile è a parte."""
    imponibile = letto["imponibile"]
    if imponibile is None and letto["somma_righe"]:
        imponibile = letto["somma_righe"]
    importo = letto["totale"]
    if importo is None:
        importo = imponibile or 0.0
    return round(importo or 0.0, 2), (round(imponibile, 2) if imponibile is not None else None)
