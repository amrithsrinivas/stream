import reflex as rx

from stream.auth import AuthState


class SidebarState(rx.State):
    """Tracks which route is active for sidebar highlighting."""

    @rx.var
    def current_route(self) -> str:
        return self.router.page.path if self.router else "/"


def _nav_item(label: str, href: str, icon: str) -> rx.Component:
    active = SidebarState.current_route == href
    return rx.link(
        rx.hstack(
            rx.icon(
                icon,
                size=18,
                color=rx.cond(active, "var(--accent-11)", "var(--gray-11)"),
            ),
            rx.text(
                label,
                weight=rx.cond(active, "medium", "regular"),
                color=rx.cond(active, "var(--accent-11)", "var(--gray-11)"),
            ),
            spacing="3",
            align="center",
            width="100%",
            padding_x="3",
            padding_y="2",
            border_radius="6px",
            background=rx.cond(active, "var(--accent-3)", "transparent"),
        ),
        href=href,
        width="100%",
        underline="none",
    )


def sidebar() -> rx.Component:
    return rx.vstack(
        # ── Brand ──────────────────────────────
        rx.hstack(
            rx.icon("zap", size=24, color="var(--accent-9)"),
            rx.heading("Stream", size="6", color="var(--accent-9)"),
            spacing="2",
            align="center",
            padding_x="3",
            padding_y="4",
        ),
        rx.divider(),
        # ── Nav items ──────────────────────────
        rx.vstack(
            _nav_item("Home", "/", "home"),
            _nav_item("Wallets", "/wallets", "wallet"),
            _nav_item("Instances", "/instances", "layers"),
            _nav_item("Executions", "/executions", "history"),
            spacing="1",
            width="100%",
        ),
        rx.spacer(),
        # ── Footer ─────────────────────────────
        rx.vstack(
            rx.divider(),
            rx.cond(
                AuthState.email != "",
                rx.vstack(
                    rx.text(
                        AuthState.email,
                        size="1",
                        color_scheme="gray",
                        width="100%",
                        overflow="hidden",
                        text_overflow="ellipsis",
                        white_space="nowrap",
                    ),
                    rx.button(
                        rx.icon("log-out", size=14),
                        "Log out",
                        size="1",
                        variant="soft",
                        color_scheme="red",
                        width="100%",
                        on_click=AuthState.logout,
                    ),
                    spacing="2",
                    width="100%",
                ),
            ),
            rx.color_mode.button(
                variant="soft",
                size="1",
                width="100%",
            ),
            rx.text(
                "Stream v0.1",
                size="1",
                color_scheme="gray",
                text_align="center",
                width="100%",
            ),
            spacing="2",
            width="100%",
            padding_x="3",
            padding_y="3",
        ),
        height="100vh",
        width="220px",
        padding_top="24px",
        padding_y="2",
        border_right="1px solid var(--gray-5)",
        position="fixed",
        left="0",
        top="0",
        background="var(--gray-1)",
    )
