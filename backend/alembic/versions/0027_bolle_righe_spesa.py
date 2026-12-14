"""Bolle e fatture lette riga per riga (port FR 0079).

- spese: imponibile (netto IVA), origine, numero/tipo documento, da_verificare
- righe_spesa: le righe della bolla così come sono stampate
"""
import sqlalchemy as sa
from alembic import op

revision = "0027_bolle_righe_spesa"
down_revision = "0026_profilo_foto_qualifica"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    colonne = {c["name"] for c in insp.get_columns("spese")}
    for nome, tipo in (("imponibile", sa.Float()), ("origine", sa.String()),
                       ("numero_documento", sa.String()), ("tipo_documento", sa.String())):
        if nome not in colonne:
            op.add_column("spese", sa.Column(nome, tipo, nullable=True))
    if "da_verificare" not in colonne:
        op.add_column("spese", sa.Column("da_verificare", sa.Boolean(), nullable=False,
                                         server_default=sa.false()))
    if not insp.has_table("righe_spesa"):
        op.create_table(
            "righe_spesa",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("spesa_id", sa.Integer(), sa.ForeignKey("spese.id", ondelete="CASCADE"), nullable=False),
            sa.Column("ordine", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("codice", sa.String(), nullable=True),
            sa.Column("descrizione", sa.String(), nullable=False),
            sa.Column("quantita", sa.Float(), nullable=True),
            sa.Column("um", sa.String(), nullable=True),
            sa.Column("prezzo_unitario", sa.Float(), nullable=True),
            sa.Column("sconto", sa.String(), nullable=True),
            sa.Column("importo", sa.Float(), nullable=True),
            sa.Column("tipo", sa.String(), nullable=False, server_default="materiale"),
            sa.Column("creato_il", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_righe_spesa_spesa_id", "righe_spesa", ["spesa_id"])
        op.create_index("ix_righe_spesa_codice", "righe_spesa", ["codice"])


def downgrade():
    op.drop_table("righe_spesa")
    for c in ("da_verificare", "tipo_documento", "numero_documento", "origine", "imponibile"):
        op.drop_column("spese", c)
