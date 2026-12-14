"""Stato di fatto del cantiere: foto e video del sopralluogo per gli operatori (port FR 0081)."""
import sqlalchemy as sa
from alembic import op

revision = "0028_stato_di_fatto"
down_revision = "0027_bolle_righe_spesa"
branch_labels = None
depends_on = None


def upgrade():
    if "stato_di_fatto" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "stato_di_fatto",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("cantiere_id", sa.Integer(), sa.ForeignKey("cantieri.id", ondelete="CASCADE"),
                      nullable=False, index=True),
            sa.Column("url", sa.String(), nullable=False),
            sa.Column("chiave", sa.String(), nullable=True),
            sa.Column("tipo", sa.String(10), nullable=False, server_default="foto"),
            sa.Column("nota", sa.Text(), nullable=True),
            sa.Column("autore_id", sa.Integer(), sa.ForeignKey("utenti.id"), nullable=True),
            sa.Column("creato_il", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )


def downgrade():
    op.drop_table("stato_di_fatto")
