"""Orario di inizio del turno nel Gantt operatori (vuoto = standard 07:30 al mattino).

revision = "0027_ora_inizio_turno"
down_revision = "0026_profilo_foto_qualifica"
"""
import sqlalchemy as sa
from alembic import op

revision = "0027_ora_inizio_turno"
down_revision = "0026_profilo_foto_qualifica"
branch_labels = None
depends_on = None


def upgrade():
    colonne = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("assegnazioni_operatore")}
    if "ora_inizio" not in colonne:
        op.add_column("assegnazioni_operatore", sa.Column("ora_inizio", sa.String(5), nullable=True))


def downgrade():
    op.drop_column("assegnazioni_operatore", "ora_inizio")
