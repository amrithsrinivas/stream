import reflex as rx

from stream.auth import AuthState


def _auth_shell(title: str, subtitle: str, form: rx.Component) -> rx.Component:
    return rx.center(
        rx.card(
            rx.vstack(
                rx.hstack(
                    rx.icon("zap", size=28, color="var(--accent-9)"),
                    rx.heading("Stream", size="7", color="var(--accent-9)"),
                    spacing="2",
                    align="center",
                ),
                rx.vstack(
                    rx.heading(title, size="6"),
                    rx.text(subtitle, color_scheme="gray", size="2"),
                    spacing="1",
                    align="center",
                ),
                form,
                spacing="5",
                align="center",
                width="100%",
            ),
            size="3",
            width="420px",
            max_width="calc(100vw - 32px)",
        ),
        min_height="100vh",
        background="var(--gray-1)",
        padding="4",
    )


@rx.page(route="/login", title="Log in", on_load=AuthState.load_current_user)
def login() -> rx.Component:
    return _auth_shell(
        "Log in",
        "Access your Stellar reward dashboard.",
        rx.vstack(
            rx.form(
                rx.vstack(
                    rx.vstack(
                        rx.text("Email", weight="medium"),
                        rx.input(
                            name="email",
                            type="email",
                            placeholder="you@example.com",
                            width="100%",
                        ),
                        spacing="1",
                        width="100%",
                        align="start",
                    ),
                    rx.vstack(
                        rx.text("Password", weight="medium"),
                        rx.input(
                            name="password",
                            type="password",
                            placeholder="Your password",
                            width="100%",
                        ),
                        spacing="1",
                        width="100%",
                        align="start",
                    ),
                    rx.button("Log in", type="submit", width="100%"),
                    spacing="3",
                    width="100%",
                ),
                on_submit=AuthState.login,
                reset_on_submit=False,
                width="100%",
            ),
            rx.cond(
                AuthState.auth_error != "",
                rx.callout(AuthState.auth_error, color_scheme="red", width="100%"),
            ),
            rx.text(
                "Accounts are created by an administrator.",
                size="2",
                color_scheme="gray",
            ),
            spacing="3",
            width="100%",
        ),
    )
