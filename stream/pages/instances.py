import os
from datetime import datetime, timezone
from typing import Any, Literal

import reflex as rx
from dotenv import load_dotenv
from sqlmodel import select
from stellar_sdk import Server

from stream.auth import AuthenticatedState
from stream.instance import Instance
from stream.models import (
    RewardExecution,
    RewardInstance,
    RewardPayment,
    UserDisallow,
    Wallet,
    utc_now,
)

load_dotenv()

HORIZON_URL = os.environ.get("STREAM_HORIZON_URL")
if not HORIZON_URL:
    raise RuntimeError("STREAM_HORIZON_URL must be set in .env")


def _short(address: str) -> str:
    return f"{address[:4]}...{address[-4:]}" if len(address) > 10 else address


def _required(value: Any) -> str:
    return str(value or "").strip()


def _optional(value: Any) -> str | None:
    cleaned = _required(value)
    return cleaned or None


def _asset_label(instance: RewardInstance) -> str:
    if instance.reward_asset_type == "native":
        return "XLM"
    return f"{instance.reward_asset_code}:{instance.reward_asset_issuer}"


def _format_dt(utc_dt: datetime | None, tz_name: str) -> str:
    """Format a UTC datetime in the given timezone."""
    if utc_dt is None:
        return ""
    try:
        from zoneinfo import ZoneInfo

        local = utc_dt.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz_name))
    except Exception:
        local = utc_dt.replace(tzinfo=timezone.utc)
    return local.strftime("%Y-%m-%d %H:%M")


def _instance_to_row(instance: RewardInstance, tz_name: str = "UTC") -> dict[str, str]:
    row = {
        "id": str(instance.id or ""),
        "pool_name": instance.pool_name,
        "pool_id": instance.pool_id,
        "pool_id_short": _short(instance.pool_id),
        "asset": _asset_label(instance),
        "reward_amount": f"{instance.reward_amount:,.7f}".rstrip("0").rstrip("."),
        "minimum_payment": f"{instance.minimum_payment:,.7f}".rstrip("0").rstrip("."),
        "memo": instance.memo or "\u2014",
        "base_fee": str(instance.base_fee),
        "is_active": "true" if instance.is_active else "false",
        "status": "Active" if instance.is_active else "Inactive",
        "schedule": "",
        "last_run": _format_dt(instance.last_run_at, tz_name),
        "next_run": _format_dt(instance.next_run_at, tz_name),
    }
    if instance.schedule_enabled and instance.schedule_interval_minutes:
        row["schedule"] = f"Every {instance.schedule_interval_minutes}m"
    elif instance.schedule_enabled:
        row["schedule"] = "Enabled"
    return row


ASSET_TYPE_OPTIONS = ["native", "credit_alphanum4", "credit_alphanum12"]


