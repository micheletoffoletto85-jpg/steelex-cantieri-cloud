"""Ore del rapportino divise per lavorazione (voci del computo del cantiere).

Le ore registrate dicono QUANTO si è lavorato, non SU COSA: nelle giornate miste
(es. "rasatura a calce e pittura") l'incidenza di una lavorazione era solo una
stima. Dopo l'invio del rapportino l'operatore vede le voci del computo con le
ore già proposte dall'IA e le conferma o corregge: così le ore per voce sono
dichiarate da chi ha lavorato (incidenza vera di ogni lavorazione).

Chiavi delle voci:
  "c<n>"   n-esima voce del computo di Economia
  "altro"  allestimento, pulizia, carico/scarico, trasporti, lavori extra
"""
import json
import logging
import re

log = logging.getLogger(__name__)

ALTRO = {"chiave": "altro", "titolo": "Altro: allestimento, pulizia, carico/scarico, extra",
         "descrizione": "lavoro non riconducibile a una voce", "q": 0.0, "um": ""}


def _num(x):
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def voci_cantiere(db, cantiere_id) -> list:
    """Voci del computo su cui si può lavorare: [{chiave, titolo, descrizione, q, um}]."""
    if not cantiere_id:
        return []
    from app.routers.economico import _computo_base
    voci = []
    prev = _computo_base(db, cantiere_id)
    for i, v in enumerate((prev.voci if prev else None) or []):
        desc = str(v.get("descrizione") or "").strip()
        if not desc or desc.startswith("⚠"):
            continue
        voci.append({"chiave": f"c{i}", "descrizione": desc,
                     "q": _num(v.get("qt") or v.get("quantita")), "um": v.get("um") or ""})
    tutte = [v["descrizione"] for v in voci]
    for v in voci:
        v["titolo"] = titolo_breve(v["descrizione"], tutte)
    return voci


LUNGHEZZA_TITOLO = 150


def _pezzi(descrizione: str) -> list:
    """Prima frase della voce spezzata nelle sue parti (virgola+spazio, non i decimali)."""
    t = re.sub(r"\s+", " ", str(descrizione or "")).strip()
    frase = re.split(r";|\.\s|:\s", t)[0].strip(" .,;")
    return [p.strip() for p in re.split(r",\s", frase) if p.strip()]


def _accorcia(t: str, n: int) -> str:
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0].rstrip(",;") + "…"


def titolo_breve(descrizione: str, altre: list | None = None) -> str:
    """Cosa si fa, in breve: la prima parte della voce (+ la parte che la
    distingue da un'altra voce che comincia allo stesso modo)."""
    pezzi = _pezzi(descrizione)
    if not pezzi:
        return ""
    titolo = pezzi[0]
    altre_pezzi = [_pezzi(a) for a in (altre or []) if a and a != descrizione]
    if any(a and a[0].lower() == titolo.lower() for a in altre_pezzi):
        comuni = {x.lower() for a in altre_pezzi for x in a}
        diverso = next((p for p in pezzi[1:] if p.lower() not in comuni), None)
        if diverso:
            return _accorcia(_accorcia(titolo, 45) + " — " + diverso, LUNGHEZZA_TITOLO)
    return _accorcia(titolo, LUNGHEZZA_TITOLO)


_MODELLI = ("claude-sonnet-5-5", "claude-opus-5-5", "claude-sonnet-4-6")

PROMPT = """Sei il capocantiere di un'impresa edile (strutture LSF, cartongesso, pitture, cappotti).
Ti do le VOCI del computo di un cantiere e il RAPPORTINO giornaliero di un operatore.
Ripartisci le ore del rapportino sulle voci a cui si riferiscono le lavorazioni svolte.
- "quota" = frazione delle ore; le quote sommano a 1.
- Usa "altro" per lavoro non riconducibile a una voce: allestimento, pulizia,
  carico/scarico, trasporti, attese, lavori extra.
- Più frasi possono riferirsi alla stessa voce (es. "orditura", "lastre", "stuccatura").
Rispondi SOLO con JSON: {{"quote": [{{"voce": "<codice>", "quota": <numero>}}]}}

VOCI:
{voci}
- altro: lavoro non riconducibile a una voce

RAPPORTINO: {ore:g} h · lavorazioni: {lavorazioni} · note: {descrizione}
"""


def chiedi_ia(voci: list, r: dict) -> dict:
    """{chiave: quota} per un rapportino. Solleva se l'IA non risponde."""
    from app.config import settings
    if not getattr(settings, "ANTHROPIC_API_KEY", None):
        raise RuntimeError("ANTHROPIC_API_KEY non impostata")
    import anthropic
    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=60)
    prompt = PROMPT.format(
        voci="\n".join(f"- {v['chiave']}: {v['descrizione'][:300]} — {v['q']:g} {v['um']}" for v in voci),
        ore=r["ore"], lavorazioni="; ".join(r["lavorazioni"]) or "—", descrizione=r["descrizione"] or "—")
    validi = {v["chiave"] for v in voci} | {"altro"}
    ultimo = None
    for modello in _MODELLI:
        try:
            msg = client.messages.create(model=modello, max_tokens=2000,
                                         messages=[{"role": "user", "content": prompt}])
            testo = next(b.text for b in msg.content if b.type == "text")
            m = re.search(r"\{.*\}", testo, re.S)
            letto = json.loads(m.group(0) if m else testo)
            quote = {}
            for q in letto.get("quote") or []:
                k = str(q.get("voce"))
                if k in validi and float(q.get("quota") or 0) > 0:
                    quote[k] = quote.get(k, 0.0) + float(q["quota"])
            tot = sum(quote.values())
            return {k: v / tot for k, v in quote.items()} if tot > 0 else {}
        except Exception as e:  # noqa: BLE001 — modello sovraccarico/formato: si prova il successivo
            ultimo = e
            log.warning("Ore per lavorazione %s: %s", modello, e)
    raise RuntimeError(f"IA non disponibile: {ultimo}")


