import io
import os
import threading
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from dotenv import load_dotenv
from sqlmodel import select

load_dotenv()

HORIZON_URL = os.environ.get("STREAM_HORIZON_URL", "https://horizon.stellar.org")

# Lock shared between manual and scheduled execution.
# Only one reward distribution runs at a time, period.
EXECUTION_LOCK = threading.Lock()
EXECUTION_STATUS: dict[str, str] = {"running": "", "last_result": ""}

_scheduler: BackgroundScheduler | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_aware(dt: datetime | None) -> datetime | None:
    """Make a naive datetime timezone-aware (SQLite strips tzinfo on read-back)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _compute_next_run(now: datetime, instance: "RewardInstance") -> datetime | None:
    """Compute next_run_at from schedule_interval_minutes and last_run_at."""
    if instance.schedule_interval_minutes is None:
        return None
    base = _to_aware(instance.last_run_at) or now
    return base + timedelta(minutes=instance.schedule_interval_minutes)


def _run_single_instance(instance_id: int, expected_user_id: int | None = None) -> None:
    """Execute one reward instance. Called from both manual and scheduled paths.

    expected_user_id is set for user-triggered executions to prevent executing
    another user's instance by guessing an ID. Scheduled server-side executions
    pass None because the scheduler itself selects due instances.
    """
    import reflex as rx

    from stream.crypto import decrypt
    from stream.instance import Instance
    from stream.models import (
        RewardExecution,
        RewardInstance,
        RewardPayment,
        UserDisallow,
        Wallet,
        utc_now,
    )

    EXECUTION_STATUS["running"] = str(instance_id)

    debug_buf = io.StringIO()

    with rx.session() as session:
        instance = session.get(RewardInstance, instance_id)
        if instance is None or instance.wallet_id is None:
            EXECUTION_STATUS["running"] = ""
            EXECUTION_STATUS["last_result"] = f"Instance {instance_id}: not found"
            return
        if expected_user_id is not None and instance.user_id != expected_user_id:
            EXECUTION_STATUS["running"] = ""
            EXECUTION_STATUS["last_result"] = f"Instance {instance_id}: unauthorized"
            return

        wallet = session.get(Wallet, instance.wallet_id)
        if wallet is None or wallet.user_id != instance.user_id:
            EXECUTION_STATUS["running"] = ""
            EXECUTION_STATUS["last_result"] = (
                f"Instance {instance_id}: wallet not found"
            )
            return

        try:
            secret_key = decrypt(wallet.encrypted_secret_key)
        except Exception:
            EXECUTION_STATUS["running"] = ""
            EXECUTION_STATUS["last_result"] = (
                f"Instance {instance_id}: wallet decrypt failed"
            )
            return

        # Load disallowed addresses from user-level disallow list
        disallow_rows = session.exec(
            select(UserDisallow).where(UserDisallow.user_id == wallet.user_id)
        ).all()
        disallow = [row.address for row in disallow_rows]

        try:
            reward_engine = Instance(
                pool_name=instance.pool_name,
                pool_id=instance.pool_id,
                reward_asset_type=instance.reward_asset_type,
                reward_asset_code=instance.reward_asset_code or "",
                reward_asset_issuer=instance.reward_asset_issuer or "",
                reward_amount=instance.reward_amount,
                minimum_payment=instance.minimum_payment,
                memo=instance.memo,
                disallow=disallow,
                horizon_url=HORIZON_URL,
                secret_key=secret_key,
                base_fee=instance.base_fee,
            )
            participants = reward_engine.calculate_reward_values()
        except Exception as exc:
            EXECUTION_STATUS["running"] = ""
            EXECUTION_STATUS["last_result"] = (
                f"Instance {instance_id}: calc failed: {exc}"
            )
            return

        if not participants:
            EXECUTION_STATUS["running"] = ""
            return

        now = utc_now()
        execution = RewardExecution(
            reward_instance_id=instance.id,
            status="running",
            started_at=now,
            total_reward_amount=sum(p.reward_amount for p in participants),
            eligible_provider_count=len(participants),
        )
        session.add(execution)
        session.commit()
        session.refresh(execution)

        payment_rows: list[RewardPayment] = []
        for participant in participants:
            payment = RewardPayment(
                execution_id=execution.id,
                recipient_address=participant.account.address,
                amount=participant.reward_amount,
                asset_type=instance.reward_asset_type,
                asset_code=instance.reward_asset_code,
                asset_issuer=instance.reward_asset_issuer,
                status="pending",
            )
            session.add(payment)
            payment_rows.append(payment)
        session.commit()

        try:
            tx_hashes: list[str] = []
            with redirect_stdout(debug_buf):
                for result in reward_engine.send_payments():
                    if result.startswith("payment: "):
                        tx_hashes.append(result[9:])
            execution.debug_log = debug_buf.getvalue() or None
        except Exception as exc:
            execution.debug_log = debug_buf.getvalue() or None
            execution.status = "failed"
            execution.error_message = str(exc)
            execution.finished_at = utc_now()
            session.add(execution)
            session.commit()
            EXECUTION_STATUS["running"] = ""
            EXECUTION_STATUS["last_result"] = (
                f"Instance {instance_id}: tx failed: {exc}"
            )
            return

        batch_size = 100
        for i, payment in enumerate(payment_rows):
            batch_idx = i // batch_size
            if batch_idx < len(tx_hashes):
                payment.transaction_hash = tx_hashes[batch_idx]
                payment.operation_index = i % batch_size
            payment.status = "submitted"
            session.add(payment)

        execution.status = "succeeded"
        execution.finished_at = utc_now()
        execution.transaction_count = len(tx_hashes)
        session.add(execution)

        instance.last_run_at = utc_now()
        instance.next_run_at = _compute_next_run(_now(), instance)
        session.add(instance)
        session.commit()

    EXECUTION_STATUS["running"] = ""
    EXECUTION_STATUS["last_result"] = (
        f"Instance {instance_id}: ok ({len(participants)} payments, {len(tx_hashes)} txs)"
    )


def enqueue_execution(instance_id: int, user_id: int) -> str:
    """Manual trigger — blocks until the lock is acquired and execution completes."""
    if not EXECUTION_LOCK.acquire(blocking=True, timeout=120):
        return "Could not acquire execution lock (another execution is in progress)."

    try:
        _run_single_instance(instance_id, expected_user_id=user_id)
    finally:
        EXECUTION_LOCK.release()

    return EXECUTION_STATUS["last_result"]


def _scheduled_tick() -> None:
    """Called by APScheduler every 60s. Finds and runs due instances."""
    import reflex as rx

    from stream.models import RewardInstance

    with rx.session() as session:
        rows = session.exec(
            select(RewardInstance).where(
                RewardInstance.is_active == True,
                RewardInstance.schedule_enabled == True,
                RewardInstance.schedule_interval_minutes != None,
            )
        ).all()

    now = _now()
    for instance in rows:
        if instance.id is None or instance.schedule_interval_minutes is None:
            continue

        # SQLite strips tzinfo — make naive datetimes aware for comparison
        next_run = _to_aware(instance.next_run_at)
        last_run = _to_aware(instance.last_run_at)

        # Check if the instance is due: next_run_at <= now
        if next_run is not None and next_run > now:
            continue

        # Avoid double-firing within the same tick window
        if last_run is not None:
            delta = (now - last_run).total_seconds()
            if delta < 50:
                continue

        if not EXECUTION_LOCK.acquire(blocking=False):
            EXECUTION_STATUS["last_result"] = (
                f"Instance {instance.id}: skipped (another execution in progress)"
            )
            continue

        try:
            _run_single_instance(instance.id)
        finally:
            EXECUTION_LOCK.release()


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return

    # Enable WAL mode on the SQLite database to allow concurrent readers.
    import reflex as rx
    import sqlalchemy as sa

    with rx.session() as session:
        session.exec(sa.text("PRAGMA journal_mode=WAL"))
        session.commit()

    _scheduler = BackgroundScheduler()
    _scheduler.add_job(_scheduled_tick, "interval", seconds=60, max_instances=1)
    _scheduler.start()


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def is_executing() -> bool:
    return bool(EXECUTION_STATUS["running"])
