"""Ore dette nel racconto del rapportino, lette dal codice quando l'IA non le riporta.
Casi presi dai rapportini reali rimasti senza ore in validazione (ottobre 2026)."""
import os

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:1/test")
os.environ.setdefault("SECRET_KEY", "x" * 40)

from app.routers.rapportini import _durata_ore_detta  # noqa: E402


@pytest.mark.parametrize("testo,ore", [
    ("Show room cattane;9 ore  tinteggiatura smalto nero. ,pulizia", 9),
    ("Oggi nove ore brendola, noleggio piattaforma, acquisto materiali.", 9),
    ("Cantiere Giacomo Baron; nove ore di lavoro +30 minuti ritornomascheratura", 9),
    ("Cantiere uffici, finitura con tinteggiatura. Totale ore quattro.", 4),
    ("Stuccatura e pulizia. Totale ore 8. Carico scarico furgoni in magazzino un'ora.", 8),
    ("Otto ore trenta di protezione superfici. Pulizia del cantiere.", 8.5),
    ("Oggi ufficio due ore, impostazioni controsoffitto, magazzino sei ore, divisione materiali.", 8),
    ("Mattina 4 ore al cantiere Rossi, pomeriggio 3 ore in magazzino.", 7),
    ("Tinteggiatura prima mano. Totale 7 ore. Ho fatto una riunione di un'ora con Michele. Totale 8 ore.", 8),
    ("Cantiere Alex Pigato. Ho lavorato sette ore con l'aiuto di Enrico che ha fatto cinque ore.", 7),
    ("Cantiere Alex Pigato. 9 ore. Stuccatura. Un'ora con Fabio di lato: apertura fori.", 9),
    ("**Ore lavorate:** 8 ore e 30\n**Tempo viaggio:** 1 ora e 30 (andata e ritorno)", 8.5),
])
def test_durata_riconosciuta(testo, ore):
    assert _durata_ore_detta(testo) == ore


@pytest.mark.parametrize("testo", [
    "Oggi al cantiere Galegaro ho montato la struttura Steel Frame a partire dalle 10:30.",
    "Direzione magazzino e scarico materiale.",
    "**Tempo impiegato:**\n- Viaggio andata e ritorno: 1 ora",
    "Andata e ritorno (1 ora e 45 minuti).",
    "Arrivato alle 8 ore circa, montaggio pareti.",
])
def test_nessuna_durata_di_lavoro(testo):
    assert _durata_ore_detta(testo) is None


# Fasce orarie sommate dal codice (port FR): il viaggio detto a parte non blocca la somma
@pytest.mark.parametrize("testo,ore", [
    ("Cantiere Steelex S.R.L.: dalle 7:00 alle 12:00 dalle 13:00 alle 16:00+ 1,5 ore tragitto ritorno, "
     "applicazione pannelli cappotto esterno", 8),
    ("dalle 7:30 alle 12 e dalle 13 alle 17, mezz'ora di viaggio", 8.5),
    ("Dalle 9:30 a 12:00 showroom, poi dalle 13:00 alle 16:30 showroom.", 6),
    ("dalle 7:15 alle 12:00 dalle 13:00 alle 16:45, un quarto d'ora di viaggio", 8.5),
    ("dalle 7 alle 12 dalle 13 alle 17, 45 minuti di ritorno", 9),
])
def test_fasce_con_viaggio_sommate_dal_codice(testo, ore):
    from app.routers.rapportini import _ore_da_intervalli
    assert _ore_da_intervalli(testo) == ore


@pytest.mark.parametrize("testo", [
    "dalle 7 alle 17, 8 ore di lavoro",
    "dalle 7 alle 17 con un'ora di pausa",
    "dalle 7:30 alle 12:00 e dalle 17:00 +0,5 ore tragitto",
])
def test_fasce_con_durate_di_lavoro_restano_all_ia(testo):
    from app.routers.rapportini import _ore_da_intervalli
    assert _ore_da_intervalli(testo) is None
