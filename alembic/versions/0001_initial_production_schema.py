"""initial production schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-06-15 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001_initial"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("password_hash", sa.String(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("timezone", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_users_email"), ["email"], unique=True)

    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("auth_sessions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_auth_sessions_expires_at"), ["expires_at"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_auth_sessions_token_hash"), ["token_hash"], unique=True
        )
        batch_op.create_index(
            batch_op.f("ix_auth_sessions_user_id"), ["user_id"], unique=False
        )

    op.create_table(
        "wallets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("public_key", sa.String(), nullable=False),
        sa.Column(
            "encrypted_secret_key", sa.String(), nullable=False
        ),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("wallets", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_wallets_public_key"), ["public_key"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_wallets_user_id"), ["user_id"], unique=False
        )

    op.create_table(
        "reward_instances",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("wallet_id", sa.Integer(), nullable=False),
        sa.Column("pool_name", sa.String(), nullable=False),
        sa.Column("pool_id", sa.String(), nullable=False),
        sa.Column(
            "reward_asset_type", sa.String(), nullable=False
        ),
        sa.Column(
            "reward_asset_code", sa.String(), nullable=True
        ),
        sa.Column(
            "reward_asset_issuer", sa.String(), nullable=True
        ),
        sa.Column("reward_amount", sa.Float(), nullable=False),
        sa.Column("minimum_payment", sa.Float(), nullable=False),
        sa.Column("memo", sa.String(), nullable=False),
        sa.Column("base_fee", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("schedule_enabled", sa.Boolean(), nullable=False),
        sa.Column("schedule_interval_minutes", sa.Integer(), nullable=True),
        sa.Column("last_run_at", sa.DateTime(), nullable=True),
        sa.Column("next_run_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["wallet_id"], ["wallets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("reward_instances", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_reward_instances_pool_id"), ["pool_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_reward_instances_user_id"), ["user_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_reward_instances_wallet_id"), ["wallet_id"], unique=False
        )

    op.create_table(
        "user_disallows",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("user_disallows", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_user_disallows_address"), ["address"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_user_disallows_user_id"), ["user_id"], unique=False
        )

    op.create_table(
        "reward_executions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("reward_instance_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("total_reward_amount", sa.Float(), nullable=False),
        sa.Column("eligible_provider_count", sa.Integer(), nullable=False),
        sa.Column("transaction_count", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.String(), nullable=True),
        sa.Column("debug_log", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["reward_instance_id"], ["reward_instances.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("reward_executions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_reward_executions_reward_instance_id"),
            ["reward_instance_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_reward_executions_status"), ["status"], unique=False
        )

    op.create_table(
        "reward_payments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("execution_id", sa.Integer(), nullable=False),
        sa.Column(
            "recipient_address", sa.String(), nullable=False
        ),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("asset_type", sa.String(), nullable=False),
        sa.Column("asset_code", sa.String(), nullable=True),
        sa.Column("asset_issuer", sa.String(), nullable=True),
        sa.Column(
            "transaction_hash", sa.String(), nullable=True
        ),
        sa.Column("operation_index", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("error_message", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["execution_id"], ["reward_executions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("reward_payments", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_reward_payments_execution_id"),
            ["execution_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_reward_payments_recipient_address"),
            ["recipient_address"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_reward_payments_status"), ["status"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_reward_payments_transaction_hash"),
            ["transaction_hash"],
            unique=False,
        )


def downgrade() -> None:
    op.drop_table("reward_payments")
    op.drop_table("reward_executions")
    op.drop_table("user_disallows")
    op.drop_table("reward_instances")
    op.drop_table("wallets")
    op.drop_table("auth_sessions")
    op.drop_table("users")
