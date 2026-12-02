"""Archivio: singolo documento condiviso col cliente (visibile_cliente).

revision = "0024_archivio_visibile_cliente"
down_revision = "0023_rapportini_ritocco"
"""
import sqlalchemy as sa
from alembic import op

revision = "0024_archivio_visibile_cliente"
down_revision = "0023_rapportini_ritocco"
branch_labels = None
depends_on = None


def upgrade():
    insp = sa.inspect(op.get_bind())
    if "archivio_docs" not in insp.get_table_names():
        return
    colonne = {c["name"] for c in insp.get_columns("archivio_docs")}
    if "visibile_cliente" not in colonne:
        op.add_column("archivio_docs", sa.Column("visibile_cliente", sa.Boolean, nullable=False,
                                                 server_default=sa.false()))


def downgrade():
    op.drop_column("archivio_docs", "visibile_cliente")
