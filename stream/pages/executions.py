import os
from datetime import datetime, timezone

import reflex as rx
from dotenv import load_dotenv
from sqlmodel import select

from stream.auth import AuthenticatedState
from stream.models import RewardExecution, RewardInstance, RewardPayment

load_dotenv()

HORIZON_URL = os.environ.get("STREAM_HORIZON_URL")
if not HORIZON_URL:
    raise RuntimeError("STREAM_HORIZON_URL must be set in .env")


def _short(address: str) -> str:
    return f"{address[:4]}...{address[-4:]}" if len(address) > 10 else address


def _relative_time(utc_dt: datetime | None) -> str:
    """Return a human-readable relative time string like '10 mins ago'."""
    if utc_dt is None:
        return ""
    delta = datetime.now(timezone.utc) - utc_dt.replace(tzinfo=timezone.utc)
    seconds = int(delta.total_seconds())
    if seconds < 0:
        return ""
    if seconds < 60:
        return f"{seconds}s ago"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    if days < 30:
        return f"{days}d ago"
    weeks = days // 7
    return f"{weeks}w ago"


def _format_dt(utc_dt: datetime | None, tz_name: str) -> str:
    """Format a UTC datetime in the given timezone."""
    if utc_dt is None:
        return ""
    try:
        from zoneinfo import ZoneInfo

        local = utc_dt.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz_name))
    except Exception:
        local = utc_dt.replace(tzinfo=timezone.utc)
    return local.strftime("%Y-%m-%d %H:%M:%S")


def _format_dt_with_relative(utc_dt: datetime | None, tz_name: str) -> str:
    """Format a UTC datetime with a relative suffix like (10m ago)."""
    absolute = _format_dt(utc_dt, tz_name)
    rel = _relative_time(utc_dt)
    if absolute and rel:
        return f"{absolute} ({rel})"
    return absolute


def _status_badge(status: str) -> rx.Component:
    return rx.cond(
        status == "succeeded",
        rx.badge("Succeeded", color_scheme="green", size="1"),
        rx.cond(
            status == "failed",
            rx.badge("Failed", color_scheme="red", size="1"),
            rx.cond(
                status == "running",
                rx.badge("Running", color_scheme="blue", size="1"),
                rx.badge(status.capitalize(), color_scheme="gray", size="1"),
            ),
        ),
    )