class InstancesState(AuthenticatedState):
    """State for reward instance management and previewing."""

    instances: list[dict[str, str]] = []
    wallet_options: list[str] = []
    wallet_select: str = ""
    form_error: str = ""
    form_success: str = ""
    asset_type_select: str = "native"
    user_timezone: str = "UTC"

    preview_instance_id: str = ""
    preview_title: str = ""
    preview_summary: str = ""
    preview_error: str = ""
    preview_rows: list[dict[str, str]] = []
    execute_status: str = ""
    execute_error: str = ""
    execute_hashes: list[str] = []
    execute_links: list[dict[str, str]] = []
    executing_instance_id: str = ""

    def _load_instances(self) -> bool:
        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.instances = []
                return False
            rows = session.exec(
                select(RewardInstance).where(RewardInstance.user_id == user.id)
            ).all()
            sorted_rows = sorted(rows, key=lambda row: row.created_at, reverse=True)
            self.instances = [
                _instance_to_row(row, self.user_timezone) for row in sorted_rows
            ]
            return True

    def _load_wallet_options(self) -> bool:
        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.wallet_options = []
                self.wallet_select = ""
                return False
            wallets = session.exec(
                select(Wallet).where(Wallet.user_id == user.id)
            ).all()
            self.wallet_options = [w.public_key for w in wallets]
            if self.wallet_options and not self.wallet_select:
                self.wallet_select = self.wallet_options[0]
            elif self.wallet_select not in self.wallet_options:
                self.wallet_select = (
                    self.wallet_options[0] if self.wallet_options else ""
                )
            return True

    @rx.event
    def load_instances(self):
        if not self._load_instances():
            return rx.redirect("/login", replace=True)
        self._load_wallet_options()

    @rx.event
    def set_user_timezone(self, tz: str):
        if tz:
            self.user_timezone = tz

    @rx.event
    def set_wallet(self, value: str):
        self.wallet_select = value

    @rx.event
    def set_asset_type(self, value: str):
        self.asset_type_select = value

    @rx.event
    def create_instance(self, form_data: dict[str, Any]):
        self.form_error = ""
        self.form_success = ""
        self.preview_error = ""

        pool_name = _required(form_data.get("pool_name"))
        pool_id = _required(form_data.get("pool_id"))
        reward_asset_type = _required(form_data.get("reward_asset_type")) or "native"
        reward_asset_code = _optional(form_data.get("reward_asset_code"))
        reward_asset_issuer = _optional(form_data.get("reward_asset_issuer"))
        memo = _required(form_data.get("memo"))
        wallet_id = _required(form_data.get("wallet_id")) or self.wallet_select
        wallet_public_key = wallet_id
        schedule_raw = _required(form_data.get("schedule_interval_minutes"))

        if not pool_name or not pool_id:
            self.form_error = "Pool name and pool ID are required."
            return

        if not wallet_public_key:
            self.form_error = "No wallet selected. Register a wallet first."
            return

        if reward_asset_type not in {"native", "credit_alphanum4", "credit_alphanum12"}:
            self.form_error = "Reward asset type must be native, credit_alphanum4, or credit_alphanum12."
            return

        if reward_asset_type == "native":
            reward_asset_code = None
            reward_asset_issuer = None
        elif not reward_asset_code or not reward_asset_issuer:
            self.form_error = "Issued assets require both an asset code and issuer."
            return

        try:
            reward_amount = float(_required(form_data.get("reward_amount")))
            minimum_payment = float(_required(form_data.get("minimum_payment")) or "0")
            base_fee = int(_required(form_data.get("base_fee")) or "100")
        except ValueError:
            self.form_error = (
                "Reward amount, minimum payment, and base fee must be numeric."
            )
            return

        if reward_amount <= 0:
            self.form_error = "Reward amount must be greater than zero."
            return

        if minimum_payment < 0:
            self.form_error = "Minimum payment cannot be negative."
            return

        if base_fee < 100:
            self.form_error = "Base fee should be at least 100 stroops."
            return

        # Stellar text memos are limited to 28 bytes
        if len(memo.encode("utf-8")) > 28:
            self.form_error = "Memo must be at most 28 bytes (Stellar limit)."
            return

        # Parse required schedule interval.
        if not schedule_raw:
            self.form_error = "Schedule interval is required."
            return

        try:
            schedule_interval_minutes = int(schedule_raw)
            if schedule_interval_minutes < 1:
                self.form_error = "Schedule interval must be at least 1 minute."
                return
            schedule_enabled = True
        except ValueError:
            self.form_error = "Schedule interval must be a whole number of minutes."
            return

        # Validate pool and (if issued) asset exist on Horizon
        server = Server(HORIZON_URL)
        try:
            server.liquidity_pools().liquidity_pool(pool_id).call()
        except Exception:
            self.form_error = (
                f"Liquidity pool {pool_id} not found on Horizon ({HORIZON_URL})."
            )
            return

        if reward_asset_type != "native" and reward_asset_code and reward_asset_issuer:
            try:
                asset_response = (
                    server.assets()
                    .for_code(reward_asset_code)
                    .for_issuer(reward_asset_issuer)
                    .call()
                )
                records = asset_response.get("_embedded", {}).get("records", [])
                if not records:
                    self.form_error = (
                        f"Asset {reward_asset_code}:{reward_asset_issuer} "
                        f"not found on Horizon ({HORIZON_URL})."
                    )
                    return
            except Exception as exc:
                self.form_error = (
                    f"Could not verify asset {reward_asset_code}:{reward_asset_issuer} "
                    f"on Horizon: {exc}"
                )
                return

        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.form_error = "Please log in to create reward instances."
                return rx.redirect("/login", replace=True)
            wallet = session.exec(
                select(Wallet).where(
                    Wallet.user_id == user.id,
                    Wallet.public_key == wallet_public_key,
                )
            ).first()
            if wallet is None or wallet.id is None:
                self.form_error = "Selected wallet not found."
                return

            now = utc_now()
            next_run_at: datetime | None = None
            if schedule_enabled and schedule_interval_minutes is not None:
                next_run_at = now

            instance = RewardInstance(
                user_id=user.id,
                wallet_id=wallet.id,
                pool_name=pool_name,
                pool_id=pool_id,
                reward_asset_type=reward_asset_type,
                reward_asset_code=reward_asset_code,
                reward_asset_issuer=reward_asset_issuer,
                reward_amount=reward_amount,
                minimum_payment=minimum_payment,
                memo=memo,
                base_fee=base_fee,
                is_active=True,
                schedule_enabled=schedule_enabled,
                schedule_interval_minutes=schedule_interval_minutes,
                next_run_at=next_run_at,
                updated_at=now,
            )
            session.add(instance)
            session.commit()

        self.form_success = "Reward instance created."
        self.asset_type_select = "native"
        self._load_instances()

    @rx.event
    def toggle_instance(self, instance_id: str):
        self.form_error = ""
        self.form_success = ""
        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.form_error = "Please log in to update reward instances."
                return rx.redirect("/login", replace=True)
            try:
                parsed_instance_id = int(instance_id)
            except ValueError:
                self.form_error = "Reward instance not found."
                return
            instance = session.exec(
                select(RewardInstance).where(
                    RewardInstance.id == parsed_instance_id,
                    RewardInstance.user_id == user.id,
                )
            ).first()
            if instance is None:
                self.form_error = "Reward instance not found."
                return
            instance.is_active = not instance.is_active
            instance.updated_at = utc_now()
            # Set next_run_at when enabling with a schedule so it fires immediately
            if (
                instance.is_active
                and instance.schedule_enabled
                and instance.schedule_interval_minutes
            ):
                instance.next_run_at = utc_now()
            session.add(instance)
            session.commit()
        self._load_instances()

    @rx.event
    def delete_instance(self, instance_id: str):
        self.form_error = ""
        self.form_success = ""
        self.preview_rows = []
        self.preview_summary = ""
        self.preview_title = ""
        self.execute_status = ""
        self.execute_error = ""
        self.execute_hashes = []
        self.execute_links = []
        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.form_error = "Please log in to delete reward instances."
                return rx.redirect("/login", replace=True)
            try:
                parsed_instance_id = int(instance_id)
            except ValueError:
                self.form_error = "Reward instance not found."
                return
            instance = session.exec(
                select(RewardInstance).where(
                    RewardInstance.id == parsed_instance_id,
                    RewardInstance.user_id == user.id,
                )
            ).first()
            if instance is None:
                self.form_error = "Reward instance not found."
                return
            session.delete(instance)
            session.commit()
        self.form_success = "Reward instance deleted."
        self._load_instances()

    @rx.event
    def preview_rewards(self, instance_id: str):
        self.preview_instance_id = instance_id
        self.preview_title = ""
        self.preview_summary = ""
        self.preview_error = ""
        self.preview_rows = []

        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.preview_error = "Please log in to preview rewards."
                return rx.redirect("/login", replace=True)
            try:
                parsed_instance_id = int(instance_id)
            except ValueError:
                self.preview_error = "Reward instance not found."
                return
            instance = session.exec(
                select(RewardInstance).where(
                    RewardInstance.id == parsed_instance_id,
                    RewardInstance.user_id == user.id,
                )
            ).first()
            if instance is None:
                self.preview_error = "Reward instance not found."
                return

            # Load disallowed addresses from user-level
            disallow_rows = session.exec(
                select(UserDisallow).where(UserDisallow.user_id == user.id)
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
                    secret_key="",
                    base_fee=instance.base_fee,
                )
                participants = reward_engine.calculate_reward_values()
            except Exception as exc:
                self.preview_error = f"Could not preview rewards: {exc}"
                return

        total = sum(participant.reward_amount for participant in participants)
        self.preview_title = f"Preview: {instance.pool_name}"
        self.preview_summary = (
            f"{len(participants)} eligible payments totaling {total:,.7f}".rstrip(
                "0"
            ).rstrip(".")
            + f" {_asset_label(instance)}."
        )
        self.preview_rows = [
            {
                "address": participant.account.address,
                "address_short": _short(participant.account.address),
                "pool_share": f"{participant.account.liquidity_pool_share:,.7f}".rstrip(
                    "0"
                ).rstrip("."),
                "amount": f"{participant.reward_amount:,.7f}".rstrip("0").rstrip("."),
                "pct": (
                    f"{(participant.reward_amount / total * 100):.2f}%"
                    if total > 0
                    else "0%"
                ),
            }
            for participant in participants
        ]

    @rx.event
    def execute_instance(self, instance_id: str):
        self.execute_status = ""
        self.execute_error = ""
        self.execute_hashes = []
        self.execute_links = []
        self.executing_instance_id = instance_id
        yield  # flush disabled state to frontend before blocking work

        from stream.scheduler import enqueue_execution

        try:
            parsed_instance_id = int(instance_id)
        except ValueError:
            self.executing_instance_id = ""
            self.execute_error = "Reward instance not found."
            yield
            return

        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.executing_instance_id = ""
                self.execute_error = "Please log in to execute reward instances."
                yield rx.redirect("/login", replace=True)
                return
            instance = session.exec(
                select(RewardInstance).where(
                    RewardInstance.id == parsed_instance_id,
                    RewardInstance.user_id == user.id,
                )
            ).first()
            if instance is None:
                self.executing_instance_id = ""
                self.execute_error = "Reward instance not found."
                yield
                return
            user_id = user.id

        result = enqueue_execution(parsed_instance_id, user_id=user_id)
        self.executing_instance_id = ""

        if "ok" in result:
            self.execute_status = result
            # Load the hashes from the execution record for display
            with rx.session() as session:
                exec_rows = session.exec(
                    select(RewardExecution)
                    .join(RewardInstance)
                    .where(
                        RewardExecution.reward_instance_id == parsed_instance_id,
                        RewardInstance.user_id == user_id,
                    )
                    .order_by(RewardExecution.id.desc())  # pyright: ignore[reportCallIssue]
                    .limit(1)
                ).all()
                if exec_rows and HORIZON_URL:
                    tx_count = exec_rows[0].transaction_count
                    # Fetch actual TX hashes from the payment rows
                    payment_rows = session.exec(
                        select(RewardPayment.transaction_hash)
                        .where(
                            RewardPayment.execution_id == exec_rows[0].id,
                            RewardPayment.transaction_hash != None,
                        )
                        .distinct()
                        .order_by(RewardPayment.id)  # pyright: ignore[reportCallIssue]
                    ).all()
                    self.execute_links = [
                        {
                            "short": _short(h),
                            "url": f"{HORIZON_URL}/transactions/{h}",
                        }
                        for h in payment_rows
                    ]
        elif "failed" in result or "skipped" in result:
            self.execute_error = result
        else:
            self.execute_error = result

        self._load_instances()
        yield


