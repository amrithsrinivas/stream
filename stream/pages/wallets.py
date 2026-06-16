import os
from datetime import datetime, timezone
from typing import Any

import reflex as rx
from dotenv import load_dotenv
from sqlmodel import select
from stellar_sdk import Keypair, Server
from stellar_sdk.exceptions import Ed25519SecretSeedInvalidError

from stream.auth import AuthenticatedState
from stream.crypto import encrypt
from stream.models import UserDisallow, Wallet

load_dotenv()

HORIZON_URL = os.environ.get("STREAM_HORIZON_URL")
if not HORIZON_URL:
    raise RuntimeError("STREAM_HORIZON_URL must be set in .env")


def _short(address: str) -> str:
    return f"{address[:4]}...{address[-4:]}" if len(address) > 10 else address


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


def _wallet_to_row(wallet: Wallet, tz_name: str = "UTC") -> dict[str, str]:
    return {
        "id": str(wallet.id or ""),
        "public_key": wallet.public_key,
        "label": wallet.label,
        "created_at": _format_dt(wallet.created_at, tz_name),
    }


class WalletsState(AuthenticatedState):
    wallets: list[dict[str, str]] = []
    form_error: str = ""
    form_success: str = ""
    balances: list[dict[str, str]] = []
    balance_wallet_label: str = ""
    balance_error: str = ""
    user_timezone: str = "UTC"

    # ── Disallow state ───────────────────────────────────────────────────
    disallow_list: list[dict[str, str]] = []
    disallow_error: str = ""
    disallow_success: str = ""

    def _load_wallets(self) -> bool:
        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.wallets = []
                return False
            rows = session.exec(
                select(Wallet)
                .where(Wallet.user_id == user.id)
                .order_by(Wallet.created_at.desc())  # pyright: ignore[reportCallIssue]
            ).all()
            self.wallets = [_wallet_to_row(row, self.user_timezone) for row in rows]
            return True

    def _load_disallows(self) -> bool:
        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.disallow_list = []
                return False
            rows = session.exec(
                select(UserDisallow)
                .where(UserDisallow.user_id == user.id)
                .order_by(UserDisallow.created_at.desc())  # pyright: ignore[reportCallIssue]
            ).all()
            self.disallow_list = [
                {
                    "id": str(row.id or ""),
                    "address": row.address,
                    "address_short": _short(row.address),
                }
                for row in rows
            ]
            return True

    @rx.event
    def load_wallets(self):
        if not self._load_wallets():
            return rx.redirect("/login", replace=True)
        self._load_disallows()

    @rx.event
    def set_user_timezone(self, tz: str):
        if tz:
            self.user_timezone = tz

    @rx.event
    def register_wallet(self, form_data: dict[str, Any]):
        self.form_error = ""
        self.form_success = ""

        secret_key = (form_data.get("secret_key") or "").strip()
        label = (form_data.get("label") or "").strip() or "Default wallet"

        if not secret_key:
            self.form_error = "Secret key is required."
            return

        if not secret_key.startswith("S"):
            self.form_error = "Secret key must start with 'S'."
            return

        try:
            keypair = Keypair.from_secret(secret_key)
        except Ed25519SecretSeedInvalidError:
            self.form_error = "Invalid Stellar secret key."
            return
        except Exception:
            self.form_error = "Could not parse secret key."
            return

        public_key = keypair.public_key

        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.form_error = "Please log in to register wallets."
                return rx.redirect("/login", replace=True)
            existing = session.exec(
                select(Wallet).where(
                    Wallet.user_id == user.id,
                    Wallet.public_key == public_key,
                )
            ).first()
            if existing:
                self.form_error = "A wallet with this public key already exists."
                return

            encrypted = encrypt(secret_key)
            wallet = Wallet(
                user_id=user.id,
                public_key=public_key,
                encrypted_secret_key=encrypted,
                label=label,
            )
            session.add(wallet)
            session.commit()

        self.form_success = f"Wallet {public_key[:4]}...{public_key[-4:]} registered."
        self._load_wallets()

    @rx.event
    def delete_wallet(self, wallet_id: str):
        self.form_error = ""
        self.form_success = ""
        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.form_error = "Please log in to delete wallets."
                return rx.redirect("/login", replace=True)
            try:
                parsed_wallet_id = int(wallet_id)
            except ValueError:
                self.form_error = "Wallet not found."
                return
            wallet = session.exec(
                select(Wallet).where(
                    Wallet.id == parsed_wallet_id,
                    Wallet.user_id == user.id,
                )
            ).first()
            if wallet is None:
                self.form_error = "Wallet not found."
                return
            session.delete(wallet)
            session.commit()
        self.form_success = "Wallet deleted."
        self._load_wallets()

    @rx.event
    def load_balances(self, wallet_id: str):
        self.balances = []
        self.balance_error = ""
        self.balance_wallet_label = ""
        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.balance_error = "Please log in to view balances."
                return rx.redirect("/login", replace=True)
            try:
                parsed_wallet_id = int(wallet_id)
            except ValueError:
                self.balance_error = "Wallet not found."
                return
            wallet = session.exec(
                select(Wallet).where(
                    Wallet.id == parsed_wallet_id,
                    Wallet.user_id == user.id,
                )
            ).first()
            if wallet is None:
                self.balance_error = "Wallet not found."
                return
            self.balance_wallet_label = wallet.label or wallet.public_key[:8]
            server = Server(HORIZON_URL)
            try:
                account = server.accounts().account_id(wallet.public_key).call()
            except Exception as exc:
                self.balance_error = f"Could not fetch balances: {exc}"
                return
            results: list[dict[str, str]] = []
            for b in account.get("balances", []):
                atype = b.get("asset_type", "")
                if atype == "native":
                    code = "XLM"
                else:
                    code = b.get("asset_code", atype)
                results.append(
                    {
                        "asset": code,
                        "balance": f"{float(b.get('balance', 0)):,.7f}".rstrip(
                            "0"
                        ).rstrip("."),
                    }
                )
            self.balances = results

    @rx.event
    def close_balances(self):
        self.balances = []
        self.balance_wallet_label = ""
        self.balance_error = ""

    # ── Disallow actions ─────────────────────────────────────────────────

    @rx.event
    def add_disallow(self, form_data: dict[str, Any]):
        self.disallow_error = ""
        self.disallow_success = ""
        address = (form_data.get("address") or "").strip()

        if not address:
            self.disallow_error = "Stellar address is required."
            return

        if not address.startswith("G"):
            self.disallow_error = "Stellar public keys must start with 'G'."
            return

        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.disallow_error = "Please log in to manage excluded addresses."
                return rx.redirect("/login", replace=True)
            existing = session.exec(
                select(UserDisallow).where(
                    UserDisallow.user_id == user.id,
                    UserDisallow.address == address,
                )
            ).first()
            if existing:
                self.disallow_error = "This address is already in the disallow list."
                return

            disallow = UserDisallow(user_id=user.id, address=address)
            session.add(disallow)
            session.commit()

        self.disallow_success = f"Address {_short(address)} added to disallow list."
        self._load_disallows()

    @rx.event
    def remove_disallow(self, disallow_id: str):
        self.disallow_error = ""
        self.disallow_success = ""
        with rx.session() as session:
            user = self._current_user(session)
            if user is None or user.id is None:
                self.disallow_error = "Please log in to manage excluded addresses."
                return rx.redirect("/login", replace=True)
            try:
                parsed_disallow_id = int(disallow_id)
            except ValueError:
                self.disallow_error = "Disallow entry not found."
                return
            row = session.exec(
                select(UserDisallow).where(
                    UserDisallow.id == parsed_disallow_id,
                    UserDisallow.user_id == user.id,
                )
            ).first()
            if row is None:
                self.disallow_error = "Disallow entry not found."
                return
            session.delete(row)
            session.commit()
        self.disallow_success = "Address removed from disallow list."
        self._load_disallows()


