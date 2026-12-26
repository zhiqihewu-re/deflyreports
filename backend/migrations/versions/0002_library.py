"""Independent library index. Preserve older library data as-is."""

from alembic import op
import sqlalchemy as sa

revision = "0002_library"
down_revision = "0001_workbench"


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("metra_library_blocks_v2"):
        op.create_table(
            "metra_library_blocks_v2",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("doc", sa.String(), nullable=False),
            sa.Column("number", sa.Integer(), nullable=False),
            sa.Column("heading", sa.String(), nullable=False),
            sa.Column("first", sa.Integer(), nullable=False),
            sa.Column("last", sa.Integer(), nullable=False),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("embedded", sa.Boolean(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "ix_metra_library_blocks_v2_doc" not in {
        r["name"] for r in inspector.get_indexes("metra_library_blocks_v2")
    }:
        op.create_index(
            op.f("ix_metra_library_blocks_v2_doc"),
            "metra_library_blocks_v2",
            ["doc"],
            unique=False,
        )
    if "ix_metra_library_blocks_v2_embedded" not in {
        r["name"] for r in inspector.get_indexes("metra_library_blocks_v2")
    }:
        op.create_index(
            op.f("ix_metra_library_blocks_v2_embedded"),
            "metra_library_blocks_v2",
            ["embedded"],
            unique=False,
        )
    if not inspector.has_table("metra_library_builds_v2"):
        op.create_table(
            "metra_library_builds_v2",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("state", sa.String(), nullable=False),
            sa.Column("stats", sa.JSON(), nullable=False),
            sa.Column("stamp", sa.Float(), nullable=False),
            sa.Column("error", sa.String(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if not inspector.has_table("metra_library_documents_v2"):
        op.create_table(
            "metra_library_documents_v2",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("code", sa.String(), nullable=False),
            sa.Column("meta", sa.JSON(), nullable=False),
            sa.Column("original", sa.Text(), nullable=False),
            sa.Column("clean", sa.Text(), nullable=False),
            sa.Column("state", sa.String(), nullable=False),
            sa.Column("error", sa.String(), nullable=False),
            sa.Column("created", sa.Float(), nullable=False),
            sa.Column("count", sa.Integer(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    if "ix_metra_library_documents_v2_code" not in {
        r["name"] for r in inspector.get_indexes("metra_library_documents_v2")
    }:
        op.create_index(
            op.f("ix_metra_library_documents_v2_code"),
            "metra_library_documents_v2",
            ["code"],
            unique=False,
        )
    if "ix_metra_library_documents_v2_state" not in {
        r["name"] for r in inspector.get_indexes("metra_library_documents_v2")
    }:
        op.create_index(
            op.f("ix_metra_library_documents_v2_state"),
            "metra_library_documents_v2",
            ["state"],
            unique=False,
        )


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to preserve the knowledge index")