def field(
    label: str,
    name: str,
    placeholder: str = "",
    input_type: Literal[
        "button",
        "checkbox",
        "color",
        "date",
        "datetime-local",
        "email",
        "file",
        "hidden",
        "image",
        "month",
        "number",
        "password",
        "radio",
        "range",
        "reset",
        "search",
        "submit",
        "tel",
        "text",
        "time",
        "url",
        "week",
    ] = "text",
    default_value: str = "",
    disabled: bool = False,
    step: str | None = None,
    required: bool = False,
) -> rx.Component:
    return rx.vstack(
        rx.text(label, weight="medium", color_scheme="gray" if disabled else None),
        rx.input(
            name=name,
            placeholder=placeholder,
            type=input_type,
            default_value=default_value,
            width="100%",
            disabled=disabled,
            step=step,
            required=required,
        ),
        spacing="1",
        width="100%",
        align="start",
    )


def instances_table() -> rx.Component:
    """Dense table of saved reward instances."""
    header_style = {"position": "sticky", "top": 0, "background": "var(--gray-2)"}

    return rx.table.root(
        rx.table.header(
            rx.table.row(
                rx.table.column_header_cell("Pool", style=header_style),
                rx.table.column_header_cell("Pool ID", style=header_style),
                rx.table.column_header_cell("Asset", style=header_style),
                rx.table.column_header_cell("Reward", style=header_style),
                rx.table.column_header_cell("Min", style=header_style),
                rx.table.column_header_cell("Fee", style=header_style),
                rx.table.column_header_cell("Schedule", style=header_style),
                rx.table.column_header_cell("Next run", style=header_style),
                rx.table.column_header_cell("Status", style=header_style),
                rx.table.column_header_cell("Actions", style=header_style),
            ),
        ),
        rx.table.body(
            rx.foreach(
                InstancesState.instances,
                lambda instance: rx.table.row(
                    rx.table.cell(
                        rx.text(instance["pool_name"], weight="medium"),
                    ),
                    rx.table.cell(
                        rx.code(instance["pool_id_short"], title=instance["pool_id"]),
                    ),
                    rx.table.cell(instance["asset"]),
                    rx.table.cell(instance["reward_amount"]),
                    rx.table.cell(instance["minimum_payment"]),
                    rx.table.cell(instance["base_fee"]),
                    rx.table.cell(
                        rx.cond(
                            instance["schedule"] != "",
                            rx.badge(
                                instance["schedule"], color_scheme="blue", size="1"
                            ),
                            rx.text("\u2014", color_scheme="gray"),
                        ),
                    ),
                    rx.table.cell(
                        rx.cond(
                            instance["next_run"] != "",
                            rx.text(instance["next_run"], size="2"),
                            rx.text("\u2014", color_scheme="gray"),
                        ),
                    ),
                    rx.table.cell(
                        rx.cond(
                            instance["is_active"] == "true",
                            rx.badge("Active", color_scheme="green", size="1"),
                            rx.badge("Off", color_scheme="gray", size="1"),
                        ),
                    ),
                    rx.table.cell(
                        rx.hstack(
                            rx.button(
                                "Preview",
                                size="1",
                                variant="soft",
                                on_click=InstancesState.preview_rewards(instance["id"]),
                            ),
                            rx.button(
                                rx.cond(
                                    instance["is_active"] == "true",
                                    "Disable",
                                    "Enable",
                                ),
                                size="1",
                                variant="soft",
                                on_click=InstancesState.toggle_instance(instance["id"]),
                            ),
                            rx.button(
                                "Delete",
                                size="1",
                                color_scheme="red",
                                variant="soft",
                                on_click=InstancesState.delete_instance(instance["id"]),
                            ),
                            spacing="1",
                            wrap="nowrap",
                        ),
                    ),
                    align="center",
                ),
            ),
        ),
        variant="surface",
        size="2",
        width="100%",
    )