class ExecutionsState(AuthenticatedState):
    executions: list[dict[str, str]] = []
    page_index: int = 0
    page_size: int = 10
    payments: list[dict[str, str]] = []
    selected_execution_id: str = ""
    selected_pool_name: str = ""
    selected_status: str = ""
    selected_error: str = ""
    selected_debug_log: str = ""
    user_timezone: str = "UTC"

    def _load_executions(self) -> bool:
        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.executions = []
                return False
            rows = session.exec(
                select(RewardExecution)
                .join(RewardInstance)
                .where(RewardInstance.user_id == user.id)
            ).all()
            results: list[dict[str, str]] = []
            for exec_row in sorted(rows, key=lambda r: r.created_at, reverse=True):
                instance = session.get(RewardInstance, exec_row.reward_instance_id)
                pool_name = instance.pool_name if instance else "(deleted)"
                results.append(
                    {
                        "id": str(exec_row.id or ""),
                        "pool_name": pool_name,
                        "status": exec_row.status,
                        "started_at": _format_dt_with_relative(
                            exec_row.started_at, self.user_timezone
                        ),
                        "finished_at": _format_dt_with_relative(
                            exec_row.finished_at, self.user_timezone
                        ),
                        "total_reward_amount": f"{exec_row.total_reward_amount:,.7f}".rstrip(
                            "0"
                        ).rstrip("."),
                        "eligible_provider_count": str(
                            exec_row.eligible_provider_count
                        ),
                        "transaction_count": str(exec_row.transaction_count),
                        "error_message": exec_row.error_message or "",
                        "has_debug": "true" if exec_row.debug_log else "false",
                    }
                )
            self.executions = results
            max_page_index = max((len(results) - 1) // self.page_size, 0)
            if self.page_index > max_page_index:
                self.page_index = max_page_index
            return True

    @rx.var
    def page_count(self) -> int:
        return max((len(self.executions) + self.page_size - 1) // self.page_size, 1)

    @rx.var
    def current_page(self) -> int:
        return self.page_index + 1

    @rx.var
    def has_previous_page(self) -> bool:
        return self.page_index > 0

    @rx.var
    def has_next_page(self) -> bool:
        return self.page_index < self.page_count - 1

    @rx.var
    def page_summary(self) -> str:
        total = len(self.executions)
        if total == 0:
            return "No executions"
        start = self.page_index * self.page_size + 1
        end = min(start + self.page_size - 1, total)
        return f"Showing {start}-{end} of {total} executions"

    @rx.var
    def paginated_executions(self) -> list[dict[str, str]]:
        start = self.page_index * self.page_size
        return self.executions[start : start + self.page_size]

    @rx.event
    def load_executions(self):
        if not self._load_executions():
            return rx.redirect("/login", replace=True)

    @rx.event
    def previous_page(self):
        if self.page_index > 0:
            self.page_index -= 1

    @rx.event
    def next_page(self):
        if self.page_index < self.page_count - 1:
            self.page_index += 1

    @rx.event
    def set_user_timezone(self, tz: str):
        if tz:
            self.user_timezone = tz

    @rx.event
    def view_payments(self, execution_id: str):
        self.selected_execution_id = execution_id
        self.payments = []
        self.selected_debug_log = ""
        self.selected_error = ""
        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                return rx.redirect("/login", replace=True)
            try:
                parsed_execution_id = int(execution_id)
            except ValueError:
                return
            execution = session.exec(
                select(RewardExecution)
                .join(RewardInstance)
                .where(
                    RewardExecution.id == parsed_execution_id,
                    RewardInstance.user_id == user.id,
                )
            ).first()
            if execution is None:
                return
            self.selected_status = execution.status
            self.selected_error = execution.error_message or ""
            self.selected_debug_log = execution.debug_log or ""
            instance = session.get(RewardInstance, execution.reward_instance_id)
            self.selected_pool_name = instance.pool_name if instance else "(deleted)"
            payment_rows = session.exec(
                select(RewardPayment)
                .where(RewardPayment.execution_id == execution.id)
                .order_by(RewardPayment.id)  # pyright: ignore[reportCallIssue]
            ).all()
            self.payments = [
                {
                    "address": p.recipient_address,
                    "address_short": _short(p.recipient_address),
                    "amount": f"{p.amount:,.7f}".rstrip("0").rstrip("."),
                    "tx_hash": p.transaction_hash or "",
                    "tx_hash_short": _short(p.transaction_hash or ""),
                    "op_index": str(p.operation_index)
                    if p.operation_index is not None
                    else "",
                    "status": p.status,
                }
                for p in payment_rows
            ]

    @rx.event
    def close_detail(self):
        self.selected_execution_id = ""
        self.payments = []
        self.selected_debug_log = ""
        self.selected_error = ""


def pagination_controls() -> rx.Component:
    return rx.hstack(
        rx.text(ExecutionsState.page_summary, size="2", color_scheme="gray"),
        rx.spacer(),
        rx.button(
            "Previous",
            size="1",
            variant="soft",
            disabled=~ExecutionsState.has_previous_page,
            on_click=ExecutionsState.previous_page,
        ),
        rx.text(
            f"Page {ExecutionsState.current_page} of {ExecutionsState.page_count}",
            size="2",
            color_scheme="gray",
        ),
        rx.button(
            "Next",
            size="1",
            variant="soft",
            disabled=~ExecutionsState.has_next_page,
            on_click=ExecutionsState.next_page,
        ),
        width="100%",
        align="center",
        spacing="3",
    )


def executions_table() -> rx.Component:
    return rx.vstack(
        rx.table.root(
            rx.table.header(
                rx.table.row(
                    rx.table.column_header_cell("Pool"),
                    rx.table.column_header_cell("Status"),
                    rx.table.column_header_cell("Started"),
                    rx.table.column_header_cell("Finished"),
                    rx.table.column_header_cell("Total"),
                    rx.table.column_header_cell("Recipients"),
                    rx.table.column_header_cell("TXs"),
                    rx.table.column_header_cell("Actions"),
                ),
            ),
            rx.table.body(
                rx.foreach(
                    ExecutionsState.paginated_executions,
                    lambda exec_row: rx.table.row(
                        rx.table.cell(
                            rx.text(exec_row["pool_name"], weight="medium"),
                        ),
                        rx.table.cell(_status_badge(exec_row["status"])),
                        rx.table.cell(exec_row["started_at"]),
                        rx.table.cell(exec_row["finished_at"]),
                        rx.table.cell(exec_row["total_reward_amount"]),
                        rx.table.cell(exec_row["eligible_provider_count"]),
                        rx.table.cell(exec_row["transaction_count"]),
                        rx.table.cell(
                            rx.hstack(
                                rx.cond(
                                    exec_row["has_debug"] == "true",
                                    rx.badge("Log", color_scheme="orange", size="1"),
                                ),
                                rx.button(
                                    "View",
                                    size="1",
                                    variant="soft",
                                    on_click=ExecutionsState.view_payments(
                                        exec_row["id"]
                                    ),
                                ),
                                spacing="1",
                            ),
                        ),
                        align="center",
                    ),
                ),
            ),
            variant="surface",
            size="2",
            width="100%",
        ),
        pagination_controls(),
        spacing="3",
        width="100%",
    )


def debug_log_section() -> rx.Component:
    return rx.cond(
        (ExecutionsState.selected_debug_log != "")
        | (ExecutionsState.selected_error != ""),
        rx.vstack(
            rx.cond(
                ExecutionsState.selected_error != "",
                rx.callout(
                    ExecutionsState.selected_error,
                    color_scheme="red",
                    title="Error",
                ),
            ),
            rx.cond(
                ExecutionsState.selected_debug_log != "",
                rx.card(
                    rx.vstack(
                        rx.hstack(
                            rx.icon("terminal", size=16, color="var(--accent-9)"),
                            rx.text("Debug log", weight="medium", size="2"),
                            spacing="2",
                            align="center",
                        ),
                        rx.scroll_area(
                            rx.box(
                                rx.text(
                                    ExecutionsState.selected_debug_log,
                                    font_family="monospace",
                                    white_space="pre-wrap",
                                    font_size="0.7rem",
                                ),
                                padding="3",
                                border_radius="6px",
                                background="var(--gray-3)",
                                width="100%",
                            ),
                            max_height="300px",
                            width="100%",
                        ),
                        spacing="2",
                        align="start",
                    ),
                    size="1",
                    width="100%",
                ),
            ),
            spacing="2",
            width="100%",
        ),
    )


def payments_table() -> rx.Component:
    return rx.vstack(
        rx.hstack(
            rx.heading(
                f"Execution detail — {ExecutionsState.selected_pool_name}",
                size="5",
            ),
            _status_badge(ExecutionsState.selected_status),
            rx.spacer(),
            rx.button(
                "Close",
                size="1",
                variant="soft",
                on_click=ExecutionsState.close_detail,
            ),
            width="100%",
        ),
        debug_log_section(),
        rx.table.root(
            rx.table.header(
                rx.table.row(
                    rx.table.column_header_cell("Recipient"),
                    rx.table.column_header_cell("Amount"),
                    rx.table.column_header_cell("TX hash"),
                    rx.table.column_header_cell("Op"),
                    rx.table.column_header_cell("Status"),
                ),
            ),
            rx.table.body(
                rx.foreach(
                    ExecutionsState.payments,
                    lambda p: rx.table.row(
                        rx.table.cell(
                            rx.code(p["address_short"], title=p["address"]),
                        ),
                        rx.table.cell(p["amount"]),
                        rx.table.cell(
                            rx.cond(
                                p["tx_hash"] != "",
                                rx.link(
                                    rx.code(
                                        p["tx_hash_short"],
                                        font_size="0.75rem",
                                        title=p["tx_hash"],
                                    ),
                                    href=f"{HORIZON_URL}/transactions/{p['tx_hash']}",
                                    is_external=True,
                                ),
                                rx.text("\u2014", color_scheme="gray"),
                            ),
                        ),
                        rx.table.cell(p["op_index"]),
                        rx.table.cell(
                            rx.cond(
                                p["status"] == "submitted",
                                rx.badge("Submitted", color_scheme="green", size="1"),
                                rx.badge("Pending", color_scheme="gray", size="1"),
                            ),
                        ),
                        align="center",
                    ),
                ),
            ),
            variant="surface",
            size="2",
            width="100%",
        ),
        spacing="3",
        width="100%",
    )


@rx.page(
    route="/executions",
    title="Execution History",
    on_load=ExecutionsState.load_executions,
)
def executions() -> rx.Component:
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
                rx.hstack(
                    rx.heading("Execution History", size="8"),
                    rx.spacer(),
                    rx.button(
                        rx.icon("refresh-cw", size=16),
                        "Refresh",
                        size="2",
                        variant="soft",
                        on_click=ExecutionsState.load_executions,
                    ),
                    width="100%",
                ),
                rx.text(
                    "Review past reward distributions with full payment details.",
                    color_scheme="gray",
                    size="4",
                ),
                rx.cond(
                    ExecutionsState.selected_execution_id != "",
                    payments_table(),
                    executions_table(),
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
