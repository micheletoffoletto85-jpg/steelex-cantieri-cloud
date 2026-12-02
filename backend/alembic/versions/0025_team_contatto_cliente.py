"""Team cantiere: membro scelto come "contatto utile" per il cliente.

revision = "0025_team_contatto_cliente"
down_revision = "0024_archivio_visibile_cliente"
"""
import sqlalchemy as sa
from alembic import op

revision = "0025_team_contatto_cliente"
down_revision = "0024_archivio_visibile_cliente"
branch_labels = None
depends_on = None


def upgrade():
    insp = sa.inspect(op.get_bind())
    colonne = {c["name"] for c in insp.get_columns("cantiere_artigiani")}
    if "contatto_cliente" not in colonne:
        op.add_column("cantiere_artigiani", sa.Column("contatto_cliente", sa.Boolean, nullable=False,
                                                      server_default=sa.false()))


def downgrade():
    op.drop_column("cantiere_artigiani", "contatto_cliente")