def wallets_table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                rx.table.column_header_cell("Label"),
                rx.table.column_header_cell("Public key"),
                rx.table.column_header_cell("Created"),
                rx.table.column_header_cell("Actions"),
            ),
        ),
        rx.table.body(
            rx.foreach(
                WalletsState.wallets,
                lambda wallet: rx.table.row(
                    rx.table.cell(rx.text(wallet["label"], weight="medium")),
                    rx.table.cell(
                        rx.code(
                            wallet["public_key"][:8]
                            + "..."
                            + wallet["public_key"][-8:],
                            title=wallet["public_key"],
                        ),
                    ),
                    rx.table.cell(wallet["created_at"]),
                    rx.table.cell(
                        rx.hstack(
                            rx.button(
                                "Balances",
                                size="1",
                                variant="soft",
                                color_scheme="blue",
                                on_click=WalletsState.load_balances(wallet["id"]),
                            ),
                            rx.button(
                                "Delete",
                                size="1",
                                color_scheme="red",
                                variant="soft",
                                on_click=WalletsState.delete_wallet(wallet["id"]),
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


def disallow_table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                rx.table.column_header_cell("Address"),
                rx.table.column_header_cell("Actions"),
            ),
        ),
        rx.table.body(
            rx.foreach(
                WalletsState.disallow_list,
                lambda row: rx.table.row(
                    rx.table.cell(
                        rx.code(row["address_short"], title=row["address"]),
                    ),
                    rx.table.cell(
                        rx.button(
                            "Remove",
                            size="1",
                            color_scheme="red",
                            variant="soft",
                            on_click=WalletsState.remove_disallow(row["id"]),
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


def disallow_panel() -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.hstack(
                rx.icon("shield-off", size=20, color="var(--accent-9)"),
                rx.heading("Excluded addresses", size="5"),
                spacing="2",
                align="center",
            ),
            rx.text(
                "Addresses in this list will be excluded from reward distributions across all your instances.",
                color_scheme="gray",
                size="2",
            ),
            rx.form(
                rx.hstack(
                    rx.input(
                        name="address",
                        placeholder="G...",
                        width="100%",
                    ),
                    rx.button("Add", type="submit", flex_shrink="0"),
                    spacing="2",
                    width="100%",
                ),
                on_submit=WalletsState.add_disallow,
                reset_on_submit=True,
                width="100%",
            ),
            rx.cond(
                WalletsState.disallow_error != "",
                rx.callout(WalletsState.disallow_error, color_scheme="red"),
            ),
            rx.cond(
                WalletsState.disallow_success != "",
                rx.callout(WalletsState.disallow_success, color_scheme="green"),
            ),
            rx.cond(
                WalletsState.disallow_list.length() > 0,
                rx.scroll_area(
                    disallow_table(),
                    max_height="300px",
                    width="100%",
                ),
                rx.text(
                    "No addresses have been excluded yet.",
                    color_scheme="gray",
                    size="2",
                ),
            ),
            spacing="3",
            align="start",
        ),
        width="100%",
    )


@rx.page(route="/wallets", title="Wallets", on_load=WalletsState.load_wallets)
def wallets() -> rx.Component:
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
                rx.heading("Wallets", size="8"),
                rx.text(
                    "Register Stellar secret keys for reward distributions.",
                    color_scheme="gray",
                    size="4",
                ),
                rx.cond(
                    (WalletsState.balances.length() > 0)
                    | (WalletsState.balance_error != ""),
                    rx.card(
                        rx.vstack(
                            rx.hstack(
                                rx.icon("wallet", size=18, color="var(--accent-9)"),
                                rx.heading(
                                    f"Balances \u2014 {WalletsState.balance_wallet_label}",
                                    size="4",
                                ),
                                rx.spacer(),
                                rx.button(
                                    "Close",
                                    size="1",
                                    variant="soft",
                                    on_click=WalletsState.close_balances,
                                ),
                                width="100%",
                            ),
                            rx.cond(
                                WalletsState.balance_error != "",
                                rx.callout(
                                    WalletsState.balance_error, color_scheme="red"
                                ),
                                rx.table.root(
                                    rx.table.header(
                                        rx.table.row(
                                            rx.table.column_header_cell("Asset"),
                                            rx.table.column_header_cell("Balance"),
                                        )
                                    ),
                                    rx.table.body(
                                        rx.foreach(
                                            WalletsState.balances,
                                            lambda b: rx.table.row(
                                                rx.table.cell(b["asset"]),
                                                rx.table.cell(
                                                    rx.text(
                                                        b["balance"], weight="medium"
                                                    )
                                                ),
                                                align="center",
                                            ),
                                        )
                                    ),
                                    variant="surface",
                                    size="2",
                                    width="100%",
                                ),
                            ),
                            spacing="3",
                            align="start",
                        ),
                        width="100%",
                    ),
                ),
                rx.grid(
                    rx.card(
                        rx.vstack(
                            rx.hstack(
                                rx.icon("key", size=20, color="var(--accent-9)"),
                                rx.heading("Register wallet", size="5"),
                                spacing="2",
                                align="center",
                            ),
                            rx.text(
                                "Paste a Stellar secret key. The public key is derived automatically.",
                                color_scheme="gray",
                                size="2",
                            ),
                            rx.form(
                                rx.vstack(
                                    rx.vstack(
                                        rx.text("Wallet label", weight="medium"),
                                        rx.input(
                                            name="label",
                                            placeholder="My signing wallet",
                                            width="100%",
                                        ),
                                        spacing="1",
                                        width="100%",
                                    ),
                                    rx.vstack(
                                        rx.text("Secret key", weight="medium"),
                                        rx.input(
                                            name="secret_key",
                                            placeholder="S...",
                                            type="password",
                                            width="100%",
                                        ),
                                        spacing="1",
                                        width="100%",
                                    ),
                                    rx.button("Register", type="submit", width="100%"),
                                    spacing="3",
                                ),
                                on_submit=WalletsState.register_wallet,
                                reset_on_submit=True,
                            ),
                            rx.cond(
                                WalletsState.form_error != "",
                                rx.callout(WalletsState.form_error, color_scheme="red"),
                            ),
                            rx.cond(
                                WalletsState.form_success != "",
                                rx.callout(
                                    WalletsState.form_success, color_scheme="green"
                                ),
                            ),
                            spacing="3",
                            align="start",
                        ),
                        width="100%",
                    ),
                    rx.vstack(
                        rx.hstack(
                            rx.icon("list", size=20, color="var(--accent-9)"),
                            rx.heading("Registered wallets", size="5"),
                            spacing="2",
                            align="center",
                        ),
                        wallets_table(),
                        spacing="3",
                        width="100%",
                    ),
                    columns="2",
                    spacing="5",
                    width="100%",
                    align_items="start",
                ),
                disallow_panel(),
                spacing="5",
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
