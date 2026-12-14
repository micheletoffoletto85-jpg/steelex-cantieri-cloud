import os, re, tempfile, unicodedata, json as _json, logging
logger = logging.getLogger(__name__)
from datetime import datetime, date as date_today
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from sqlalchemy.orm import Session
from pydantic import BaseModel

from app.database import get_db
from app.models.rapportino import RapportinoOperativo
from app.models.utente import Utente, RuoloUtente
from app.models.cantiere import Cantiere
from app.models.diario import DiarioGiornaliero, OreExtra
from app.models.ore_lavorate import OreLavorate
from app.auth import get_current_user
from app.config import settings
from app.storage import salva_file
from app.routers.notifiche import notifica_cantiere

router = APIRouter(prefix="/rapportini", tags=["Rapportini Operativi"])

_MIME_EXT_AUDIO = {
    "audio/webm": ".webm", "audio/mp4": ".mp4", "audio/m4a": ".m4a", "audio/x-m4a": ".m4a",
    "audio/ogg": ".ogg", "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/mpeg": ".mp3",
}


def _suffix_audio(upload_file) -> str:
    """Estensione per il file temporaneo: preferisce quella derivata dal content_type
    reale (impostato dal browser sul Blob registrato) quando riconosciuto — il filename
    lo etichetta a volte con un'estensione sbagliata (es. mobile che tagga sempre .webm
    anche col codec di fallback del browser), il che mandava in errore Whisper con
    'formato non supportato'. Il filename resta come fallback per content_type ignoti."""
    ct_suffix = _MIME_EXT_AUDIO.get((upload_file.content_type or "").split(";")[0].strip())
    if ct_suffix:
        return ct_suffix
    return os.path.splitext(upload_file.filename or "")[1] or ".webm"

RUOLI_OPERATIVO = {RuoloUtente.artigiano}
RUOLI_ADMIN     = {RuoloUtente.admin, RuoloUtente.capo_cantiere, RuoloUtente.amministrazione}

# ── Estrazione IA in pipeline a 2 fasi ─────────────────────────────────────────
# Fase 1 (_segmenta_giornata): spezza la giornata in BLOCCHI (per luogo / intervallo di
#   tempo / gruppo di attività) e legge la DURATA di ogni blocco — la durata è quasi
#   sempre scritta nel blocco stesso ("(8 ore e 30 minuti)", "8:00 - 17:30").
# Fase 2 (_estrai_campi): per OGNI blocco, estrae i dettagli (lavorazioni, materiali,
#   criticità, extra, riassunto) — non tronca mai il contenuto. I colleghi NON si
#   estraggono più: ogni operatore fa il proprio rapportino (niente ore doppie).
# Fase 3 (_verifica_ore): sanity check finale sulle ore di lavoro.
# _estrai_dati orchestra le 3 fasi e ricompone la struttura legacy attesa dal resto
# del codice (campi primari = 1° blocco, altri_cantieri = 2°…N°).

def _claude():
    import anthropic
    return anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)


def _json_da_risposta(raw: str):
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return _json.loads(raw)


PROMPT_SEGMENTA = """Ricevi il racconto della giornata di un operaio edile. Dividilo in BLOCCHI
di lavoro e, per ogni blocco, leggi quanto è durato. Rispondi SOLO con il JSON.

{{
  "data_lavoro": "data YYYY-MM-DD se il testo la indica, altrimenti null",
  "blocchi": [
    {{"luogo": "dove si è svolto questo blocco: nome del cantiere se c'è, altrimenti
        'ufficio' / 'sede' / 'magazzino' / 'officina' / 'corso' / 'trasferta'. null se non si capisce",
      "ore": durata del LAVORO in questo blocco (numero decimale) oppure null,
      "testo": "la parte di racconto di QUESTO blocco, riscritta perché si legga da sola.
        Insieme i testi dei blocchi coprono tutto il racconto, senza perdere né duplicare frasi."}}
  ]
}}

Come si apre un blocco nuovo:
- cambia il LUOGO (un altro cantiere, l'ufficio, il magazzino, un corso), OPPURE
- il racconto è scandito da fasce orarie / durate diverse (titoli tipo "7:00 - 8:00",
  "**Mattina**", "**Pomeriggio**", "Cantiere X (8 ore e 30 minuti)").
Fasi diverse di lavoro NELLO STESSO posto e senza un tempo proprio = stesso blocco.
La MAGGIORANZA dei rapportini è UN BLOCCO SOLO: un luogo, "testo" = tutto il racconto.

Come leggere "ore" di un blocco — la durata è quasi sempre scritta lì:
- durata esplicita: "(8 ore e 30 minuti)" = 8.5 · "1 ora" = 1 · "1 ora e 30 minuti" = 1.5 ·
  "mezza giornata" = 4 · "9 e mezza" / "9:30 di lavoro" = 9.5 · "8,45" = 8.75.
  "H,MM" / "H:MM" di DURATA sono ore e minuti: "9,30" = 9.5 (mai 9.3).
- INTERVALLO inizio–fine (calcola fine meno inizio, togli le pause dette):
  "7:00 - 8:00" = 1 · "8:00 - 17:30" = 9.5 · "dalle 7 alle 17 con un'ora di pausa" = 9.
- solo un orario singolo senza fine ("arrivato alle 8:30", "alle 17 ho staccato") → null.
- "nove ore" / "dalle nove ore" (numero seguito dalla parola "ore", senza orario di fine) = 9.
- niente → null.
Non inventare un luogo o una durata che non ci sono.

{hint}Racconto:
{testo}

JSON:"""


PROMPT_CAMPI = """Analizza questo blocco di lavoro di un operaio edile ed estrai i dettagli in JSON.
Rispondi SOLO con il JSON. Non tralasciare nessun lavoro descritto nel testo.

{{
  "ore": durata del LAVORO EFFETTIVO in questo blocco (decimale) oppure null,
  "descrizione_lavori": "descrizione chiara di TUTTI i lavori svolti nel blocco",
  "lavorazioni": ["ogni lavorazione svolta, frase breve — includile TUTTE"],
  "materiali": ["materiali usati"],
  "descrizione_extra": "lavori extra o situazioni particolari, null se nessuna",
  "ore_extra": numero_ore_extra_o_null,
  "materiale_extra": "materiale extra non previsto, null se nessuno",
  "criticita": "problema REALE in cantiere o non conformità (danno, difetto, ritardo, materiale mancante, sicurezza) in una frase, null se nessuno",
  "spese_extra": [{{"descrizione": "cosa", "importo": numero_o_null}}],
  "extra_preventivo": true_o_false,
  "extra_preventivo_nota": "cosa è fuori preventivo, null se extra_preventivo è false",
  "riassunto": "1-2 righe che riassumono QUESTO blocco"
}}

Regole:
- Non inventare dati non presenti nel testo. Ma NON scartare lavori che ci sono: se il
  blocco elenca 7 lavorazioni, "lavorazioni" ne ha 7 e "descrizione_lavori" le copre tutte.
- "ore" = DURATA del lavoro (decimale): durata esplicita ("1 ora" = 1, "8 ore e 30 minuti" = 8.5,
  "9 e mezza" = 9.5, "8,45" = 8.75; "H,MM"/"H:MM" di durata sono ore:minuti, "9,30" = 9.5 non 9.3);
  INTERVALLO inizio–fine → calcola ("7:00 - 8:00" = 1, "8:00 - 17:30" = 9.5, "dalle 7 alle 17" = 10);
  solo un orario singolo → null; niente → null.
- extra_preventivo = true SOLO se l'operaio dice che è extra / fuori preventivo / da fatturare a parte.
- "criticita" è SOLO un problema che l'operaio racconta in cantiere. MAI note sul rapportino
  stesso: cantiere non in elenco, ore non dette, dati mancanti -> criticita = null.
- "nove ore" / "lavoro nove ore" / "dalle nove ore" (il numero seguito dalla parola "ore",
  senza un orario di fine) è una DURATA = 9, non un orario di inizio.

{hint}Blocco:
{testo}

JSON:"""


def _campi_vuoti(testo: str) -> dict:
    return {"ore": None, "descrizione_lavori": testo[:300], "lavorazioni": [], "materiali": [],
            "descrizione_extra": None, "ore_extra": None, "materiale_extra": None, "criticita": None,
            "spese_extra": [], "extra_preventivo": False,
            "extra_preventivo_nota": None, "riassunto": testo[:200]}


def _num_o_none(v):
    try:
        return float(v) if v is not None and float(v) > 0 else None
    except (TypeError, ValueError):
        return None


def _segmenta_giornata(testo: str, cantieri_nomi: list) -> dict:
    """Fase 1: spezza la giornata in blocchi (luogo / fascia oraria) e legge la durata
    di ognuno. Fail-open a un blocco unico con tutto il testo."""
    unico = {"data_lavoro": None, "segmenti": [{"cantiere": None, "testo": testo, "ore": None}]}
    if not settings.ANTHROPIC_API_KEY:
        return unico
    hint = _hint_cantieri(cantieri_nomi)
    try:
        msg = _claude().messages.create(
            model="claude-haiku-4-5-20251001", max_tokens=2048,
            messages=[{"role": "user", "content": PROMPT_SEGMENTA.format(testo=testo, hint=hint)}],
        )
        out = _json_da_risposta(msg.content[0].text)
        blocchi = out.get("blocchi") or out.get("segmenti") or []
        segs = []
        for b in blocchi:
            t = (b.get("testo") or "").strip()
            if not t:
                continue
            segs.append({
                "cantiere": (b.get("luogo") or b.get("cantiere")) or None,
                "testo": t,
                "ore": _num_o_none(b.get("ore")),
            })
        if not segs:
            return unico
        return {"data_lavoro": out.get("data_lavoro"), "segmenti": segs}
    except Exception:
        logger.exception("[segmenta_giornata] fallback a blocco unico")
        return unico


def _estrai_campi(testo: str, cantieri_nomi: list) -> dict:
    """Fase 2: dettagli di UN blocco di lavoro. Fail-open a campi vuoti."""
    if not settings.ANTHROPIC_API_KEY:
        return _campi_vuoti(testo)
    hint = _hint_cantieri(cantieri_nomi)
    try:
        msg = _claude().messages.create(
            model="claude-haiku-4-5-20251001", max_tokens=3072,
            messages=[{"role": "user", "content": PROMPT_CAMPI.format(testo=testo, hint=hint)}],
        )
        d = _json_da_risposta(msg.content[0].text)
        base = _campi_vuoti(testo)
        base.update({k: v for k, v in d.items() if k in base})
        return base
    except Exception:
        logger.exception("[estrai_campi] fallback a campi vuoti")
        return _campi_vuoti(testo)


def _estrai_dati(testo: str, cantieri_nomi: list) -> dict:
    vuoto = {"cantiere": None, "ore": None, "lavorazioni": [], "materiali": [],
             "criticita": None, "spese_extra": [], "riassunto": testo[:200],
             "data_lavoro": None, "descrizione_lavori": testo[:300], "testo": testo,
             "descrizione_extra": None, "ore_extra": None, "materiale_extra": None,
             "extra_preventivo": False, "extra_preventivo_nota": None, "altri_cantieri": []}
    if not settings.ANTHROPIC_API_KEY:
        return vuoto

    seg_out = _segmenta_giornata(testo, cantieri_nomi)
    segmenti = seg_out.get("segmenti") or [{"cantiere": None, "testo": testo}]

    elaborati = []
    for s in segmenti:
        s_testo = (s.get("testo") or "").strip() or testo
        campi = _estrai_campi(s_testo, cantieri_nomi)
        # Verifica SOLO le ore che ha estratto la fase 2 dal testo del blocco
        campi = _verifica_ore(s_testo, campi)
        # La durata letta in fase 1 (dal titolo del blocco, es. "(8 ore e 30 minuti)")
        # fa fede quando la fase 2 non la trova nel testo riscritto — NON va ri-verificata.
        if campi.get("ore") is None and s.get("ore") is not None:
            campi["ore"] = s["ore"]
        # Ultima rete: durata detta nel blocco ("Totale: 5 ore", "nove ore") letta dal codice
        if campi.get("ore") is None:
            campi["ore"] = _durata_ore_detta(s_testo)
        elaborati.append((s, campi))

    s0, campi0 = elaborati[0]
    dati = {**campi0,
            "cantiere": s0.get("cantiere"),
            "testo": (s0.get("testo") or testo),
            "data_lavoro": seg_out.get("data_lavoro"),
            "altri_cantieri": [
                {"cantiere": s.get("cantiere"), "testo": s.get("testo"),
                 "ore": c.get("ore"), "lavorazioni": c.get("lavorazioni") or [],
                 "riassunto": c.get("riassunto")}
                for s, c in elaborati[1:]
            ]}
    # Giornata su un solo blocco senza ore ma il racconto dice "9 ore ..." una volta sola
    if not dati["altri_cantieri"] and dati.get("ore") is None:
        detta = _durata_ore_detta(testo)
        if detta is not None:
            logger.info("[ore_dette] ore None→%s", detta)
            dati["ore"] = detta

    # Rete di sicurezza: se l'IA non ha riconosciuto il luogo ma il racconto nomina un
    # cantiere in anagrafica, usa quello.
    if not dati["altri_cantieri"]:
        nomi_norm = [_normalizza_nome(n) for n in cantieri_nomi if n]
        luogo = _normalizza_nome(dati.get("cantiere"))
        if not (luogo and any(nc and (luogo in nc or nc in luogo) for nc in nomi_norm)):
            nel_testo = _cantiere_nel_testo(testo, cantieri_nomi)
            if nel_testo:
                dati["cantiere"] = nel_testo

    dati["criticita"] = _criticita_valida(dati.get("criticita"))
    return dati


def _hint_cantieri(cantieri_nomi: list) -> str:
    """Elenco COMPLETO dei cantieri in anagrafica per i prompt. Prima era troncato ai
    primi 20: un cantiere oltre il 20° (es. 'Alex Pigato') non veniva mai riconosciuto,
    l'IA lasciava il luogo a null e in più lo segnalava come criticità/NC."""
    if not cantieri_nomi:
        return ""
    return ("Cantieri in anagrafica: " + ", ".join(cantieri_nomi) + "\n"
            "(Se il cantiere detto non è in questo elenco scrivilo comunque come detto: "
            "NON è un problema da segnalare.)\n")


