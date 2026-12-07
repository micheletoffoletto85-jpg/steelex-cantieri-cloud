"""Rapportini: ore divise per lavorazione (voci del computo), dichiarate dall'operatore.

Nelle giornate miste non si sapeva su cosa erano andate le ore: l'incidenza
di una lavorazione (es. rasatura a calce) era solo una stima. Ora dopo l'invio l'operatore conferma (o corregge) la
divisione proposta: {"cantiere_id", "confermate", "da", "righe": [{chiave, titolo, ore}]}.

revision = "0028_ore_lavorazioni_rapportino"
down_revision = "0027_ora_inizio_turno"
"""
import sqlalchemy as sa
from alembic import op

revision = "0028_ore_lavorazioni_rapportino"
down_revision = "0027_ora_inizio_turno"
branch_labels = None
depends_on = None


def upgrade():
    colonne = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("rapportini_operativi")}
    if "ore_voci" not in colonne:
        op.add_column("rapportini_operativi", sa.Column("ore_voci", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("rapportini_operativi", "ore_voci")