def arrotonda_a_mezzore(quote: dict, ore: float) -> dict:
    """{chiave: quota} → {chiave: ore} a mezz'ore, che sommano esattamente a `ore`."""
    if not quote or ore <= 0:
        return {}
    mezze_tot = round(ore * 2)
    grezze = {k: q * ore * 2 for k, q in quote.items() if q > 0}
    intere = {k: int(x) for k, x in grezze.items()}
    resto = mezze_tot - sum(intere.values())
    for k in sorted(grezze, key=lambda k: grezze[k] - intere[k], reverse=True)[:max(resto, 0)]:
        intere[k] += 1
    out = {k: n / 2 for k, n in intere.items() if n > 0}
    # ore non a mezz'ora (es. 7,75): la differenza va sulla voce più grande
    diff = round(ore - sum(out.values()), 2)
    if diff and out:
        k = max(out, key=out.get)
        out[k] = round(out[k] + diff, 2)
    return out


def proponi(r, voci: list, ia=None) -> dict:
    """Proposta dell'IA {chiave: ore} per un rapportino. {} se l'IA non risponde."""
    ore = _num(r.ore_lavorate)
    if ore <= 0 or not voci:
        return {}
    if len(voci) == 1:
        return {voci[0]["chiave"]: ore}
    ia = ia or chiedi_ia
    rap = {"ore": ore, "lavorazioni": [str(x) for x in (r.lavorazioni or [])],
           "descrizione": (r.descrizione_lavori or r.testo_italiano or "")[:600]}
    try:
        quote = ia(voci, rap)
    except Exception as e:  # noqa: BLE001 — senza IA l'operatore divide a mano
        log.warning("Proposta ore per lavorazione, rapportino %s: %s", r.id, e)
        return {}
    return arrotonda_a_mezzore(quote or {}, ore)


def valide(r) -> list:
    """Righe confermate ancora valide per il cantiere attuale del rapportino ([] se no)."""
    d = r.ore_voci or {}
    if not d.get("confermate") or not r.cantiere_id or d.get("cantiere_id") != r.cantiere_id:
        return []
    return [x for x in d.get("righe") or [] if _num(x.get("ore")) > 0]


def stato(db, r, ia=None, salva=True) -> dict:
    """Quello che vede l'operatore: voci, ore assegnate, se già confermate."""
    voci = voci_cantiere(db, r.cantiere_id) if not r.multi_cantiere else []
    if not voci:
        return {"voci": [], "righe": [], "ore_totali": r.ore_lavorate, "confermate": False}
    d = r.ore_voci or {}
    stessa = d.get("cantiere_id") == r.cantiere_id
    chiavi = {v["chiave"] for v in voci} | {"altro"}
    if stessa and d.get("righe") is not None:
        righe = {x["chiave"]: _num(x.get("ore")) for x in d["righe"] if x.get("chiave") in chiavi}
        confermate = bool(d.get("confermate"))
    else:
        righe = proponi(r, voci, ia=ia)
        confermate = False
        if salva:
            r.ore_voci = {"cantiere_id": r.cantiere_id, "confermate": False, "da": "IA",
                          "righe": [{"chiave": k, "ore": o} for k, o in righe.items()]}
            db.commit()
    return {"voci": voci + [ALTRO], "righe": [{"chiave": k, "ore": o} for k, o in righe.items()],
            "ore_totali": r.ore_lavorate, "confermate": confermate,
            "da": d.get("da") if stessa else "IA"}


def salva(db, r, righe: list, chi: str) -> dict:
    """Conferma la divisione. Le ore devono sommare alle ore lavorate del rapportino."""
    voci = voci_cantiere(db, r.cantiere_id)
    titoli = {v["chiave"]: v["titolo"] for v in voci} | {"altro": ALTRO["titolo"]}
    pulite = {}
    for x in righe:
        k, o = str(x.get("chiave")), _num(x.get("ore"))
        if k not in titoli:
            raise ValueError("Voce non trovata nel computo del cantiere: ricarica la pagina")
        if o < 0:
            raise ValueError("Le ore non possono essere negative")
        if o > 0:
            pulite[k] = pulite.get(k, 0.0) + o
    tot = round(sum(pulite.values()), 2)
    if tot <= 0:
        raise ValueError("Assegna le ore ad almeno una lavorazione")
    ore = _num(r.ore_lavorate)
    if ore > 0 and abs(tot - ore) > 0.01:
        raise ValueError(f"Le ore assegnate ({tot:g}) devono essere uguali alle ore lavorate ({ore:g})")
    r.ore_voci = {"cantiere_id": r.cantiere_id, "confermate": True, "da": chi,
                  "righe": [{"chiave": k, "titolo": titoli[k], "ore": o} for k, o in pulite.items()]}
    db.commit()
    return stato(db, r, salva=False)