def create_form() -> rx.Component:
    return rx.vstack(
        rx.form(
            rx.vstack(
                field("Pool name", "pool_name", "USDC/XLM pool"),
                field("Liquidity pool ID", "pool_id", "..."),
                rx.vstack(
                    rx.text("Reward asset type", weight="medium"),
                    rx.select(
                        ASSET_TYPE_OPTIONS,
                        name="reward_asset_type",
                        value=InstancesState.asset_type_select,
                        on_change=InstancesState.set_asset_type,
                        width="100%",
                    ),
                    spacing="1",
                    width="100%",
                    align="start",
                ),
                rx.cond(
                    InstancesState.asset_type_select == "native",
                    rx.vstack(),
                    rx.vstack(
                        field("Reward asset code", "reward_asset_code", "USDC"),
                        field("Reward asset issuer", "reward_asset_issuer", "G..."),
                    ),
                ),
                field(
                    "Reward amount",
                    "reward_amount",
                    "100.5",
                    "number",
                    step="any",
                ),
                field(
                    "Minimum payment",
                    "minimum_payment",
                    "0.0000001",
                    "number",
                    "0",
                    step="any",
                ),
                field("Memo", "memo", "Liquidity rewards"),
                rx.vstack(
                    rx.text("Signing wallet", weight="medium"),
                    rx.select(
                        InstancesState.wallet_options,
                        name="wallet_id",
                        value=InstancesState.wallet_select,
                        on_change=InstancesState.set_wallet,
                        width="100%",
                    ),
                    spacing="1",
                    width="100%",
                    align="start",
                ),
                field("Base fee", "base_fee", "100", "number", "100"),
                rx.divider(),
                rx.text("Scheduling", weight="medium", size="2"),
                field(
                    "Run every (minutes)",
                    "schedule_interval_minutes",
                    "60",
                    "number",
                    required=True,
                ),
                rx.button("Create instance", type="submit", width="100%"),
                spacing="3",
            ),
            on_submit=InstancesState.create_instance,
            reset_on_submit=True,
        ),
        rx.cond(
            InstancesState.form_error != "",
            rx.callout(InstancesState.form_error, color_scheme="red"),
        ),
        rx.cond(
            InstancesState.form_success != "",
            rx.callout(InstancesState.form_success, color_scheme="green"),
        ),
        spacing="4",
        width="100%",
        align="start",
    )


