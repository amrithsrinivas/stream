from datetime import datetime, timezone
from typing import ClassVar

from sqlmodel import Field, SQLModel


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(SQLModel, table=True):
    """Application user account."""

    __tablename__: ClassVar[str] = "users"  # pyright: ignore[reportIncompatibleVariableOverride]

    id: int | None = Field(default=None, primary_key=True)
    email: str = Field(index=True, unique=True)
    password_hash: str
    is_active: bool = True
    timezone: str = "UTC"
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class AuthSession(SQLModel, table=True):
    """Revocable login session for a user.

    Only a hash of the browser token is stored so database disclosure does not
    immediately expose active session credentials.
    """

    __tablename__: ClassVar[str] = "auth_sessions"  # pyright: ignore[reportIncompatibleVariableOverride]

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", ondelete="CASCADE", index=True)
    token_hash: str = Field(index=True, unique=True)
    expires_at: datetime = Field(index=True)
    revoked_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class Wallet(SQLModel, table=True):
    """Encrypted Stellar signing key owned by a user."""

    __tablename__: ClassVar[str] = "wallets"  # pyright: ignore[reportIncompatibleVariableOverride]

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", ondelete="CASCADE", index=True)
    public_key: str = Field(index=True)
    encrypted_secret_key: str
    label: str = "Default wallet"
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class RewardInstance(SQLModel, table=True):
    """Configuration for one liquidity pool reward distribution."""

    __tablename__: ClassVar[str] = "reward_instances"  # pyright: ignore[reportIncompatibleVariableOverride]

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", ondelete="CASCADE", index=True)
    wallet_id: int = Field(foreign_key="wallets.id", ondelete="CASCADE", index=True)

    pool_name: str
    pool_id: str = Field(index=True)

    reward_asset_type: str
    reward_asset_code: str | None = None
    reward_asset_issuer: str | None = None
    reward_amount: float

    minimum_payment: float = 0
    memo: str = ""
    base_fee: int = 100

    is_active: bool = False
    schedule_enabled: bool = False
    schedule_interval_minutes: int | None = None
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None

    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class UserDisallow(SQLModel, table=True):
    """Address excluded from all reward instances for a given user."""

    __tablename__: ClassVar[str] = "user_disallows"  # pyright: ignore[reportIncompatibleVariableOverride]

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", ondelete="CASCADE", index=True)
    address: str = Field(index=True)
    created_at: datetime = Field(default_factory=utc_now)


class RewardExecution(SQLModel, table=True):
    """One attempted execution of a reward instance."""

    __tablename__: ClassVar[str] = "reward_executions"  # pyright: ignore[reportIncompatibleVariableOverride]

    id: int | None = Field(default=None, primary_key=True)
    reward_instance_id: int = Field(
        foreign_key="reward_instances.id", ondelete="CASCADE", index=True
    )
    status: str = Field(default="pending", index=True)

    started_at: datetime | None = None
    finished_at: datetime | None = None
    total_reward_amount: float = 0
    eligible_provider_count: int = 0
    transaction_count: int = 0
    error_message: str | None = None
    debug_log: str | None = None

    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class RewardPayment(SQLModel, table=True):
    """Individual calculated recipient payment within an execution."""

    __tablename__: ClassVar[str] = "reward_payments"  # pyright: ignore[reportIncompatibleVariableOverride]

    id: int | None = Field(default=None, primary_key=True)
    execution_id: int = Field(
        foreign_key="reward_executions.id", ondelete="CASCADE", index=True
    )
    recipient_address: str = Field(index=True)
    amount: float

    asset_type: str
    asset_code: str | None = None
    asset_issuer: str | None = None

    transaction_hash: str | None = Field(default=None, index=True)
    operation_index: int | None = None
    status: str = Field(default="pending", index=True)
    error_message: str | None = None

    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