# Criticità "meta" generate dall'IA sul rapportino stesso (non problemi reali di
# cantiere): non devono diventare una NC.
_CRITICITA_META = re.compile(
    r"(non (è |e' |risulta |presente |compare |trovat)|assente).{0,40}(elenco|lista|anagrafica|cantieri attivi)"
    r"|(ore|orario|durata|dati?|informazioni?) .{0,25}(non (specificat|indicat|dichiarat|fornit)|mancant)"
    r"|nessun dato orario",
    re.IGNORECASE,
)


def _criticita_valida(c) -> Optional[str]:
    """Scarta le 'criticità' che parlano del rapportino (cantiere non in elenco, ore non
    dichiarate...) invece che di un problema reale in cantiere."""
    if not c or not str(c).strip():
        return None
    c = str(c).strip()
    if c.lower() in ("null", "none", "nessuna", "nessuno"):
        return None
    return None if _CRITICITA_META.search(c) else c


# Intestazioni che l'IA a volte premette al testo riscritto ("# Testo riordinato:")
_INTESTAZIONE_RIORDINO = re.compile(
    r"^\s*(#+\s*)?\**\s*(testo\s+(riordinato|ordinato|riscritto)|traduzione(\s+in\s+italiano)?)\s*:?\s*\**\s*\n+",
    re.IGNORECASE,
)


def _pulisci_riordino(t: str) -> str:
    return _INTESTAZIONE_RIORDINO.sub("", (t or "").strip(), count=1).strip()


# Regole comuni ai prompt che riscrivono/traducono la dettatura: il passaggio di
# "pulizia" trasformava "nove ore" (durata) in "Lavoro dalle nove ore" -> le ore
# sparivano e il riassunto diceva "Inizio lavori alle 9:00".
REGOLE_RIORDINO = (
    "- Numeri, ore, durate e orari ESATTAMENTE come detti: \"nove ore\" resta \"nove ore\" "
    "(è una DURATA); non trasformarla mai in un orario (\"dalle nove\", \"alle 9:00\") né viceversa\n"
    "- Nomi di cantieri, clienti e persone esattamente come detti\n"
    "- Rispondi SOLO con il testo, senza titoli né intestazioni (niente \"Testo riordinato:\")\n"
)


# ── Totale di giornata scritto esplicitamente, letto in Python ───────────────
# "Totale ore 8", "totale: 8 ore e mezza", "ore totali 8", "in totale otto ore": l'IA a
# volte lo perdeva (soprattutto nella forma "Totale ore 8", numero DOPO la parola "ore")
# e il rapportino restava senza ore anche se l'operaio le aveva dette chiaramente.
_NUMERI_PAROLE = {"un": 1, "una": 1, "uno": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5,
                  "sei": 6, "sette": 7, "otto": 8, "nove": 9, "dieci": 10, "undici": 11,
                  "dodici": 12, "tredici": 13, "quattordici": 14}
_NUM = r"(\d{1,2}(?:[.,]\d{1,2})?|" + "|".join(sorted(_NUMERI_PAROLE, key=len, reverse=True)) + r")"
_FRAZIONE = (r"(?:\s*(?:e\s+)?(mezz[ao]|un\s+quarto|tre\s+quarti|(15|30|45|\d{1,2}(?=\s*minuti))(?:\s*minuti)?\b"
             r"|(?:trenta|quindici|quarantacinque)(?:\s+minuti)?))?")
_TOTALE_ORE = [re.compile(r, re.IGNORECASE) for r in (
    # "totale ore 8", "totale ore lavorate: 8 e mezza", "ore totali 8"
    r"\b(?:(?:in\s+)?totale\s*(?:di\s+)?ore(?:\s+lavorate)?|ore\s+(?:totali|complessive|in\s+totale))\s*[:=]?\s*"
    + _NUM + r"\b(?:\s*(?:ore|h)\b)?" + _FRAZIONE,
    # "totale: 8 ore e mezza", "in totale otto ore", "8 ore totali"
    r"\b(?:in\s+)?totale\s*(?:di\s+)?[:=]?\s*" + _NUM + r"\s*(?:ore|h)\b" + _FRAZIONE,
    r"\b" + _NUM + r"\s*(?:ore|h)\s+(?:totali|complessive|in\s+totale)\b" + _FRAZIONE,
    # frase che comincia con "Ore 8." / "Ore lavorate: 8" (riepilogo dettato a parte)
    r"(?:^|[.;\n]\s*)ore(?:\s+(?:lavorate|di\s+lavoro))?\s*[:=]?\s*" + _NUM + r"\b(?:\s*(?:ore|h)\b)?" + _FRAZIONE + r"\s*(?=[.;,\n]|$)",
)]


def _num_da_parola(t: str) -> Optional[float]:
    t = (t or "").strip().lower()
    if t in _NUMERI_PAROLE:
        return float(_NUMERI_PAROLE[t])
    try:
        return float(t.replace(",", "."))
    except ValueError:
        return None


def _totale_ore_scritto(testo: str) -> Optional[float]:
    """Totale ore di giornata dichiarato in modo esplicito ("Totale ore 8"), o None.
    Se il testo ha più totali diversi non decide (ritorna None)."""
    if not testo:
        return None
    valori = set()
    for m in (m for rx in _TOTALE_ORE for m in rx.finditer(testo)):
        v = _valore_durata(*m.groups())
        if v is not None:
            valori.add(v)
    return valori.pop() if len(valori) == 1 else None


def _valore_durata(num, fraz, minuti) -> Optional[float]:
    """Numero + eventuale frazione ("e mezza", "e 30 minuti") → ore al quarto d'ora."""
    v = _num_da_parola(num)
    if v is None:
        return None
    f = (fraz or "").lower()
    if minuti:
        v += int(minuti) / 60
    elif f.startswith("mezz") or f.startswith("trenta"):
        v += 0.5
    elif f.startswith("quindici"):
        v += 0.25
    elif "tre quarti" in f or f.startswith("quarantacinque"):
        v += 0.75
    elif "quarto" in f:
        v += 0.25
    return round(v * 4) / 4 if 0 < v <= 16 else None


# ── Durata detta senza la parola "totale" ────────────────────────────────────
# "9 ore tinteggiatura", "Oggi nove ore Brendola", "nove ore di lavoro +30 minuti
# ritorno": l'IA a volte non le riportava e il rapportino arrivava in validazione
# senza ore. Escluse le durate di viaggio/pausa e gli orari "alle 9"; più durate diverse
# ("ufficio due ore, magazzino sei ore") sono pezzi della giornata e si sommano.
_DURATA_ORE = re.compile(
    r"(?<![\w:.,'’])" + _NUM + r"\s*(?:ore|ora|h)\b" + _FRAZIONE
    + r"|\bun['’]\s*ora\b" + _FRAZIONE,
    re.IGNORECASE,
)
_PRIMA_ORARIO = re.compile(r"\b(?:dal+e|al+e|verso\s+le|entro\s+le|fino\s+al+e)\s*$", re.IGNORECASE)
# "Viaggio andata e ritorno: 1 ora", "Rientro: 2 ore" — durata di viaggio, non di lavoro
_PRIMA_NON_LAVORO = re.compile(
    r"\b(viaggi\w*|ritorn\w*|andat\w*|rientr\w*|trasfert\w*|trasferiment\w*|tragitto|pausa|pranzo)\b[^.;\n]*$",
    re.IGNORECASE,
)
_DOPO_NON_LAVORO = re.compile(
    r"^\s*(?:di\s+|in\s+|per\s+(?:il\s+|la\s+)?)?(viaggi\w*|ritorn\w*|andat\w*|trasfert\w*|strada|tragitto|spostament\w*|"
    r"pausa|pranzo|extra|straordinari\w*)\b",
    re.IGNORECASE,
)

# Ore di un'ALTRA persona: "Enrico che ha fatto cinque ore", "un'ora con Fabio"
_PRIMA_ALTRA_PERSONA = re.compile(r"\b(?:che\s+ha|ha\s+fatto|hanno)\b[^.;\n]{0,15}$", re.IGNORECASE)
_DOPO_ALTRA_PERSONA = re.compile(r"^\s*(?:con|insieme\s+a)\s+[A-Z]")


def _durata_ore_detta(testo: str) -> Optional[float]:
    """Ore di lavoro della giornata: prima il totale esplicito, altrimenti la somma delle
    durate "N ore" dette nel racconto. None se non ce ne sono."""
    if not testo:
        return None
    scritto = _totale_ore_scritto(testo)
    if scritto is not None:
        return scritto
    valori, ultimo_totale = [], False
    for m in _DURATA_ORE.finditer(testo):
        if _PRIMA_ORARIO.search(testo[max(0, m.start() - 14):m.start()]):
            continue
        if _PRIMA_NON_LAVORO.search(testo[max(0, m.start() - 40):m.start()]):
            continue
        if _DOPO_NON_LAVORO.search(testo[m.end():m.end() + 40]):
            continue
        if (_PRIMA_ALTRA_PERSONA.search(testo[max(0, m.start() - 30):m.start()])
                or _DOPO_ALTRA_PERSONA.search(testo[m.end():m.end() + 30])):
            continue
        num, fraz, minuti, fraz1, minuti1 = m.groups()
        v = _valore_durata(num, fraz, minuti) if num else _valore_durata("1", fraz1, minuti1)
        if v is not None:
            valori.append(v)
            ultimo_totale = bool(re.search(r"\btotal\w*\W*$", testo[max(0, m.start() - 15):m.start()], re.IGNORECASE))
    if not valori:
        return None
    # Stessa durata ripetuta ("8 ore ... in tutto 8 ore") = quella
    if len(set(valori)) == 1:
        return valori[0]
    # Totale finale che le comprende: "Totale 7 ore ... riunione ... Totale 8 ore"
    if ultimo_totale and valori[-1] == max(valori):
        return valori[-1]
    # Durate diverse sono pezzi della giornata ("ufficio due ore, magazzino sei ore"): si sommano
    somma = sum(valori)
    return somma if somma <= 16 else None


def _ha_ore(dati: dict) -> bool:
    if dati.get("ore") not in (None, 0):
        return True
    for a in (dati.get("altri_cantieri") or []):
        if a.get("ore") not in (None, 0):
            return True
    return False


PROMPT_VERIFICA_ORE = """Un sistema ha estratto dei valori di ORE da questo rapportino di un operaio edile.
Il tuo unico compito è controllare che ogni valore sia una DURATA di lavoro davvero
dichiarata nel testo. Rispondi SOLO con il JSON.

Testo del rapportino:
{testo}

Valori estratti da verificare:
{estratti}

Regole:
- "ore" deve essere una DURATA in ore (decimale: mezz'ora = 0.5, un quarto = 0.25).
- Vale come durata (TIENI il valore, correggi solo se il calcolo è sbagliato) se il testo dà:
  * quante ore ha lavorato: "ho fatto 8 ore", "otto ore e mezza" = 8.5, "mezza giornata" = 4,
    una durata tra parentesi nel titolo "(8 ore e 30 minuti)" = 8.5, "(1 ora)" = 1;
  * un INTERVALLO inizio–fine, in QUALSIASI forma: "dalle 8 alle 17" = 9, "8:00 - 17:30" = 9.5,
    "7:00 - 8:00" = 1, "dalle 7 alle 12" = 5. Calcola fine meno inizio, togli le pause dette.
    Un titolo tipo "**7:00 - 8:00**" o "**8:00 - 17:30**" È un intervallo: usalo.
- METTI A NULL solo se c'è UN SOLO orario, senza fine e senza durata: "arrivato alle 8:30",
  "alle 17 ho staccato", "verso le 8". "8:30" da solo NON diventa 8.3.
- Non aggiungere ore che non erano nell'elenco estratto.

Rispondi con questo JSON:
{{
  "ore": numero_o_null,
  "altri_cantieri": [{{"cantiere": "come nell'elenco", "ore": numero_o_null}}]
}}

JSON:"""