def preview_row(row: dict[str, str]) -> rx.Component:
    return rx.hstack(
        rx.code(row["address_short"], flex="1", title=row["address"]),
        rx.text(row["pool_share"], width="100px", text_align="right"),
        rx.text(row["pct"], width="70px", text_align="right"),
        rx.text(row["amount"], width="120px", text_align="right", weight="medium"),
        width="100%",
    )


def preview_panel() -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.heading("Reward preview", size="5"),
            rx.cond(
                InstancesState.preview_error != "",
                rx.callout(InstancesState.preview_error, color_scheme="red"),
                rx.cond(
                    InstancesState.preview_summary != "",
                    rx.scroll_area(
                        rx.vstack(
                            rx.heading(InstancesState.preview_title, size="4"),
                            rx.text(
                                InstancesState.preview_summary,
                                color_scheme="gray",
                            ),
                            rx.hstack(
                                rx.text("Recipient", flex="1", weight="bold"),
                                rx.text(
                                    "Pool share",
                                    width="100px",
                                    text_align="right",
                                    weight="bold",
                                ),
                                rx.text(
                                    "Share %",
                                    width="70px",
                                    text_align="right",
                                    weight="bold",
                                ),
                                rx.text(
                                    "Reward",
                                    width="120px",
                                    text_align="right",
                                    weight="bold",
                                ),
                                width="100%",
                            ),
                            rx.foreach(InstancesState.preview_rows, preview_row),
                            spacing="3",
                            width="100%",
                        ),
                        max_height="60vh",
                    ),
                    rx.text(
                        "Select Preview on an instance to calculate eligible payouts without submitting transactions.",
                        color_scheme="gray",
                    ),
                ),
            ),
            spacing="3",
            align="start",
        ),
        width="100%",
    )


