import reflex as rx

from rxconfig import config
from stream import models  # noqa: F401
from stream.auth import AuthState
from stream.components.sidebar import sidebar
from stream.pages import auth, executions, instances, wallets  # noqa: F401


class State(rx.State):
    """Application state placeholder for the first Reflex screen."""


def _on_startup():
    """Called when the Reflex server starts."""
    import atexit
    import os

    from dotenv import load_dotenv

    load_dotenv()
    if os.environ.get("SCHEDULER_ENABLED", "").lower() == "true":
        from stream.scheduler import start_scheduler, stop_scheduler

        start_scheduler()
        atexit.register(stop_scheduler)
        print("[scheduler] started")


def _stat_card(label: str, value: str, icon: str, href: str) -> rx.Component:
    return rx.link(
        rx.card(
            rx.hstack(
                rx.icon(icon, size=28, color="var(--accent-9)"),
                rx.vstack(
                    rx.text(value, size="6", weight="bold"),
                    rx.text(label, size="2", color_scheme="gray"),
                    spacing="1",
                    align="start",
                ),
                spacing="4",
                align="center",
            ),
            size="2",
        ),
        href=href,
        underline="none",
        width="100%",
    )


def index() -> rx.Component:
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
                rx.heading("Dashboard", size="8"),
                rx.text(
                    "Manage Stellar liquidity pool reward distributions — wallets, instances, and execution history.",
                    color_scheme="gray",
                    size="4",
                ),
                rx.grid(
                    _stat_card("Registered wallets", "Wallets", "wallet", "/wallets"),
                    _stat_card("Active instances", "Instances", "layers", "/instances"),
                    _stat_card("Past executions", "History", "history", "/executions"),
                    rx.card(
                        rx.hstack(
                            rx.icon("zap", size=28, color="var(--accent-9)"),
                            rx.vstack(
                                rx.text("Scheduled", size="2", color_scheme="gray"),
                                rx.text(
                                    "Background scheduler with queue-based execution",
                                    size="2",
                                    color_scheme="gray",
                                ),
                                spacing="1",
                                align="start",
                            ),
                            spacing="4",
                            align="center",
                        ),
                        size="2",
                    ),
                    columns="2",
                    spacing="4",
                    width="100%",
                ),
                rx.card(
                    rx.vstack(
                        rx.hstack(
                            rx.icon("info", size=18, color="var(--accent-9)"),
                            rx.text("Quick start", weight="medium"),
                            spacing="2",
                            align="center",
                        ),
                        rx.divider(),
                        rx.vstack(
                            rx.hstack(
                                rx.badge(
                                    "1",
                                    variant="solid",
                                    color_scheme="blue",
                                    radius="full",
                                    width="24px",
                                    height="24px",
                                ),
                                rx.text(
                                    "Register a Stellar secret key on the", size="2"
                                ),
                                rx.link(
                                    "Wallets",
                                    href="/wallets",
                                    size="2",
                                    color_scheme="blue",
                                ),
                                rx.text("page.", size="2"),
                                spacing="2",
                                align="center",
                            ),
                            rx.hstack(
                                rx.badge(
                                    "2",
                                    variant="solid",
                                    color_scheme="blue",
                                    radius="full",
                                    width="24px",
                                    height="24px",
                                ),
                                rx.text("Create a reward instance on the", size="2"),
                                rx.link(
                                    "Instances",
                                    href="/instances",
                                    size="2",
                                    color_scheme="blue",
                                ),
                                rx.text("page.", size="2"),
                                spacing="2",
                                align="center",
                            ),
                            rx.hstack(
                                rx.badge(
                                    "3",
                                    variant="solid",
                                    color_scheme="blue",
                                    radius="full",
                                    width="24px",
                                    height="24px",
                                ),
                                rx.text(
                                    "Preview rewards to see calculated payouts.",
                                    size="2",
                                ),
                                spacing="2",
                                align="center",
                            ),
                            rx.hstack(
                                rx.badge(
                                    "4",
                                    variant="solid",
                                    color_scheme="blue",
                                    radius="full",
                                    width="24px",
                                    height="24px",
                                ),
                                rx.text(
                                    "Execute to submit real transactions.", size="2"
                                ),
                                spacing="2",
                                align="center",
                            ),
                            spacing="2",
                            align="start",
                        ),
                        spacing="3",
                        align="start",
                    ),
                    size="2",
                    width="100%",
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


app = rx.App()
app.add_page(index, title="Stream Rewards", on_load=AuthState.require_auth)
app.register_lifespan_task(_on_startup)