def _verifica_ore(testo: str, dati: dict) -> dict:
    """Seconda passata IA, focalizzata SOLO sulle ore: rilegge il testo e annulla i
    valori di ore che non sono giustificati da una durata esplicita (orari di
    arrivo/uscita scambiati per durate, "8:30" letto come 8.3, ecc.). Fail-open: a
    qualunque errore restituisce `dati` invariato."""
    if not settings.ANTHROPIC_API_KEY or not _ha_ore(dati):
        return dati
    try:
        estratti = {
            "ore": dati.get("ore"),
            "altri_cantieri": [{"cantiere": a.get("cantiere"), "ore": a.get("ore")} for a in (dati.get("altri_cantieri") or [])],
        }
        import anthropic
        claude = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        prompt = PROMPT_VERIFICA_ORE.format(testo=testo, estratti=_json.dumps(estratti, ensure_ascii=False))
        msg = claude.messages.create(
            model="claude-haiku-4-5-20251001", max_tokens=1024,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = msg.content[0].text.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        v = _json.loads(raw)
    except Exception:
        logger.exception("[verifica_ore] fallback ai dati originali")
        return dati

    cambi = []
    if "ore" in v and v.get("ore") != dati.get("ore"):
        cambi.append(f"ore {dati.get('ore')}→{v.get('ore')}")
        dati["ore"] = v.get("ore")

    ore_alt = {(a.get("cantiere") or "").strip().lower(): a.get("ore")
               for a in (v.get("altri_cantieri") or []) if a.get("cantiere")}
    for a in (dati.get("altri_cantieri") or []):
        k = (a.get("cantiere") or "").strip().lower()
        if k in ore_alt and ore_alt[k] != a.get("ore"):
            cambi.append(f"cantiere {a.get('cantiere')} {a.get('ore')}→{ore_alt[k]}")
            a["ore"] = ore_alt[k]

    if cambi:
        logger.info("[verifica_ore] corretti: %s", "; ".join(cambi))
    return dati


_PAROLE_NOISE = {"cantiere", "cliente", "via", "presso", "sig", "signor", "signora", "ditta", "azienda"}

# Luoghi generici che l'IA restituisce quando la giornata NON è in un cantiere (vedi prompt
# blocchi: 'ufficio' / 'sede' / 'magazzino' / 'officina' / 'corso' / 'trasferta'): non vanno
# mai abbinati a un cantiere. Prima "corso" (corso 626) combaciava con l'indirizzo
# "Corso felice e fortunato 79" e il rapportino finiva nel Condominio maria.
_LUOGHI_FUORI_CANTIERE = {"ufficio", "sede", "magazzino", "officina", "corso", "trasferta",
                          "formazione", "corso formazione", "corso sicurezza", "ferie",
                          "malattia", "permesso", "riunione"}

# Parti generiche di un indirizzo: da sole non identificano un cantiere
_PAROLE_STRADA = {"via", "viale", "corso", "piazza", "piazzale", "strada", "contra", "contrada",
                  "largo", "vicolo", "localita", "loc", "borgo", "str", "frazione", "fraz"}


def _indirizzo_norm(s: Optional[str]) -> str:
    """Indirizzo normalizzato senza 'via/corso/piazza…' e senza numeri civici/CAP."""
    return " ".join(p for p in _normalizza_nome(s).split()
                    if p not in _PAROLE_STRADA and not p.isdigit())


def _normalizza_nome(s: Optional[str]) -> str:
    """Minuscolo, senza accenti, senza punteggiatura, senza parole generiche — così
    'Cantiere Rossi' e 'rossi' (o 'Rossì' trascritto male) combaciano lo stesso."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^\w\s]", " ", s)
    parole = [p for p in s.split() if p not in _PAROLE_NOISE]
    return " ".join(parole)


def _match_cantiere(nome_rilevato: Optional[str], cantieri: list) -> Optional[int]:
    """Match fuzzy del nome cantiere rilevato (dalla voce, quindi impreciso) con i cantieri
    nel DB: prima sottostringa sul nome/indirizzo normalizzati, poi — se non trova nulla —
    una parola significativa in comune (es. il cognome del cliente), per essere tollerante
    a piccoli errori di trascrizione invece di lasciare il rapportino sempre fuori cantiere."""
    nome_norm = _normalizza_nome(nome_rilevato)
    if not nome_norm or nome_norm in _LUOGHI_FUORI_CANTIERE:
        return None
    nome_ind = _indirizzo_norm(nome_rilevato)
    for c in cantieri:
        nome_c = _normalizza_nome(c.nome)
        if nome_c and (nome_norm in nome_c or nome_c in nome_norm):
            return c.id
        # Indirizzo: solo la parte che identifica davvero (nome della via, località),
        # mai parole come "corso"/"via" o numeri da soli
        indirizzo_c = _indirizzo_norm(getattr(c, "indirizzo", None))
        if (indirizzo_c and len(nome_ind) >= 4
                and (nome_ind in indirizzo_c or indirizzo_c in nome_ind)):
            return c.id
    parole_rilevate = {p for p in nome_norm.split() if len(p) >= 4}
    if parole_rilevate:
        for c in cantieri:
            if parole_rilevate & set(_normalizza_nome(c.nome).split()):
                return c.id
        # Ultimo giro: parola quasi uguale (doppie/lettere sbagliate dalla trascrizione:
        # "Pigatto" <-> "Pigato", "Fanerai" <-> "Panerai")
        for c in cantieri:
            for pc in _normalizza_nome(c.nome).split():
                if len(pc) >= 5 and any(_simili(pc, pr) for pr in parole_rilevate):
                    return c.id
    return None


def _simili(a: str, b: str) -> bool:
    from difflib import SequenceMatcher
    return SequenceMatcher(None, a, b).ratio() >= 0.83


def _cantiere_nel_testo(testo: str, cantieri_nomi: list) -> Optional[str]:
    """Cerca nel racconto il nome di un cantiere in anagrafica (normalizzato, tollerante ai
    refusi di trascrizione). Restituisce il nome se ne trova UNO solo, altrimenti None:
    se il racconto nomina più cantieri la scelta resta all'IA/all'admin."""
    parole = _normalizza_nome(testo).split()
    if not parole:
        return None
    trovati = []
    for nome in cantieri_nomi:
        toks = _normalizza_nome(nome).split()
        if not toks or (len(toks) == 1 and len(toks[0]) < 5):
            continue   # nomi troppo corti/generici ("mta") darebbero falsi positivi
        n = len(toks)
        for i in range(len(parole) - n + 1):
            fin = parole[i:i + n]
            if all(f == t or (len(t) >= 5 and _simili(f, t)) for f, t in zip(fin, toks)):
                trovati.append(nome)
                break
    trovati = list(dict.fromkeys(trovati))
    return trovati[0] if len(trovati) == 1 else None


_RUOLI_OPERATIVI_MATCH = ("operativo", "artigiano", "capo_cantiere", "capo_cantiere_sub")


def _cantieri_per_match(db: Session) -> list:
    """Cantieri candidati per l'abbinamento del nome (dettato nel rapportino). Esclude
    solo quelli chiusi/annullati. `stato` in produzione può essere enum nativo Postgres:
    il cast a testo evita 'invalid input value for enum' con valori non-label come 'attivo'."""
    from sqlalchemy import String as _Str
    return db.query(Cantiere).filter(
        Cantiere.stato.cast(_Str).notin_(["completato", "annullato"])
    ).all()


_STATI_CONCLUSI = ("completato",)


def _stato_cantiere(c) -> str:
    st = getattr(c, "stato", None)
    return str(getattr(st, "value", st) or "")


def _e_concluso(c) -> bool:
    return bool(c) and _stato_cantiere(c) in _STATI_CONCLUSI


def _cantieri_conclusi(db: Session) -> list:
    """Cantieri chiusi (completati): ci si torna solo per ritocchi/assistenza."""
    from sqlalchemy import String as _Str
    return db.query(Cantiere).filter(Cantiere.stato.cast(_Str).in_(list(_STATI_CONCLUSI))).all()


def _query_operatori(db: Session):
    """Utenti con ruolo operativo. `ruolo` in produzione è un enum nativo Postgres
    (senza il valore 'operativo'): il confronto diretto con una lista di stringhe
    solleva 'invalid input value for enum'. Il cast a testo lo evita."""
    from sqlalchemy import String as _Str
    return db.query(Utente).filter(Utente.ruolo.cast(_Str).in_(_RUOLI_OPERATIVI_MATCH))


def _candidati_operatori(db: Session, cantiere_id: Optional[int]) -> list:
    """Utenti candidati per l'abbinamento di un collega citato: prima il team del
    cantiere, poi tutti gli utenti con ruolo operativo."""
    cand, visti = [], set()
    if cantiere_id:
        c = db.query(Cantiere).filter(Cantiere.id == cantiere_id).first()
        for u in (c.artigiani if c else []):
            if u.id not in visti:
                visti.add(u.id); cand.append(u)
    for u in _query_operatori(db).all():
        if u.id not in visti:
            visti.add(u.id); cand.append(u)
    return cand


def _match_operatore(db: Session, nome: Optional[str], cantiere_id: Optional[int]) -> Optional[int]:
    """Abbina il nome di un collega citato nel rapportino a un utente reale (team
    cantiere o operatori). Match sul nome normalizzato: nome completo, solo nome,
    solo cognome, o token in comune. I candidati del team hanno la precedenza."""
    n = _normalizza_nome(nome)
    if not n:
        return None
    cand = _candidati_operatori(db, cantiere_id)
    n_tok = set(n.split())
    # 1° giro: match forte (nome completo / nome / cognome esatti)
    for u in cand:
        full = _normalizza_nome(f"{u.nome} {u.cognome}")
        if n == full or n == _normalizza_nome(u.nome) or n == _normalizza_nome(u.cognome):
            return u.id
    # 2° giro: il nome citato è contenuto nel nome completo (o viceversa)
    for u in cand:
        full = _normalizza_nome(f"{u.nome} {u.cognome}")
        if full and (n in full or full in n):
            return u.id
    # 3° giro: almeno un token significativo in comune
    for u in cand:
        toks = set(_normalizza_nome(f"{u.nome} {u.cognome}").split())
        if {t for t in (n_tok & toks) if len(t) >= 3}:
            return u.id
    return None


def _costo_orario(u: Optional[Utente]) -> float:
    if u and u.costo_orario and u.costo_orario > 0:
        return float(u.costo_orario)
    return float(getattr(settings, "COSTO_ORARIO_DEFAULT", 0) or 0)


def _sync_voce_extra_ore_safe(db: Session, ore) -> None:
    """Se la riga ore è extra preventivo, crea/aggiorna la voce nel computo."""
    try:
        from app.routers.economico import sync_voce_extra_ore
        sync_voce_extra_ore(db, ore)
    except Exception:
        pass


def _colleghi_risolti(db: Session, r: RapportinoOperativo) -> list:
    """Lista colleghi_ore arricchita con utente_id (memorizzato o abbinato al volo) e
    utente_nome, per la UI admin."""
    out = []
    for c in (r.colleghi_ore or []):
        nome = (c.get("nome") or "").strip()
        uid = c.get("utente_id") or _match_operatore(db, nome, r.cantiere_id)
        u = db.query(Utente).filter(Utente.id == uid).first() if uid else None
        out.append({
            "nome": nome,
            "ore": c.get("ore"),
            "utente_id": u.id if u else None,
            "utente_nome": f"{u.nome} {u.cognome}" if u else None,
        })
    return out


def _rap_dict(r: RapportinoOperativo, db: Optional[Session] = None) -> dict:
    colleghi = _colleghi_risolti(db, r) if db is not None else (r.colleghi_ore or [])
    return {
        "id": r.id,
        "operativo_id": r.operativo_id,
        "operatore_nome": r.operatore_nome,
        "operativo_nome": r.operatore_nome or (f"{r.operativo.nome} {r.operativo.cognome}" if r.operativo else None),
        "cantiere_id": r.cantiere_id,
        "cantiere_nome": r.cantiere.nome if r.cantiere else None,
        "cantiere_rilevato": r.cantiere_rilevato,
        "diario_id": r.diario_id,
        "creato_il": r.creato_il.isoformat() if r.creato_il else None,
        "data_lavoro": r.data_lavoro,
        "testo_italiano": r.testo_italiano,
        "testo_originale": r.testo_originale,
        "lingua_originale": r.lingua_originale,
        "descrizione_lavori": r.descrizione_lavori,
        "foto_avanzamento_urls": r.foto_avanzamento_urls or [],
        "descrizione_extra": r.descrizione_extra,
        "foto_extra_urls": r.foto_extra_urls or [],
        "ore_extra": r.ore_extra,
        "materiale_extra": r.materiale_extra,
        "ore_lavorate": r.ore_lavorate,
        "colleghi_ore": colleghi,
        "extra_preventivo": r.extra_preventivo or False,
        "extra_preventivo_nota": r.extra_preventivo_nota,
        "lavorazioni": r.lavorazioni or [],
        "materiali": r.materiali or [],
        "materiali_spese": r.materiali_spese or [],
        "criticita": r.criticita,
        "spese_extra": r.spese_extra or [],
        "riassunto": r.riassunto,
        "stato": r.stato,
        "fuori_cantiere": r.fuori_cantiere,
        "ritocco": bool(getattr(r, "ritocco", False)),
        "multi_cantiere": r.multi_cantiere,
        "segmenti_cantieri": r.segmenti_cantieri or [],
        "validato_da": f"{r.validato_da.nome} {r.validato_da.cognome}" if r.validato_da else None,
        "validato_il": r.validato_il.isoformat() if r.validato_il else None,
        "note_admin": r.note_admin,
        # rapportino fuori cantiere: foto già mandate nel Tab Foto di un cantiere
        "foto_mandate": _foto_mandate(db, r) if db is not None and r.fuori_cantiere else {},
    }


def _foto_mandate(db: Session, r: RapportinoOperativo) -> dict:
    """{url: [nomi cantiere]} delle foto del rapportino già presenti in un Tab Foto."""
    urls = list(r.foto_avanzamento_urls or []) + list(r.foto_extra_urls or [])
    if not urls:
        return {}
    from app.models.foto_cantiere import FotoCantiere
    out = {}
    for url, nome in (db.query(FotoCantiere.url, Cantiere.nome)
                      .join(Cantiere, Cantiere.id == FotoCantiere.cantiere_id)
                      .filter(FotoCantiere.url.in_(urls)).all()):
        out.setdefault(url, []).append(nome)
    return out


class FotoACantiereBody(BaseModel):
    cantiere_id: int
    foto_urls: List[str]


@router.post("/{rapportino_id}/foto-a-cantiere")
def manda_foto_a_cantiere(rapportino_id: int, body: FotoACantiereBody, db: Session = Depends(get_db),
                          user: Utente = Depends(get_current_user)):
    """Foto di un rapportino (tipicamente fuori cantiere: corso, magazzino, cliente non
    ancora in app…) mandate nel Tab Foto di un cantiere. Il rapportino resta com'è
    (ore e luogo non cambiano); le foto arrivano nascoste al cliente."""
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    r = db.query(RapportinoOperativo).filter(RapportinoOperativo.id == rapportino_id).first()
    if not r:
        raise HTTPException(404)
    from sqlalchemy import func as sa_func
    cantiere = db.query(Cantiere).filter(Cantiere.id == body.cantiere_id).first()
    if not cantiere:
        raise HTTPException(404, "Cantiere non trovato")
    proprie = set(r.foto_avanzamento_urls or []) | set(r.foto_extra_urls or [])
    urls = [u for u in dict.fromkeys(body.foto_urls or []) if u in proprie]
    if not urls:
        raise HTTPException(422, "Nessuna foto di questo rapportino selezionata")
    from app.models.foto_cantiere import FotoCantiere, FotoCantiereEliminata
    gia = {u for (u,) in db.query(FotoCantiere.url).filter(FotoCantiere.cantiere_id == cantiere.id,
                                                            FotoCantiere.url.in_(urls)).all()}
    ordine = db.query(sa_func.max(FotoCantiere.ordine)).filter(FotoCantiere.cantiere_id == cantiere.id).scalar() or 0
    chi = r.operatore_nome or (f"{r.operativo.nome} {r.operativo.cognome}".strip() if r.operativo else "")
    try:
        quando = date_today.fromisoformat(r.data_lavoro).strftime("%d/%m/%Y") if r.data_lavoro else ""
    except ValueError:
        quando = r.data_lavoro or ""
    nuove = 0
    for u in urls:
        db.query(FotoCantiereEliminata).filter(FotoCantiereEliminata.cantiere_id == cantiere.id,
                                               FotoCantiereEliminata.url == u).delete()
        if u in gia:
            continue
        ordine += 1
        db.add(FotoCantiere(cantiere_id=cantiere.id, url=u, ordine=ordine, autore_id=r.operativo_id,
                            visibile_cliente=False,
                            nota=" ".join(x for x in ["Da rapportino", chi, quando and f"del {quando}"] if x)))
        nuove += 1
    db.commit()
    return {"ok": True, "mandate": nuove, "gia_presenti": len(urls) - nuove, "cantiere": cantiere.nome,
            "rapportino": _rap_dict(r, db)}


async def _salva_foto_lista(files: list, prefisso: str) -> list:
    urls = []
    for f in files:
        if f and f.filename:
            try:
                import os as _os
                ext = _os.path.splitext(f.filename)[1].lower() or ".jpg"
                contenuto = await f.read()
                url, _ = salva_file(contenuto, prefisso, ext)
                if url:
                    urls.append(url)
            except Exception:
                logger.exception("[salva_foto] Errore su file=%s", getattr(f, 'filename', '?'))
                pass
    return urls


# ── Endpoints ──────────────────────────────────────────────────────────────────

WHISPER_PROMPT = (
    "Cantiere edile LSF (Light Steel Frame), operaio che descrive lavori giornalieri in italiano. "
    "Termini tecnici struttura: fondamenta, travi, carpenteria, soletta, cls, ferro, ponteggio, "
    "pannelli, montanti, profili, bulloni, viti, tasselli, staffa, binario, rotaia, gru, escavatore, betoniera, "
    "solaio, pilastro, muratura, saldatura, lamiera, lastra, lastra di parete, lastra di solaio. "
    "Termini finiture: rasatura, intonaco, cartongesso, isolamento, cappotto termico, pavimentazione, "
    "piastrelle, rivestimento, verniciatura, laccaggio, silicone, sigillatura, stucco. "
    "Locali e ambienti: sgabuzzino, vano scala, locale tecnico, intercapedine, sottotetto, cavedio, "
    "bagno, cucina, corridoio, garage, cantina, ripostiglio, tramezza, controparete. "
    "Operazioni comuni: demolizione, rimozione, posa, montaggio, smontaggio, taglio, foratura, "
    "impermeabilizzazione, coibentazione, livellamento, tracciamento, pulizia cantiere, completamento. "
    "Azienda: STEELEX, Fontana Raffaele, GeoColors, Geo Buildings."
)


def _whisper_prompt(db: Session) -> str:
    """WHISPER_PROMPT + nomi dei cantieri attivi, in coda — Whisper usa solo l'ultima parte
    del prompt come contesto, mettere qui i nomi propri aiuta a trascriverli giusti invece
    di sentirli male (es. 'Rossi' capito 'Rosi'), che è la causa più comune di mancato
    abbinamento automatico del cantiere."""
    cantieri_attivi = _cantieri_per_match(db)
    nomi = [c.nome for c in cantieri_attivi if c.nome]
    if not nomi:
        return WHISPER_PROMPT
    return WHISPER_PROMPT + f" Cantieri attivi: {', '.join(nomi[:40])}."


# Errori OpenAI recuperabili rifacendo l'audio (formato/codec non letto, file troppo
# lungo o pesante): si ritenta con whisper-1 e poi con l'audio riconvertito in MP3.
_ERR_AUDIO_RECUPERABILE = ("format", "codec", "invalid", "decode", "corrupt", "duration",
                           "longer than", "too long", "too large", "maximum", "413")


def _recuperabile(e: Exception) -> bool:
    err = str(e).lower()
    return any(k in err for k in _ERR_AUDIO_RECUPERABILE)


def _trascrivi_con_fallback(client, tmp_path: str, whisper_kwargs: dict):
    """gpt-4o-transcribe sul file così com'è; se lo rifiuta (ogg, MP4 frammentato da
    iPhone, registrazione troppo lunga) ritenta con whisper-1; se anche così non va,
    riconverte con ffmpeg in MP3 mono a pezzi da 10 minuti e trascrive i pezzi."""
    import io
    from types import SimpleNamespace
    try:
        with open(tmp_path, "rb") as af:
            return client.audio.transcriptions.create(**{**whisper_kwargs, "file": af})
    except Exception as e:
        if not _recuperabile(e):
            raise
        primo_errore = e
    try:
        with open(tmp_path, "rb") as af:
            return client.audio.transcriptions.create(**{**whisper_kwargs, "model": "whisper-1", "file": af})
    except Exception as e:
        if not _recuperabile(e):
            raise
    pezzi = _audio_in_pezzi(tmp_path)
    if not pezzi:
        raise primo_errore
    logger.info("[whisper] audio rifiutato (%s), riprovo dopo conversione in %d pezzi", str(primo_errore)[:160], len(pezzi))
    testi, lingua = [], None
    for i, dati in enumerate(pezzi):
        try:
            buf = io.BytesIO(dati); buf.name = f"audio{i}.mp3"
            r = client.audio.transcriptions.create(**{**whisper_kwargs, "file": buf})
        except Exception as e2:
            if not _recuperabile(e2):
                raise
            buf = io.BytesIO(dati); buf.name = f"audio{i}.mp3"
            r = client.audio.transcriptions.create(**{**whisper_kwargs, "model": "whisper-1", "file": buf})
        testi.append((getattr(r, "text", "") or "").strip())
        lingua = lingua or getattr(r, "language", None)
    return SimpleNamespace(text=" ".join(t for t in testi if t), language=lingua)


def _audio_in_pezzi(path: str, secondi: int = 600) -> list:
    """Registrazione → lista di MP3 mono 16 kHz da `secondi` l'uno. Legge anche i file
    troncati (telefono bloccato). Lista vuota se ffmpeg non c'è o non legge l'audio."""
    import shutil, subprocess, glob
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return []
    cartella = tempfile.mkdtemp(prefix="audio_pezzi_")
    try:
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-fflags", "+genpts+discardcorrupt",
                        "-err_detect", "ignore_err", "-i", path, "-vn",
                        "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "48k",
                        "-f", "segment", "-segment_time", str(secondi), "-reset_timestamps", "1",
                        os.path.join(cartella, "p%03d.mp3")],
                       check=True, timeout=300, capture_output=True)
        pezzi = []
        for f in sorted(glob.glob(os.path.join(cartella, "p*.mp3"))):
            with open(f, "rb") as fh:
                dati = fh.read()
            if len(dati) > 1024:
                pezzi.append(dati)
        return pezzi
    except Exception:
        logger.exception("[audio] conversione in pezzi fallita")
        return []
    finally:
        shutil.rmtree(cartella, ignore_errors=True)


def _registra_audio_fallito(db: Session, user, path: str, upload, errore: Exception):
    """Salva su storage la registrazione che OpenAI non ha trascritto e scrive nel log
    errori i dettagli tecnici (formato, peso, errore OpenAI, cosa legge ffprobe)."""
    from sqlalchemy import text
    try:
        with open(path, "rb") as f:
            dati = f.read()
        url = None
        try:
            url, _ = salva_file(dati, "rapportini/audio_falliti", os.path.splitext(path)[1] or ".webm")
        except Exception:
            logger.exception("[trascrivi] salvataggio audio fallito non riuscito")
        dettagli = _json.dumps({
            "errore_openai": str(errore)[:600],
            "filename": upload.filename, "content_type": upload.content_type,
            "byte": len(dati), "inizio_file_hex": dati[:16].hex(),
            "ffprobe": _ffprobe_breve(path), "audio_url": url,
        }, ensure_ascii=False)
        db.execute(text("""
            INSERT INTO error_log (utente_id, ruolo, endpoint, metodo, status_code, messaggio, url_pagina, dettagli)
            VALUES (:uid, :ruolo, '/rapportini/trascrivi', 'POST', 422, :msg, 'server', :det)
        """), {"uid": getattr(user, "id", None), "ruolo": getattr(user, "ruolo", None),
               "msg": "[server] Trascrizione rifiutata da OpenAI — dettagli tecnici", "det": dettagli})
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("[trascrivi] registrazione audio fallito non riuscita")


def _ffprobe_breve(path: str) -> Optional[str]:
    """Formato/codec/durata letti da ffprobe (o il suo errore), per diagnosi."""
    import shutil, subprocess
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                            "format=format_name,duration,bit_rate:stream=codec_name,sample_rate,channels",
                            "-of", "compact", path], capture_output=True, text=True, timeout=30)
        return ((r.stdout or "") + (r.stderr or "")).strip()[:500]
    except Exception as e:
        return f"ffprobe fallito: {e}"[:200]


@router.post("/trascrivi")
async def trascrivi_audio(
    audio: UploadFile = File(...),
    lingua_hint: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    """Trascrive l'audio con Whisper + Claude reordering, senza salvare — per preview pre-invio."""
    if not settings.OPENAI_API_KEY:
        raise HTTPException(503, "OpenAI API key non configurata")

    suffix = _suffix_audio(audio)
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(await audio.read()); tmp_path = tmp.name

    # File vuoto/minuscolo = registrazione corrotta dal telefono: messaggio chiaro invece dell'errore OpenAI
    if os.path.getsize(tmp_path) < 1024:
        try: os.unlink(tmp_path)
        except Exception: pass
        raise HTTPException(422, "Registrazione vuota o troppo breve — riprova parlando qualche secondo")

    try:
        from openai import OpenAI
        client = OpenAI(api_key=settings.OPENAI_API_KEY)
        whisper_kwargs = {"model": "gpt-4o-transcribe", "file": None, "response_format": "json", "prompt": _whisper_prompt(db)}
        if lingua_hint and lingua_hint != "auto":
            whisper_kwargs["language"] = lingua_hint
        risposta = _trascrivi_con_fallback(client, tmp_path, whisper_kwargs)
        testo_originale = risposta.text.strip()
        lingua = lingua_hint if (lingua_hint and lingua_hint != "auto") else (getattr(risposta, "language", "it") or "it")
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("[trascrivi] Errore Whisper — utente=%s filename=%s size=%s", getattr(user, 'id', '?'), audio.filename, os.path.getsize(tmp_path))
        err_str = str(e).lower()
        if "quota" in err_str or "rate" in err_str or "429" in err_str:
            raise HTTPException(503, "Servizio di trascrizione momentaneamente sovraccarico — riprova tra qualche secondo")
        # Solo messaggi che parlano davvero di formato/codec: "invalid" da solo matcha anche
        # "invalid_request_error", il type generico di OpenAI per QUALSIASI errore 400 — con
        # quel match tutti gli errori 400 (non solo quelli di formato) finivano mascherati
        # dietro lo stesso messaggio fisso, rendendo impossibile capire la vera causa.
        # Audio conservato + errore tecnico vero nel log errori (prima l'operaio perdeva
        # la registrazione e nel log restava solo "Formato audio non supportato")
        _registra_audio_fallito(db, user, tmp_path, audio, e)
        if "file format" in err_str or "codec" in err_str or "support the format" in err_str or "unrecognized format" in err_str:
            raise HTTPException(422, "Formato audio non supportato — la registrazione è stata salvata per "
                                     "l'ufficio. Riprova, oppure scrivi il rapportino a mano")
        raise HTTPException(502, f"Errore trascrizione: {str(e)[:120]}")
    finally:
        try: os.unlink(tmp_path)
        except Exception: pass

    if not testo_originale:
        raise HTTPException(422, "Audio non udibile o troppo corto — riprova")

    testo_finale = testo_originale
    if settings.ANTHROPIC_API_KEY and len(testo_originale.split()) >= 3:
      try:
        import anthropic
        claude = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        LINGUE = {"it":"italiano","ro":"rumeno","en":"inglese","de":"tedesco",
                  "fr":"francese","pl":"polacco","uk":"ucraino"}
        lingua_nome = LINGUE.get(lingua, lingua)
        RIORDINA = (
            f"Sei un assistente che aiuta gli operai di cantiere a comunicare meglio.\n"
            f"Ricevi la trascrizione grezza in {lingua_nome} di un operaio che descrive la sua giornata lavorativa.\n"
            f"Riscrivi il testo nella stessa lingua ({lingua_nome}):\n"
            "- Frasi brevi e chiare\n"
            "- Elimina ripetizioni, esitazioni (uhm, cioè, quindi...) e ridondanze\n"
            "- Mantieni TUTTE le informazioni sul lavoro: cantiere, attività svolte, materiali, problemi\n"
            "- Parole semplici — niente tecnicismi inutili\n"
            + REGOLE_RIORDINO +
            "- NON tradurre, rimani in {lingua}\n\n"
            "Trascrizione grezza:\n{txt}\n\nTesto riordinato:"
        )
        msg_a = claude.messages.create(
            model="claude-haiku-4-5-20251001", max_tokens=4096,
            messages=[{"role":"user","content":RIORDINA.format(txt=testo_originale, lingua=lingua_nome)}])
        testo_riordinato = _pulisci_riordino(msg_a.content[0].text)

        if lingua != "it":
            TRADUCI = (
                f"Traduci in italiano semplice questo testo in {lingua_nome} scritto da un operaio di cantiere.\n"
                "Regole:\n"
                "- Italiano diretto e semplice, come parlerebbe un operaio italiano\n"
                "- Conserva tutti i dettagli: cantiere, attività, materiali, eventuali problemi\n"
                "- Frasi brevi, niente tecnicismi inutili\n"
                "- NON aggiungere informazioni che non ci sono nel testo originale\n"
                + REGOLE_RIORDINO + "\n"
                f"Testo in {lingua_nome}:\n{{txt}}\n\nTraduzione in italiano:"
            )
            msg_b = claude.messages.create(
                model="claude-haiku-4-5-20251001", max_tokens=4096,
                messages=[{"role":"user","content":TRADUCI.format(txt=testo_riordinato)}])
            testo_finale = _pulisci_riordino(msg_b.content[0].text)
        else:
            testo_finale = testo_riordinato
      except Exception as e:
        logger.exception("[trascrivi] Errore Claude reordering — fallback a testo Whisper grezzo")
        testo_finale = testo_originale

    return {"testo": testo_finale, "lingua": lingua}