@rx.page(
    route="/instances",
    title="Reward Instances",
    on_load=InstancesState.load_instances,
)
def instances() -> rx.Component:
    from stream.components.sidebar import sidebar

    return rx.fragment(
        rx.script("""
            (function() {
                const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
                document.cookie = 'stream_tz=' + encodeURIComponent(tz) + ';path=/;max-age=31536000';
            })();
        """),
        sidebar(),
        rx.box(
            rx.vstack(
                rx.heading("Reward Instances", size="8"),
                rx.text(
                    "Create Stellar liquidity pool reward configurations, then preview payouts before any transaction is submitted.",
                    color_scheme="gray",
                    size="4",
                ),
                rx.cond(
                    InstancesState.execute_error != "",
                    rx.callout(InstancesState.execute_error, color_scheme="red"),
                ),
                rx.cond(
                    InstancesState.execute_status != "",
                    rx.card(
                        rx.vstack(
                            rx.hstack(
                                rx.badge("Success", color_scheme="green"),
                                rx.text(
                                    InstancesState.execute_status,
                                    color_scheme="gray",
                                ),
                                spacing="3",
                                align="center",
                            ),
                            rx.cond(
                                InstancesState.execute_links.length() > 0,
                                rx.vstack(
                                    rx.text("Transaction hashes:", weight="medium"),
                                    rx.foreach(
                                        InstancesState.execute_links,
                                        lambda link: rx.link(
                                            rx.code(link["short"], font_size="0.75rem"),
                                            href=link["url"],
                                            is_external=True,
                                        ),
                                    ),
                                    spacing="1",
                                    align="start",
                                ),
                            ),
                            spacing="2",
                            align="start",
                        ),
                    ),
                ),
                rx.heading("Saved instances", size="5"),
                rx.scroll_area(
                    instances_table(),
                    max_height="40vh",
                ),
                rx.grid(
                    # ── Left column ─────────────────────────────────────────
                    rx.accordion.root(
                        rx.accordion.item(
                            header="Create instance",
                            content=rx.vstack(
                                rx.text(
                                    f"Connected to {HORIZON_URL}. Instances are attached to a development user and placeholder wallet.",
                                    color_scheme="gray",
                                    size="2",
                                ),
                                create_form(),
                                spacing="4",
                            ),
                            value="create",
                        ),
                        collapsible=True,
                        type="single",
                        default_value="create",
                        width="100%",
                    ),
                    # ── Right column ────────────────────────────────────────
                    preview_panel(),
                    columns="2",
                    spacing="5",
                    width="100%",
                    align_items="start",
                ),
                spacing="5",
                align="start",
                width="100%",
            ),
            margin_left="244px",
            padding_top="24px",
            padding="8",
            padding_right="8",
            max_width="1400px",
            min_height="100vh",
            background="var(--gray-1)",
        ),
    )
