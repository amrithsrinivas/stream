import reflex as rx

from stream.components.sidebar import sidebar


def layout(page: rx.Component, *, title: str = "") -> rx.Component:
    """Wraps a page with the sidebar and consistent chrome."""
    return rx.fragment(
        sidebar(),
        rx.box(
            page,
            margin_left="220px",
            padding="6",
            min_height="100vh",
            background="var(--gray-1)",
        ),
    )