@router.post("/invia")
async def invia_rapportino(
    # Campi form strutturati
    cantiere_id: Optional[int] = Form(None),
    descrizione_lavori: Optional[str] = Form(None),
    descrizione_extra: Optional[str] = Form(None),
    ore_extra: Optional[float] = Form(None),
    materiale_extra: Optional[str] = Form(None),
    criticita: Optional[str] = Form(None),
    lingua_hint: Optional[str] = Form(None),
    # Audio (alternativo al form)
    audio: UploadFile = File(None),
    # Testo alternativo all'audio
    testo: str = Form(None),
    data_riferimento: Optional[str] = Form(None),
    # Registrazione da parte di un admin PER CONTO di qualcun altro (ignorati se il
    # chiamante non è admin)
    per_conto_id: Optional[int] = Form(None),      # operatore con account
    operatore_nome: Optional[str] = Form(None),    # nome libero (esterno senza account)
    valida_subito: Optional[bool] = Form(False),   # crea subito diario + ore + spese
    # Ritocchi/assistenza su un cantiere già concluso (scelto a mano dall'operatore)
    ritocco: Optional[bool] = Form(False),
    # Foto
    foto_avanzamento: List[UploadFile] = File(default=[]),
    foto_extra: List[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    """Operativo invia rapportino: form strutturato + foto, oppure audio → AI.
    Un admin può registrarlo per conto di un operatore (per_conto_id) o di un esterno
    senza account (operatore_nome), e con valida_subito farlo validare all'istante."""

    is_admin = user.ruolo in RUOLI_ADMIN
    op_id = user.id
    op_nome_libero = None
    if is_admin:
        if per_conto_id:
            u_pc = db.query(Utente).filter(Utente.id == per_conto_id).first()
            if not u_pc:
                raise HTTPException(404, "Operatore non trovato")
            op_id = u_pc.id
        elif operatore_nome and operatore_nome.strip():
            op_nome_libero = operatore_nome.strip()
    else:
        valida_subito = False

    testo_originale = None
    testo_ita = None
    lingua = "it"
    dati_ai = {}

    if audio and audio.filename:
        # ── Modalità vocale: Whisper + Claude ────────────────────────────────
        if not settings.OPENAI_API_KEY:
            raise HTTPException(503, "OpenAI API key non configurata")
        suffix = _suffix_audio(audio)
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(await audio.read()); tmp_path = tmp.name
        if os.path.getsize(tmp_path) < 1024:
            try: os.unlink(tmp_path)
            except Exception: pass
            raise HTTPException(422, "Registrazione vuota o troppo breve — riprova parlando qualche secondo")
        try:
            from openai import OpenAI
            client = OpenAI(api_key=settings.OPENAI_API_KEY)
            whisper_kwargs = {"model": "gpt-4o-transcribe", "file": None, "response_format": "json", "prompt": _whisper_prompt(db)}
            if lingua_hint and lingua_hint != "auto":
                whisper_kwargs["language"] = lingua_hint
            risposta = _trascrivi_con_fallback(client, tmp_path, whisper_kwargs)
            testo_originale = risposta.text.strip()
            lingua = lingua_hint if (lingua_hint and lingua_hint != "auto") else (getattr(risposta, "language", "it") or "it")
        except HTTPException:
            raise
        except Exception as e:
            logger.exception("[invia] Errore Whisper — utente=%s filename=%s", getattr(user, 'id', '?'), audio.filename)
            err_str = str(e).lower()
            if "quota" in err_str or "rate" in err_str or "429" in err_str:
                raise HTTPException(503, "Servizio di trascrizione momentaneamente sovraccarico — riprova tra qualche secondo")
            raise HTTPException(502, f"Errore trascrizione: {str(e)[:120]}")
        finally:
            try: os.unlink(tmp_path)
            except Exception: pass

        if not testo_originale:
            raise HTTPException(422, "Audio non udibile")

        if settings.ANTHROPIC_API_KEY and len(testo_originale.split()) >= 3:
            import anthropic
            claude = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
            LINGUE = {"it":"italiano","ro":"rumeno","en":"inglese","de":"tedesco",
                      "fr":"francese","pl":"polacco","uk":"ucraino"}
            lingua_nome = LINGUE.get(lingua, lingua)

            RIORDINA = (
                f"Ricevi la trascrizione grezza in {lingua_nome} di un operaio di cantiere.\n"
                "Riscrivi nella stessa lingua, in modo chiaro, eliminando ripetizioni.\n"
                + REGOLE_RIORDINO +
                "NON tradurre. Solo testo scorrevole.\n\nTrascrizione:\n{txt}\n\nTesto ordinato:"
            )
            msg_a = claude.messages.create(
                model="claude-haiku-4-5-20251001", max_tokens=4096,
                messages=[{"role":"user","content":RIORDINA.format(txt=testo_originale)}])
            testo_elaborato = _pulisci_riordino(msg_a.content[0].text)

            if lingua != "it":
                TRADUCI = (
                    f"Traduci in italiano questo testo in {lingua_nome} di un operaio di cantiere.\n"
                    "Traduci fedelmente, parole semplici.\n\n"
                    f"Testo:\n{testo_elaborato}\n\nTraduzione:"
                )
                msg_b = claude.messages.create(
                    model="claude-sonnet-4-6", max_tokens=4096,
                    messages=[{"role":"user","content":TRADUCI}])
                testo_ita = _pulisci_riordino(msg_b.content[0].text)
            else:
                testo_ita = testo_elaborato
        else:
            testo_ita = testo_originale

    elif testo:
        testo_originale = _pulisci_riordino(testo)
        testo_ita = testo_originale

    # Estrai dati strutturati dal testo — sia che venga da audio che da testo diretto.
    # Prima questa chiamata girava solo dentro il ramo audio: i rapportini testuali
    # (la maggioranza nell'uso reale) non passavano mai dall'IA, quindi ore/cantiere/
    # criticità scritte nel testo restavano completamente ignorate
    if testo_ita:
        cantieri_attivi = _cantieri_per_match(db)
        cantieri_nomi = [c.nome for c in cantieri_attivi if c.nome]
        dati_ai = _estrai_dati(testo_ita, cantieri_nomi)

    # ── Salva foto ────────────────────────────────────────────────────────────
    foto_av_urls = await _salva_foto_lista(foto_avanzamento, "rapportini/avanzamento")
    foto_ex_urls = await _salva_foto_lista(foto_extra, "rapportini/extra")

    # ── Risolvi cantiere ──────────────────────────────────────────────────────
    multi_cantiere = False
    segmenti_cantieri = None
    e_ritocco = bool(ritocco)
    if not cantiere_id and dati_ai.get("cantiere"):
        cantieri_attivi = _cantieri_per_match(db)
        cantiere_id = _match_cantiere(dati_ai.get("cantiere"), cantieri_attivi)
        # Nessun cantiere aperto corrisponde: forse è un ritocco su un cantiere concluso
        if not cantiere_id:
            cantiere_id = _match_cantiere(dati_ai.get("cantiere"), _cantieri_conclusi(db))

        # Rilevamento multi-cantiere: Claude segnala se il rapportino parla di più cantieri.
        # Se il nome non corrisponde a nessun cantiere attivo, cantiere_id resta null cosi'
        # l'admin lo vede segnalato e sceglie a mano in fase di divisione.
        altri = dati_ai.get("altri_cantieri") or []
        if altri:
            multi_cantiere = True
            segmenti_cantieri = [{
                "cantiere": dati_ai.get("cantiere"),
                "cantiere_id": cantiere_id,
                "ore": dati_ai.get("ore"),
                "testo": dati_ai.get("testo"),
                "lavorazioni": dati_ai.get("lavorazioni") or [],
                "riassunto": dati_ai.get("riassunto"),
            }]
            for alt in altri:
                nome_alt = alt.get("cantiere")
                segmenti_cantieri.append({
                    "cantiere": nome_alt,
                    "cantiere_id": _match_cantiere(nome_alt, cantieri_attivi),
                    "ore": alt.get("ore"),
                    "testo": alt.get("testo"),
                    "lavorazioni": alt.get("lavorazioni") or [],
                    "riassunto": alt.get("riassunto"),
                })

    # ── Crea rapportino ───────────────────────────────────────────────────────
    rapportino = RapportinoOperativo(
        operativo_id      = op_id,
        operatore_nome    = op_nome_libero,
        cantiere_id       = cantiere_id,
        data_lavoro       = data_riferimento or dati_ai.get("data_lavoro") or str(date_today.today()),
        testo_originale   = testo_originale,
        testo_elaborato   = testo_ita,
        testo_italiano    = testo_ita,
        lingua_originale  = lingua,
        cantiere_rilevato = ((dati_ai.get("cantiere") or "")[:300] or None),
        descrizione_lavori = descrizione_lavori or dati_ai.get("descrizione_lavori"),
        foto_avanzamento_urls = foto_av_urls,
        descrizione_extra = descrizione_extra or dati_ai.get("descrizione_extra"),
        foto_extra_urls   = foto_ex_urls,
        ore_extra         = ore_extra or dati_ai.get("ore_extra"),
        materiale_extra   = materiale_extra or dati_ai.get("materiale_extra"),
        ore_lavorate      = dati_ai.get("ore"),
        # Niente colleghi dall'IA: ognuno fa il proprio rapportino (gli esterni senza
        # account con "Per conto di"). L'admin può ancora aggiungerli a mano.
        colleghi_ore      = [],
        extra_preventivo  = dati_ai.get("extra_preventivo") or False,
        extra_preventivo_nota = dati_ai.get("extra_preventivo_nota"),
        lavorazioni       = dati_ai.get("lavorazioni") or [],
        materiali         = dati_ai.get("materiali") or [],
        criticita         = criticita or dati_ai.get("criticita"),
        spese_extra       = dati_ai.get("spese_extra") or [],
        riassunto         = dati_ai.get("riassunto") or (testo_ita or "")[:200],
        stato             = "inviato",
        fuori_cantiere    = cantiere_id is None,
        multi_cantiere    = multi_cantiere,
        segmenti_cantieri = segmenti_cantieri,
    )
    # Ritocco: scelto a mano oppure il cantiere (dettato o selezionato) è già concluso
    if cantiere_id:
        _c_r = db.query(Cantiere).filter(Cantiere.id == cantiere_id).first()
        rapportino.ritocco = e_ritocco or _e_concluso(_c_r)
    db.add(rapportino); db.commit(); db.refresh(rapportino)

    # Registrazione da admin con "valida subito": crea diario + ore + registro all'istante
    if valida_subito and is_admin:
        _esegui_validazione(db, rapportino, cantiere_id, user)
        db.commit(); db.refresh(rapportino)
        return _rap_dict(rapportino, db)

    # Notifica admin (non serve se l'ha inviato un admin)
    if not is_admin:
        try:
            admins = db.query(Utente).filter(Utente.ruolo.in_(["admin","capo_cantiere"])).all()
            from app.routers.notifiche import invia_notifica
            autore = rapportino.operatore_nome or f"{user.nome} {user.cognome}"
            for a in admins:
                invia_notifica(db, [a.id], "📋 Nuovo rapportino",
                               f"{autore}: {rapportino.riassunto[:80]}", url="/rapportini")
        except Exception:
            pass

    return _rap_dict(rapportino, db)


@router.get("/miei")
def miei_rapportini(db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    rs = db.query(RapportinoOperativo).filter(
        RapportinoOperativo.operativo_id == user.id
    ).order_by(RapportinoOperativo.creato_il.desc()).limit(50).all()
    return [_rap_dict(r, db) for r in rs]


@router.get("/da-validare")
def da_validare(db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    rs = db.query(RapportinoOperativo).filter(
        RapportinoOperativo.stato == "inviato"
    ).order_by(RapportinoOperativo.creato_il.desc()).all()
    _recupera_ore_dette(db, rs)
    return [_rap_dict(r, db) for r in rs]


def _recupera_ore_dette(db: Session, rs: list) -> None:
    """Rapportini da validare rimasti senza ore anche se il testo dice "Totale ore 8" o
    "9 ore": le ore si recuperano da sole quando si apre la lista, senza ri-analisi a
    mano. Solo regex, nessuna chiamata IA; tocca solo gli "inviato"."""
    cambiati = 0
    for r in rs:
        if r.stato != "inviato" or r.ore_lavorate or r.multi_cantiere:
            continue
        for t in (r.testo_italiano, r.descrizione_lavori, r.testo_originale):
            v = _durata_ore_detta(t or "")
            if v:
                r.ore_lavorate = v
                cambiati += 1
                break
    if cambiati:
        db.commit()
        logger.info("[ore_dette] ore recuperate su %d rapportini da validare", cambiati)


@router.get("/operatori")
def lista_operatori(db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    """Elenco utenti con ruolo operativo — per abbinare a mano i colleghi citati nei rapportini."""
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    us = _query_operatori(db).filter(Utente.attivo == True).order_by(Utente.cognome, Utente.nome).all()
    return [{"id": u.id, "nome": f"{u.nome} {u.cognome}", "ruolo": str(u.ruolo)} for u in us]


@router.get("/fuori-cantiere")
def fuori_cantiere(db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    rs = db.query(RapportinoOperativo).filter(
        RapportinoOperativo.fuori_cantiere == True,
        RapportinoOperativo.stato.in_(["inviato", "validato"]),
    ).order_by(RapportinoOperativo.creato_il.desc()).all()
    return [_rap_dict(r, db) for r in rs]


def _sostituisci_colleghi_ore(db: Session, r: RapportinoOperativo, cantiere_id: int, data_obj) -> None:
    """Ricrea le righe OreExtra dei colleghi citati nel rapportino (persone che hanno
    lavorato insieme all'operativo ma non hanno inviato un proprio rapportino) — cancella
    quelle vecchie legate a questo diario e le rifà dalla lista aggiornata, così una
    modifica o un rianalizza non lasciano righe duplicate o obsolete. La riga
    dell'operativo stesso (r.ore_extra_id) non viene toccata.

    Se il collega è abbinabile a un operatore reale (utente_id già memorizzato o match
    sul nome), la sua riga ore viene collegata all'utente, valorizzata col suo costo
    orario e riportata anche nel suo registro ore personale (OreLavorate)."""
    from sqlalchemy.orm.attributes import flag_modified
    if not r.diario_id:
        return
    # Righe ore dei colleghi da rifare: quelle di questo diario che NON sono la riga
    # dell'operativo e che non sono referenziate come riga principale di un rapportino
    # (evita ForeignKeyViolation su rapportini_operativi.ore_extra_id)
    ref_ids = {rid for (rid,) in db.query(RapportinoOperativo.ore_extra_id)
               .filter(RapportinoOperativo.ore_extra_id.isnot(None)).all()}
    ref_ids.add(r.ore_extra_id or 0)
    vecchie = db.query(OreExtra).filter(
        OreExtra.diario_id == r.diario_id,
        OreExtra.id.notin_(ref_ids),
    ).all()
    for oe in vecchie:
        if oe.voce_extra_id:            # togli la voce dal computo prima di cancellare la riga
            oe.extra_preventivo = False
            db.flush()
            _sync_voce_extra_ore_safe(db, oe)
        db.delete(oe)
    # Le righe registro-ore-personale dei colleghi legate a questo rapportino
    # (quella dell'operativo, r.ore_lavorate_id, resta)
    db.query(OreLavorate).filter(
        OreLavorate.rapportino_id == r.id,
        OreLavorate.id != (r.ore_lavorate_id or 0),
    ).delete(synchronize_session=False)
    db.flush()

    colleghi_norm = []
    for c in (r.colleghi_ore or []):
        nome = (c.get("nome") or "").strip()
        if not nome:
            continue
        ore_raw = c.get("ore")
        ore = float(ore_raw) if ore_raw else float(r.ore_lavorate or 0)
        if ore <= 0:
            continue
        uid = c.get("utente_id") or _match_operatore(db, nome, cantiere_id)
        u = db.query(Utente).filter(Utente.id == uid).first() if uid else None
        tariffa = _costo_orario(u) if u else 0.0
        c_extra = bool(c.get("extra_preventivo", r.extra_preventivo))
        riga = OreExtra(
            cantiere_id=cantiere_id, diario_id=r.diario_id, operaio_nome=nome,
            utente_id=(u.id if u else None),
            ore=ore, attivita=r.riassunto or "",
            tariffa_oraria=tariffa, totale=round(ore * tariffa, 2),
            data=data_obj, approvato=False, creato_da=r.operativo_id,
            extra_preventivo=c_extra,
            extra_preventivo_nota=(r.extra_preventivo_nota if c_extra else None),
        )
        db.add(riga); db.flush()
        _sync_voce_extra_ore_safe(db, riga)
        # La riga entra sempre nel registro Ore lavorate: se il collega ha un account
        # è collegato a lui, altrimenti (operatore esterno occasionale, "socio") resta
        # come nome libero in operatore_nome — l'importante è che lasci traccia.
        db.add(OreLavorate(
            utente_id=(u.id if u else None),
            operatore_nome=(None if u else nome),
            data=data_obj, ore=ore,
            descrizione=(r.riassunto or "Rapportino di cantiere") + f" — citato da {r.operativo.nome if r.operativo else 'collega'}",
            rapportino_id=r.id,
        ))
        colleghi_norm.append({"nome": nome, "ore": ore_raw, "utente_id": (u.id if u else None), "extra_preventivo": c_extra})

    # Memorizza gli abbinamenti risolti così restano stabili tra una modifica e l'altra
    r.colleghi_ore = colleghi_norm
    flag_modified(r, "colleghi_ore")
    db.flush()


def _registro_ore_fuori_cantiere(db: Session, r: RapportinoOperativo, data_obj) -> None:
    """Registra le ore di un rapportino SENZA cantiere (corsi, ferie, trasferte, lavori
    fuori commessa) nel registro personale Ore lavorate. Non tocca costi cantiere/diario
    (non esistono): serve solo a non perdere le ore. Operativo + eventuali colleghi citati,
    esterni compresi (operatore_nome)."""
    from sqlalchemy.orm.attributes import flag_modified
    # Riga dell'operativo
    if r.ore_lavorate and r.ore_lavorate > 0:
        row = db.query(OreLavorate).filter(OreLavorate.id == r.ore_lavorate_id).first() if r.ore_lavorate_id else None
        if row:
            row.ore = float(r.ore_lavorate)
            row.aggiornato_il = datetime.utcnow()
        else:
            row = OreLavorate(utente_id=(None if r.operatore_nome else r.operativo_id),
                              operatore_nome=r.operatore_nome or None,
                              data=data_obj, ore=float(r.ore_lavorate),
                              descrizione=r.riassunto or "Rapportino (fuori cantiere)", rapportino_id=r.id)
            db.add(row); db.flush()
            r.ore_lavorate_id = row.id
    elif r.ore_lavorate_id:
        vecchia = db.query(OreLavorate).filter(OreLavorate.id == r.ore_lavorate_id).first()
        r.ore_lavorate_id = None
        db.flush()
        if vecchia:
            db.delete(vecchia)

    # Righe dei colleghi citati (rifatte da zero a ogni passaggio)
    db.query(OreLavorate).filter(
        OreLavorate.rapportino_id == r.id,
        OreLavorate.id != (r.ore_lavorate_id or 0),
    ).delete(synchronize_session=False)
    db.flush()

    norm = []
    for c in (r.colleghi_ore or []):
        nome = (c.get("nome") or "").strip()
        if not nome:
            continue
        ore_raw = c.get("ore")
        ore = float(ore_raw) if ore_raw else float(r.ore_lavorate or 0)
        if ore <= 0:
            continue
        uid = c.get("utente_id") or _match_operatore(db, nome, None)
        u = db.query(Utente).filter(Utente.id == uid).first() if uid else None
        db.add(OreLavorate(
            utente_id=(u.id if u else None),
            operatore_nome=(None if u else nome),
            data=data_obj, ore=ore,
            descrizione=(r.riassunto or "Rapportino (fuori cantiere)") + f" — citato da {r.operativo.nome if r.operativo else 'collega'}",
            rapportino_id=r.id,
        ))
        norm.append({"nome": nome, "ore": ore_raw, "utente_id": (u.id if u else None)})
    r.colleghi_ore = norm
    flag_modified(r, "colleghi_ore")
    db.flush()


class ValidaBody(BaseModel):
    cantiere_id: Optional[int] = None
    note_admin: Optional[str] = None
    rifiuta: bool = False
    # Valida lasciandolo FUORI cantiere anche se l'IA l'aveva abbinato a uno
    fuori_cantiere: bool = False
    # Rapportino multi-cantiere validato tutto su UN cantiere: va chiesto esplicitamente,
    # altrimenti le ore degli altri cantieri sparivano senza avviso
    ignora_divisione: bool = False


def _costruisci_testo_diario(r: RapportinoOperativo) -> str:
    """Testo della nota diario a partire dal rapportino — usa sempre descrizione_lavori
    (la versione corretta a mano dall'admin, se c'è) e non la dettatura grezza. Prima le
    lavorazioni elencate non finivano da nessuna parte nel testo/PDF: ora ci sono."""
    testo = r.descrizione_lavori or r.testo_italiano or r.riassunto or ""
    if getattr(r, "ritocco", False):
        testo = "🔧 Ritocco su cantiere concluso\n\n" + testo
    if r.lavorazioni:
        testo += "\n\nLavorazioni: " + ", ".join(r.lavorazioni)
    if r.materiale_extra:
        testo += f"\n\nMateriale extra: {r.materiale_extra}"
    if r.materiali:
        testo += f"\n\nMateriali usati: {', '.join(r.materiali)}"
    if r.criticita:
        testo += f"\n\n⚠️ Criticità/NC: {r.criticita}"
    if r.descrizione_extra:
        testo += f"\n\nExtra: {r.descrizione_extra}"
    return testo


def _crea_diario_da_rapportino(db: Session, r: RapportinoOperativo, cantiere_id: int) -> None:
    """Crea la nota diario nel cantiere a partire dal rapportino e la collega."""
    data_str = r.data_lavoro or str(date_today.today())
    try:
        data_obj = date_today.fromisoformat(data_str)
    except Exception:
        data_obj = date_today.today()

    testo_diario = _costruisci_testo_diario(r)

    # unisci tutte le foto
    tutte_foto = list(r.foto_avanzamento_urls or []) + list(r.foto_extra_urls or [])

    # Costruisce voci_estratte con le ore del rapportino — già segnate come registrate
    # perché le ore vengono imputate automaticamente al cantiere (vedi sotto), senza bisogno
    # che l'admin clicchi "→ Ore" a mano
    # Operatore esterno senza account (registrato da admin) → nome libero, utente_id NULL
    esterno = bool(r.operatore_nome)
    nome_op = r.operatore_nome or ""
    if not nome_op and r.operativo:
        nome_op = f"{r.operativo.nome} {r.operativo.cognome}".strip()
    op_utente_id = None if esterno else r.operativo_id
    voci = []
    if r.ore_lavorate and r.ore_lavorate > 0:
        voci.append({
            "tipo": "ore_extra",
            "operaio": nome_op,
            "ore": float(r.ore_lavorate),
            "attivita": r.riassunto or "",
            "approvato": True,
        })
    for c in (r.colleghi_ore or []):
        nome_collega = (c.get("nome") or "").strip()
        ore_collega = c.get("ore")
        ore_collega = float(ore_collega) if ore_collega else float(r.ore_lavorate or 0)
        if nome_collega and ore_collega > 0:
            voci.append({
                "tipo": "ore_extra",
                "operaio": nome_collega,
                "ore": ore_collega,
                "attivita": r.riassunto or "",
                "approvato": True,
            })

    diario = DiarioGiornaliero(
        cantiere_id       = cantiere_id,
        data              = data_obj,
        autore_id         = r.operativo_id,
        attivita          = testo_diario,
        fonte             = "voce",
        testo_originale   = r.testo_originale,
        lingua_originale  = r.lingua_originale,
        stato_validazione = "pubblicata",
        foto_urls         = tutte_foto,
        voci_estratte     = voci,
        extra_preventivo  = r.extra_preventivo or False,
        extra_preventivo_nota = r.extra_preventivo_nota,
    )
    db.add(diario); db.flush()
    r.diario_id = diario.id

    # Le foto del rapportino entrano anche nell'archivio foto del cantiere (Tab Foto)
    if tutte_foto:
        try:
            from app.routers.diari import _sync_foto_archivio
            _sync_foto_archivio(db, cantiere_id, tutte_foto, autore_id=r.operativo_id, nota="Da rapportino")
        except Exception:
            pass

    # Calcolo automatico ore lavorate → registrazione diretta nella sezione ore del cantiere,
    # valorizzata col costo orario dell'operativo (entra nei costi del cantiere)
    if r.ore_lavorate and r.ore_lavorate > 0:
        tariffa_op = _costo_orario(None if esterno else r.operativo)
        ore_val = float(r.ore_lavorate)
        ore_extra_row = OreExtra(
            cantiere_id    = cantiere_id,
            diario_id      = diario.id,
            operaio_nome   = nome_op or "Operativo",
            utente_id      = op_utente_id,
            ore            = ore_val,
            attivita       = r.riassunto or "",
            tariffa_oraria = tariffa_op,
            totale         = round(ore_val * tariffa_op, 2),
            data           = data_obj,
            approvato      = False,
            extra_preventivo = bool(r.extra_preventivo),
            extra_preventivo_nota = r.extra_preventivo_nota if r.extra_preventivo else None,
            creato_da      = r.operativo_id,
        )
        db.add(ore_extra_row); db.flush()
        r.ore_extra_id = ore_extra_row.id
        _sync_voce_extra_ore_safe(db, ore_extra_row)

        # Aggiorna anche il registro ore personale dell'operativo — così non deve
        # inserirle a mano una seconda volta nella sezione "Ore lavorate"
        ore_personali = OreLavorate(
            utente_id   = op_utente_id,
            operatore_nome = r.operatore_nome or None,
            data        = data_obj,
            ore         = float(r.ore_lavorate),
            descrizione = r.riassunto or "Rapportino di cantiere",
            rapportino_id = r.id,
        )
        db.add(ore_personali); db.flush()
        r.ore_lavorate_id = ore_personali.id

    # Colleghi citati come presenti/al lavoro insieme (senza un proprio rapportino) —
    # anche le loro ore vanno registrate, non solo quelle di chi ha inviato il rapportino
    if r.colleghi_ore:
        _sostituisci_colleghi_ore(db, r, cantiere_id, data_obj)


class AssegnaBody(BaseModel):
    # null = sposta FUORI cantiere (corso, magazzino, ufficio…)
    cantiere_id: Optional[int] = None


@router.get("/cantieri-conclusi")
def lista_cantieri_conclusi(archiviati: bool = False, db: Session = Depends(get_db),
                            user: Utente = Depends(get_current_user)):
    """Cantieri conclusi selezionabili per un rapportino di ritocco. Tutti gli interni li
    vedono: chi torna per un ritocco spesso non è più nel Team di quel cantiere.
    `archiviati=true` (solo admin): anche gli archiviati, per dividere/sistemare
    rapportini vecchi di cantieri già chiusi e archiviati."""
    if str(getattr(user.ruolo, "value", user.ruolo)) in ("cliente", "fornitore"):
        raise HTTPException(403)
    cs = _cantieri_conclusi(db)
    if archiviati and user.ruolo in RUOLI_ADMIN:
        from sqlalchemy import String as _Str
        cs += db.query(Cantiere).filter(Cantiere.stato.cast(_Str) == "archiviato").all()
    cs = sorted(cs, key=lambda c: (c.nome or "").lower())
    return [{"id": c.id, "nome": c.nome} for c in cs]


@router.put("/{rapportino_id}/assegna-cantiere")
def assegna_cantiere_rapportino(
    rapportino_id: int,
    body: AssegnaBody,
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    """Admin: assegna, sposta o toglie il cantiere di un rapportino, in qualsiasi stato
    (da validare o già validato). cantiere_id null = fuori cantiere: diario e ore nei costi
    del vecchio cantiere vengono tolti e le ore restano solo nel registro personale."""
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    r = db.query(RapportinoOperativo).filter(RapportinoOperativo.id == rapportino_id).first()
    if not r: raise HTTPException(404)
    if r.stato == "diviso":
        raise HTTPException(400, "Rapportino già diviso: sposta i singoli pezzi")

    if body.cantiere_id is None:
        if r.stato == "validato":
            _annulla_imputazione(db, r)
        r.cantiere_id = None
        r.fuori_cantiere = True
        r.ritocco = False
        if r.stato == "validato":
            try:
                data_obj = date_today.fromisoformat(r.data_lavoro) if r.data_lavoro else date_today.today()
            except Exception:
                data_obj = date_today.today()
            _registro_ore_fuori_cantiere(db, r, data_obj)
        db.commit()
        return _rap_dict(r, db)

    cantiere = db.query(Cantiere).filter(Cantiere.id == body.cantiere_id).first()
    if not cantiere: raise HTTPException(404, "Cantiere non trovato")

    r.cantiere_id = cantiere.id
    r.fuori_cantiere = False
    r.ritocco = _e_concluso(cantiere)

    if r.diario_id:
        # Sposta la nota diario esistente sul nuovo cantiere
        diario = db.query(DiarioGiornaliero).filter(DiarioGiornaliero.id == r.diario_id).first()
        if diario:
            diario.cantiere_id = cantiere.id
        # Sposta anche le ore già registrate automaticamente, se presenti
        if r.ore_extra_id:
            ore_extra_row = db.query(OreExtra).filter(OreExtra.id == r.ore_extra_id).first()
            if ore_extra_row:
                ore_extra_row.cantiere_id = cantiere.id
        # ...comprese quelle dei colleghi, legate allo stesso diario
        if r.diario_id:
            db.query(OreExtra).filter(
                OreExtra.diario_id == r.diario_id,
                OreExtra.id != (r.ore_extra_id or 0),
            ).update({"cantiere_id": cantiere.id}, synchronize_session=False)
    elif r.stato == "validato":
        # Rapportino validato senza diario (era fuori cantiere): le ore erano già a
        # registro come "senza cantiere" — ripuliscile, le rifà _crea_diario col cantiere
        db.query(OreLavorate).filter(OreLavorate.rapportino_id == r.id).delete(synchronize_session=False)
        r.ore_lavorate_id = None
        db.flush()
        _crea_diario_da_rapportino(db, r, cantiere.id)

    db.commit()
    return _rap_dict(r, db)


class CollegaOre(BaseModel):
    nome: str
    ore: Optional[float] = None
    utente_id: Optional[int] = None


class ModificaBody(BaseModel):
    testo_italiano: Optional[str] = None
    descrizione_lavori: Optional[str] = None
    descrizione_extra: Optional[str] = None
    riassunto: Optional[str] = None
    ore_lavorate: Optional[float] = None
    ore_extra: Optional[float] = None
    materiale_extra: Optional[str] = None
    lavorazioni: Optional[List[str]] = None
    materiali: Optional[List[str]] = None
    criticita: Optional[str] = None
    colleghi_ore: Optional[List[CollegaOre]] = None
    extra_preventivo: Optional[bool] = None
    extra_preventivo_nota: Optional[str] = None
    data_lavoro: Optional[str] = None   # YYYY-MM-DD — giorno a cui si riferisce il rapportino


def _sposta_data_rapportino(db: Session, r: RapportinoOperativo, nuova_data: str) -> None:
    """Correzione manuale della data del rapportino (registrato sul giorno sbagliato): se
    è già validato sposta anche tutto ciò che ne è nato — nota diario (una per
    rapportino), righe ore nei costi cantiere (operativo, colleghi, viaggio) e registro
    ore personale — così niente resta agganciato al giorno vecchio."""
    data_obj = date_today.fromisoformat(nuova_data)
    r.data_lavoro = nuova_data
    if r.diario_id:
        diario = db.query(DiarioGiornaliero).filter(DiarioGiornaliero.id == r.diario_id).first()
        if diario:
            diario.data = data_obj
        for oe in db.query(OreExtra).filter(OreExtra.diario_id == r.diario_id).all():
            oe.data = data_obj
    if r.ore_extra_id:
        oe = db.query(OreExtra).filter(OreExtra.id == r.ore_extra_id).first()
        if oe:
            oe.data = data_obj
    for ol in db.query(OreLavorate).filter(OreLavorate.rapportino_id == r.id).all():
        ol.data = data_obj
    if r.ore_lavorate_id:
        ol = db.query(OreLavorate).filter(OreLavorate.id == r.ore_lavorate_id).first()
        if ol:
            ol.data = data_obj


@router.put("/{rapportino_id}")
def modifica_rapportino(
    rapportino_id: int,
    body: ModificaBody,
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    """Admin: corregge il testo/ore/lavorazioni di un rapportino (es. errori di trascrizione).
    Se già validato, aggiorna anche la nota diario e le ore registrate automaticamente."""
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    r = db.query(RapportinoOperativo).filter(RapportinoOperativo.id == rapportino_id).first()
    if not r: raise HTTPException(404)
    if r.stato == "diviso":
        raise HTTPException(400, "Rapportino già diviso: modifica i rapportini creati dalla divisione")

    dati = body.model_dump(exclude_unset=True)
    if dati.get("data_lavoro") and dati["data_lavoro"] != r.data_lavoro:
        try:
            date_today.fromisoformat(dati["data_lavoro"])
        except ValueError:
            raise HTTPException(400, "Data non valida")
        _sposta_data_rapportino(db, r, dati["data_lavoro"])
    for campo in ("testo_italiano", "descrizione_lavori", "descrizione_extra", "riassunto",
                  "ore_lavorate", "ore_extra", "materiale_extra", "lavorazioni", "materiali", "criticita",
                  "colleghi_ore", "extra_preventivo", "extra_preventivo_nota"):
        if campo in dati:
            setattr(r, campo, dati[campo])

    # Tiene allineata la nota diario già pubblicata, se esiste
    if r.diario_id:
        diario = db.query(DiarioGiornaliero).filter(DiarioGiornaliero.id == r.diario_id).first()
        if diario:
            diario.attivita = _costruisci_testo_diario(r)
            diario.extra_preventivo = r.extra_preventivo or False
            diario.extra_preventivo_nota = r.extra_preventivo_nota

    # Se le ore sono cambiate e c'era già una registrazione automatica, aggiornala
    if "ore_lavorate" in dati and r.ore_extra_id:
        ore_extra_row = db.query(OreExtra).filter(OreExtra.id == r.ore_extra_id).first()
        if ore_extra_row:
            if r.ore_lavorate and r.ore_lavorate > 0:
                tariffa = ore_extra_row.tariffa_oraria or _costo_orario(r.operativo)
                ore_extra_row.ore = float(r.ore_lavorate)
                ore_extra_row.tariffa_oraria = tariffa
                if not r.operatore_nome:
                    ore_extra_row.utente_id = ore_extra_row.utente_id or r.operativo_id
                ore_extra_row.totale = round(ore_extra_row.ore * tariffa, 2)
            else:
                r.ore_extra_id = None
                db.flush()   # scrivi il NULL prima di cancellare la riga referenziata (FK)
                db.delete(ore_extra_row)

    if "ore_lavorate" in dati and r.ore_lavorate_id:
        ore_personali = db.query(OreLavorate).filter(OreLavorate.id == r.ore_lavorate_id).first()
        if ore_personali:
            if r.ore_lavorate and r.ore_lavorate > 0:
                ore_personali.ore = float(r.ore_lavorate)
                ore_personali.aggiornato_il = datetime.utcnow()
            else:
                r.ore_lavorate_id = None
                db.flush()
                db.delete(ore_personali)

    # Colleghi citati come presenti/al lavoro insieme — ricrea le loro righe ore se la
    # lista o le ore di riferimento sono cambiate (i colleghi senza ore proprie ereditano
    # le ore_lavorate del rapportino)
    _tocca_ore = ("colleghi_ore" in dati or "ore_lavorate" in dati or "riassunto" in dati)
    if _tocca_ore and r.diario_id and r.cantiere_id and r.colleghi_ore:
        try:
            data_obj = date_today.fromisoformat(r.data_lavoro) if r.data_lavoro else date_today.today()
        except Exception:
            data_obj = date_today.today()
        _sostituisci_colleghi_ore(db, r, r.cantiere_id, data_obj)
    elif _tocca_ore and r.stato == "validato" and not r.cantiere_id:
        try:
            data_obj = date_today.fromisoformat(r.data_lavoro) if r.data_lavoro else date_today.today()
        except Exception:
            data_obj = date_today.today()
        _registro_ore_fuori_cantiere(db, r, data_obj)

    db.commit()
    return _rap_dict(r, db)


class MaterialeSpesaBody(BaseModel):
    materiale: str
    importo: float
    fornitore: Optional[str] = None
    data: Optional[str] = None   # YYYY-MM-DD; default = data_lavoro del rapportino


@router.post("/{rapportino_id}/materiale-spesa")
def materiale_in_spesa(
    rapportino_id: int,
    body: MaterialeSpesaBody,
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    """Admin: registra un materiale del rapportino come Spesa del cantiere collegato.
    Tiene traccia in materiali_spese così il materiale non viene ri-contabilizzato."""
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    r = db.query(RapportinoOperativo).filter(RapportinoOperativo.id == rapportino_id).first()
    if not r:
        raise HTTPException(404)
    if not r.cantiere_id:
        raise HTTPException(400, "Assegna prima il rapportino a un cantiere")

    materiale = (body.materiale or "").strip()
    if not materiale:
        raise HTTPException(422, "Materiale mancante")
    if body.importo is None or body.importo < 0:
        raise HTTPException(422, "Importo non valido")

    from app.models.economico import Spesa
    from sqlalchemy.orm.attributes import flag_modified

    data_spesa = None
    for src in (body.data, r.data_lavoro):
        if src:
            try:
                data_spesa = date_today.fromisoformat(src)
                break
            except Exception:
                pass

    autore = f"{r.operativo.nome} {r.operativo.cognome}".strip() if r.operativo else "operativo"
    nota = f"Da rapportino #{r.id} di {autore}"
    if r.data_lavoro:
        nota += f" del {r.data_lavoro}"

    s = Spesa(
        cantiere_id=r.cantiere_id,
        descrizione=materiale,
        fornitore=((body.fornitore or "").strip() or None),
        categoria="materiali",
        importo=float(body.importo),
        data=data_spesa,
        note=nota,
        creato_da=user.id,
    )
    db.add(s)
    db.flush()

    riga = {"materiale": materiale, "spesa_id": s.id, "importo": float(body.importo)}
    r.materiali_spese = list(r.materiali_spese or []) + [riga]
    flag_modified(r, "materiali_spese")
    db.commit()
    db.refresh(r)

    try:
        notifica_cantiere(db, r.cantiere_id,
            ruoli=["admin", "direzione_lavori"],
            titolo="🧾 Spesa da rapportino",
            corpo=f"{materiale} — €{float(body.importo):.2f} (rapportino #{r.id})",
            escludi_id=user.id,
            url=f"/cantieri/{r.cantiere_id}#economia",
        )
    except Exception:
        pass

    return _rap_dict(r, db)


@router.put("/{rapportino_id}/rianalizza")
def rianalizza_rapportino(
    rapportino_id: int,
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    """Admin: rilancia il testo già registrato nell'estrazione IA aggiornata (matching cantiere
    migliorato, rilevamento multi-cantiere con testo diviso per segmento) — per sistemare i
    rapportini vecchi (estratti col prompt precedente) senza doverli ricorreggere a mano."""
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    r = db.query(RapportinoOperativo).filter(RapportinoOperativo.id == rapportino_id).first()
    if not r: raise HTTPException(404)
    # testo_italiano (il racconto completo originale) prima di descrizione_lavori: quest'ultimo
    # può essere un riassunto breve — scritto a mano dall'operativo nel form strutturato, o
    # generato da una ri-analisi precedente — e usarlo come sorgente principale fa perdere
    # dettagli (ore, nome cantiere) ad ogni ri-analisi successiva invece di ripartire sempre
    # dal racconto più ricco, che questa funzione non modifica mai
    testo_base = r.testo_italiano or r.descrizione_lavori
    if not testo_base:
        raise HTTPException(400, "Nessun testo da rianalizzare")
    if r.stato == "diviso":
        raise HTTPException(400, "Rapportino già diviso")

    cantieri_attivi = _cantieri_per_match(db)
    cantieri_nomi = [c.nome for c in cantieri_attivi if c.nome]
    dati = _estrai_dati(testo_base, cantieri_nomi)

    # Troncato a 300 char: la colonna è VARCHAR(300) e il nome rilevato dall'AI (specie
    # ri-analizzando testo_italiano, il racconto più ricco) può superare il limite e far
    # fallire il commit con un errore DB non gestito
    r.cantiere_rilevato = (dati.get("cantiere") or "")[:300] or None
    # Non-distruttivo: se la ri-analisi non trova ore non cancellare quelle
    # già registrate (spesso il testo ri-analizzato è un riassunto più povero dell'originale)
    if dati.get("ore"):
        r.ore_lavorate = dati.get("ore")
    r.lavorazioni = dati.get("lavorazioni") or []
    r.materiali = dati.get("materiali") or []
    r.criticita = dati.get("criticita")
    r.spese_extra = dati.get("spese_extra") or []
    # colleghi_ore NON viene toccato: l'IA non li estrae più, restano quelli storici
    # o aggiunti a mano dall'admin
    r.extra_preventivo = dati.get("extra_preventivo") or False
    r.extra_preventivo_nota = dati.get("extra_preventivo_nota")
    r.riassunto = dati.get("riassunto") or r.riassunto
    if dati.get("descrizione_lavori"):
        r.descrizione_lavori = dati.get("descrizione_lavori")

    altri = dati.get("altri_cantieri") or []
    if altri:
        cantiere_id_primario = r.cantiere_id or _match_cantiere(dati.get("cantiere"), cantieri_attivi)
        r.multi_cantiere = True
        segmenti = [{
            "cantiere": dati.get("cantiere"), "cantiere_id": cantiere_id_primario,
            "ore": dati.get("ore"), "testo": dati.get("testo"),
            "lavorazioni": dati.get("lavorazioni") or [], "riassunto": dati.get("riassunto"),
        }]
        for alt in altri:
            nome_alt = alt.get("cantiere")
            segmenti.append({
                "cantiere": nome_alt, "cantiere_id": _match_cantiere(nome_alt, cantieri_attivi),
                "ore": alt.get("ore"), "testo": alt.get("testo"),
                "lavorazioni": alt.get("lavorazioni") or [], "riassunto": alt.get("riassunto"),
            })
        r.segmenti_cantieri = segmenti
    else:
        r.multi_cantiere = False
        r.segmenti_cantieri = None

    # Se non aveva ancora un cantiere assegnato, prova il match migliorato — non tocca invece
    # un cantiere già assegnato (validazione manuale o precedente), per non disfare correzioni fatte
    if r.fuori_cantiere or not r.cantiere_id:
        match = _match_cantiere(dati.get("cantiere"), cantieri_attivi)
        if match:
            r.cantiere_id = match
            r.fuori_cantiere = False

    # Se le ore sono cambiate e c'era già una registrazione automatica, aggiornala; se il
    # rapportino era già validato ma non aveva ancora ore registrate (dati vecchi, da prima
    # che questa automazione esistesse) e ora ne emergono, le crea ora invece di lasciarle perse
    nome_op = r.operatore_nome or (f"{r.operativo.nome} {r.operativo.cognome}".strip() if r.operativo else "Operativo")
    try:
        data_obj = date_today.fromisoformat(r.data_lavoro) if r.data_lavoro else date_today.today()
    except Exception:
        data_obj = date_today.today()

    # Aggiorna la riga ore dell'operativo SOLO se ci sono ore valide — non cancellarla
    # se la ri-analisi non le ha trovate
    if r.ore_lavorate and r.ore_lavorate > 0:
        ore_extra_row = db.query(OreExtra).filter(OreExtra.id == r.ore_extra_id).first() if r.ore_extra_id else None
        tariffa = (ore_extra_row.tariffa_oraria if ore_extra_row and ore_extra_row.tariffa_oraria else _costo_orario(r.operativo))
        if ore_extra_row:
            ore_extra_row.ore = float(r.ore_lavorate)
            ore_extra_row.tariffa_oraria = tariffa
            if not r.operatore_nome:
                ore_extra_row.utente_id = ore_extra_row.utente_id or r.operativo_id
            ore_extra_row.totale = round(ore_extra_row.ore * tariffa, 2)
        elif r.diario_id and r.cantiere_id:
            ore_extra_row = OreExtra(
                cantiere_id=r.cantiere_id, diario_id=r.diario_id, operaio_nome=nome_op,
                utente_id=(None if r.operatore_nome else r.operativo_id),
                ore=float(r.ore_lavorate), attivita=r.riassunto or "", tariffa_oraria=tariffa,
                totale=round(float(r.ore_lavorate) * tariffa, 2), data=data_obj,
                approvato=False, creato_da=r.operativo_id,
            )
            db.add(ore_extra_row); db.flush()
            r.ore_extra_id = ore_extra_row.id

        ore_personali = db.query(OreLavorate).filter(OreLavorate.id == r.ore_lavorate_id).first() if r.ore_lavorate_id else None
        if ore_personali:
            ore_personali.ore = float(r.ore_lavorate)
            ore_personali.aggiornato_il = datetime.utcnow()
        elif r.stato == "validato":
            # anche i rapportini senza cantiere (fuori commessa) lasciano traccia nel registro
            ore_personali = OreLavorate(
                utente_id=(None if r.operatore_nome else r.operativo_id),
                operatore_nome=r.operatore_nome or None,
                data=data_obj, ore=float(r.ore_lavorate),
                descrizione=r.riassunto or "Rapportino di cantiere", rapportino_id=r.id,
            )
            db.add(ore_personali); db.flush()
            r.ore_lavorate_id = ore_personali.id

    if r.diario_id and r.cantiere_id:
        _sostituisci_colleghi_ore(db, r, r.cantiere_id, data_obj)
    elif r.stato == "validato" and not r.cantiere_id:
        _registro_ore_fuori_cantiere(db, r, data_obj)

    db.commit()
    return _rap_dict(r, db)


class SegmentoDividi(BaseModel):
    # None = questa parte resta FUORI CANTIERE (es. lavoro presso un cliente che non è un
    # cantiere aperto): diventa un rapportino senza cantiere, ore solo nel registro personale
    cantiere_id: Optional[int] = None
    cantiere: Optional[str] = None   # nome citato, conservato per le parti fuori cantiere
    testo: Optional[str] = None
    ore: Optional[float] = None
    lavorazioni: Optional[List[str]] = []
    materiali: Optional[List[str]] = []
    riassunto: Optional[str] = None
    # Foto che vanno a QUESTO cantiere (scelte dall'admin nel pannello). Prima ogni
    # parte riceveva tutte le foto del rapportino → finivano in tutti i cantieri
    foto_urls: Optional[List[str]] = None
    foto_extra_urls: Optional[List[str]] = None


def _foto_per_segmento(r, segmenti) -> list[tuple[list, list]]:
    """(foto avanzamento, foto extra) per ogni parte della divisione.
    Se l'admin le ha assegnate si usa la sua scelta (solo foto davvero del rapportino,
    ognuna a un solo cantiere); altrimenti vanno tutte alla prima parte, come il testo."""
    av = list(r.foto_avanzamento_urls or [])
    ex = list(r.foto_extra_urls or [])
    if not any(sg.foto_urls is not None or sg.foto_extra_urls is not None for sg in segmenti):
        return [(av, ex) if i == 0 else ([], []) for i in range(len(segmenti))]
    usate: set[str] = set()
    esito = []
    for sg in segmenti:
        a = [u for u in (sg.foto_urls or []) if u in av and u not in usate]
        usate.update(a)
        e = [u for u in (sg.foto_extra_urls or []) if u in ex and u not in usate]
        usate.update(e)
        esito.append((a, e))
    return esito


def _annulla_imputazione(db: Session, r: RapportinoOperativo) -> None:
    """Toglie quanto creato in automatico dalla validazione (nota diario, ore nei costi del
    cantiere, righe del registro ore personale). Prima si azzerano i riferimenti sul
    rapportino (flush), poi si cancellano le righe, per non violare le chiavi esterne."""
    vecchio_ore_extra_id = r.ore_extra_id
    vecchio_diario_id = r.diario_id
    r.ore_extra_id = None
    r.ore_lavorate_id = None
    r.diario_id = None
    db.flush()
    if vecchio_ore_extra_id:
        vecchie_ore = db.query(OreExtra).filter(OreExtra.id == vecchio_ore_extra_id).first()
        if vecchie_ore:
            db.delete(vecchie_ore)
    if vecchio_diario_id:
        # ore dei colleghi e viaggio legate alla stessa nota diario
        db.query(OreExtra).filter(OreExtra.diario_id == vecchio_diario_id).delete(synchronize_session=False)
    # tutte le righe registro-ore di questo rapportino (operativo + colleghi, anche
    # quelle create quando era "fuori cantiere")
    db.query(OreLavorate).filter(OreLavorate.rapportino_id == r.id).delete(synchronize_session=False)
    if vecchio_diario_id:
        vecchio_diario = db.query(DiarioGiornaliero).filter(DiarioGiornaliero.id == vecchio_diario_id).first()
        if vecchio_diario:
            db.delete(vecchio_diario)
    db.flush()


@router.put("/{rapportino_id}/dividi")
def dividi_rapportino(
    rapportino_id: int,
    segmenti: List[SegmentoDividi],
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    """Admin: divide un rapportino multi-cantiere in un rapportino distinto per ciascun
    cantiere indicato — ognuno segue poi il normale flusso di validazione (diario + ore).
    Se il rapportino era già validato, elimina prima la nota diario e le ore registrate
    sotto il cantiere sbagliato (quello unico rilevato), per non contarle due volte."""
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    if not segmenti:
        raise HTTPException(400, "Indica almeno un cantiere")
    r = db.query(RapportinoOperativo).filter(RapportinoOperativo.id == rapportino_id).first()
    if not r: raise HTTPException(404)
    if r.stato == "diviso":
        raise HTTPException(400, "Rapportino già diviso")

    # Ripulisce diario/ore create in automatico dalla validazione precedente (se c'era)
    _annulla_imputazione(db, r)

    foto_seg = _foto_per_segmento(r, segmenti)
    creati = []
    for i, seg in enumerate(segmenti):
        cantiere = None
        if seg.cantiere_id is not None:
            cantiere = db.query(Cantiere).filter(Cantiere.id == seg.cantiere_id).first()
            if not cantiere:
                raise HTTPException(404, f"Cantiere non trovato (segmento {i + 1})")

        # Testo specifico per questo cantiere: se l'admin l'ha scritto/incollato nel pannello
        # di divisione si usa quello, altrimenti il testo completo va solo sul primo segmento
        # (di default) e gli altri restano vuoti — così il rapportino NON viene duplicato
        # per intero su ogni cantiere, va effettivamente diviso
        testo_seg = (seg.testo or "").strip()
        if not testo_seg and i == 0:
            testo_seg = r.descrizione_lavori or r.testo_italiano or ""

        nuovo = RapportinoOperativo(
            operativo_id       = r.operativo_id,
            operatore_nome     = r.operatore_nome,
            cantiere_id        = cantiere.id if cantiere else None,
            data_lavoro        = r.data_lavoro,
            testo_originale    = r.testo_originale,
            testo_elaborato    = testo_seg,
            testo_italiano     = testo_seg,
            lingua_originale   = r.lingua_originale,
            cantiere_rilevato  = (cantiere.nome if cantiere else ((seg.cantiere or "").strip()[:300] or None)),
            descrizione_lavori = testo_seg,
            foto_avanzamento_urls = foto_seg[i][0],
            descrizione_extra  = r.descrizione_extra if i == 0 else None,
            foto_extra_urls    = foto_seg[i][1],
            ore_extra          = r.ore_extra if i == 0 else None,
            materiale_extra    = r.materiale_extra if i == 0 else None,
            ore_lavorate       = seg.ore,
            lavorazioni        = seg.lavorazioni or [],
            materiali          = seg.materiali or [],
            criticita          = r.criticita if i == 0 else None,
            spese_extra        = r.spese_extra if i == 0 else [],
            riassunto          = seg.riassunto or (testo_seg[:200] if testo_seg else r.riassunto),
            stato              = "inviato",
            fuori_cantiere     = cantiere is None,
        )
        db.add(nuovo)
        creati.append(nuovo)

    db.flush()
    r.stato = "diviso"
    r.note_admin = f"Diviso in {len(creati)} rapportini: " + ", ".join(f"#{n.id}" for n in creati)
    db.commit()
    return [_rap_dict(n, db) for n in creati]


def _esegui_validazione(db: Session, r: RapportinoOperativo, cantiere_id: Optional[int],
                        user: Utente, note_admin: Optional[str] = None) -> None:
    """Porta un rapportino a "validato": assegna il cantiere, crea la nota diario + le
    ore nei costi cantiere (o solo il registro personale se fuori cantiere), marca
    validato_da/il. Non fa commit — lo fa il chiamante. Condiviso tra l'endpoint
    /valida e la registrazione da admin con valida_subito."""
    r.cantiere_id = cantiere_id
    r.fuori_cantiere = cantiere_id is None
    if cantiere_id:
        c_val = db.query(Cantiere).filter(Cantiere.id == cantiere_id).first()
        r.ritocco = bool(getattr(r, "ritocco", False)) or _e_concluso(c_val)
    else:
        r.ritocco = False

    if cantiere_id:
        _crea_diario_da_rapportino(db, r, cantiere_id)
    else:
        try:
            data_obj = date_today.fromisoformat(r.data_lavoro) if r.data_lavoro else date_today.today()
        except Exception:
            data_obj = date_today.today()
        _registro_ore_fuori_cantiere(db, r, data_obj)

    r.stato = "validato"
    if note_admin is not None:
        r.note_admin = note_admin
    r.validato_da_id = user.id
    r.validato_il = datetime.utcnow()


@router.put("/{rapportino_id}/valida")
def valida_rapportino(
    rapportino_id: int,
    body: ValidaBody,
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403)
    r = db.query(RapportinoOperativo).filter(RapportinoOperativo.id == rapportino_id).first()
    if not r: raise HTTPException(404)

    if body.rifiuta:
        r.stato = "rifiutato"
        r.note_admin = body.note_admin
        r.validato_da_id = user.id
        r.validato_il = datetime.utcnow()
        db.commit()
        return _rap_dict(r, db)

    if r.multi_cantiere and len(r.segmenti_cantieri or []) >= 2 and not body.ignora_divisione:
        raise HTTPException(409, "Questo rapportino parla di più cantieri: usa «Dividi per cantiere», "
                                 "altrimenti le ore degli altri cantieri vanno perse")

    cid = None if body.fuori_cantiere else (body.cantiere_id or r.cantiere_id)
    _esegui_validazione(db, r, cid, user, note_admin=body.note_admin)
    db.commit()

    try:
        from app.routers.notifiche import invia_notifica
        msg = "✅ Rapportino validato"
        invia_notifica(db, [r.operativo_id], msg, body.note_admin or "")
    except Exception:
        pass

    return _rap_dict(r, db)


@router.delete("/{rapportino_id}")
def elimina_rapportino(
    rapportino_id: int,
    db: Session = Depends(get_db),
    user: Utente = Depends(get_current_user),
):
    """Admin: elimina un rapportino."""
    if user.ruolo not in RUOLI_ADMIN:
        raise HTTPException(403, "Non autorizzato")
    r = db.query(RapportinoOperativo).filter(RapportinoOperativo.id == rapportino_id).first()
    if not r:
        # Già eliminato (doppio click, lista non ancora aggiornata): l'obiettivo è raggiunto
        return {"ok": True, "gia_eliminato": True}
    db.delete(r)
    db.commit()
    return {"ok": True}


@router.get("")
def lista_rapportini(pagina: Optional[int] = None, per_pagina: int = 10,
                     db: Session = Depends(get_db), user: Utente = Depends(get_current_user)):
    # Con ?pagina=N (da 1): una pagina di "Tutti" su tutto lo storico, con il totale.
    # Prepara solo i 10 rapportini mostrati invece di 100 (foto comprese).
    if pagina is not None and user.ruolo in RUOLI_ADMIN:
        per_pagina = max(1, min(per_pagina, 50))
        pagina = max(1, pagina)
        base = db.query(RapportinoOperativo)
        totale = base.count()
        rs = (base.order_by(RapportinoOperativo.creato_il.desc(), RapportinoOperativo.id.desc())
                  .offset((pagina - 1) * per_pagina).limit(per_pagina).all())
        return {"elementi": [_rap_dict(r, db) for r in rs], "totale": totale,
                "pagina": pagina, "per_pagina": per_pagina}
    if user.ruolo in RUOLI_ADMIN:
        rs = db.query(RapportinoOperativo).order_by(
            RapportinoOperativo.creato_il.desc()).limit(100).all()
    else:
        rs = db.query(RapportinoOperativo).filter(
            RapportinoOperativo.operativo_id == user.id
        ).order_by(RapportinoOperativo.creato_il.desc()).limit(50).all()
    return [_rap_dict(r, db) for r in rs]
