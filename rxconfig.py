import os

import reflex as rx

config = rx.Config(
    app_name="stream",
    db_url=os.environ.get("STREAM_DB_URL", "sqlite:///stream.db"),
    engine_params={"connect_args": {"check_same_thread": False}},
    plugins=[
        rx.plugins.SitemapPlugin(),
        rx.plugins.TailwindV4Plugin(),
    ],
)
