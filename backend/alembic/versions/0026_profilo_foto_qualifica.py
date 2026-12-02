"""Profilo utente: foto profilo e qualifica (mostrata ai clienti nei contatti utili).

revision = "0026_profilo_foto_qualifica"
down_revision = "0025_team_contatto_cliente"
"""
import sqlalchemy as sa
from alembic import op

revision = "0026_profilo_foto_qualifica"
down_revision = "0025_team_contatto_cliente"
branch_labels = None
depends_on = None


def upgrade():
    insp = sa.inspect(op.get_bind())
    colonne = {c["name"] for c in insp.get_columns("utenti")}
    if "foto_url" not in colonne:
        op.add_column("utenti", sa.Column("foto_url", sa.String(500), nullable=True))
    if "qualifica" not in colonne:
        op.add_column("utenti", sa.Column("qualifica", sa.String(80), nullable=True))


def downgrade():
    op.drop_column("utenti", "qualifica")
    op.drop_column("utenti", "foto_url")
