#!/usr/bin/env python3
"""
Create a distribution account funded with 1000 of each custom asset.

Reads test_environment.json for the master key and asset definitions,
funds a new account via friendbot, establishes trustlines, and mints
1000 units of each custom asset from the master to the new account.

Prints the distribution account's secret key and public key.
"""

import json
import time
from pathlib import Path

import requests
from stellar_sdk import (
    Asset,
    Keypair,
    Network,
    Server,
    TransactionBuilder,
)
from stellar_sdk.exceptions import NotFoundError

# ── Configuration ──────────────────────────────────────────────────────────

HORIZON_URL = "https://horizon-testnet.stellar.org"
FRIENDBOT_URL = "https://friendbot.stellar.org"
NETWORK_PASSPHRASE = Network.TESTNET_NETWORK_PASSPHRASE
BASE_FEE = 100

ENV_FILE = Path(__file__).resolve().parent.parent / "test_environment.json"


def _fund_via_friendbot(public_key: str) -> None:
    resp = requests.get(f"{FRIENDBOT_URL}?addr={public_key}")
    if resp.status_code != 200:
        detail = resp.json().get("detail", resp.text)
        raise RuntimeError(f"Friendbot failed: {detail}")
    print(f"  Funded via friendbot")


def main() -> None:
    if not ENV_FILE.exists():
        print(f"Error: {ENV_FILE} not found. Run create_pool_environment.py first.")
        return

    env = json.loads(ENV_FILE.read_text())
    master_secret = env["master"]["secret_key"]
    asset_strings: list[str] = env["assets"]

    # Parse assets from "CODE:ISSUER" format
    assets: list[Asset] = []
    for s in asset_strings:
        code, issuer = s.split(":")
        assets.append(Asset(code, issuer))

    print(f"Creating distribution account with {len(assets)} asset(s):")
    for a in assets:
        print(f"  {a.code}:{a.issuer}")

    # ── Create & fund distribution account ────────────────────────────
    dist_kp = Keypair.random()
    server = Server(HORIZON_URL)

    try:
        server.load_account(dist_kp.public_key)
        print(f"  Account {dist_kp.public_key[:8]}... already exists, skipping fund")
    except NotFoundError:
        _fund_via_friendbot(dist_kp.public_key)
        time.sleep(1)

    # ── Trustlines + mint 1000 of each asset ──────────────────────────
    dist_account = server.load_account(dist_kp.public_key)
    master_kp = Keypair.from_secret(master_secret)

    # Establish trustlines
    tx = TransactionBuilder(
        source_account=dist_account,
        network_passphrase=NETWORK_PASSPHRASE,
        base_fee=BASE_FEE,
    ).set_timeout(30)
    for asset in assets:
        tx.append_change_trust_op(asset=asset, limit=None)

    built = tx.build()
    built.sign(dist_kp)
    server.submit_transaction(built)
    print("  Trustlines established")
    time.sleep(3)

    # Mint 1000 of each asset
    master_account = server.load_account(master_kp.public_key)
    mint_tx = TransactionBuilder(
        source_account=master_account,
        network_passphrase=NETWORK_PASSPHRASE,
        base_fee=BASE_FEE,
    ).set_timeout(30)
    for asset in assets:
        mint_tx.append_payment_op(
            destination=dist_kp.public_key,
            asset=asset,
            amount="1000",
        )

    built = mint_tx.build()
    built.sign(master_kp)
    server.submit_transaction(built)
    time.sleep(3)

    # ── Verify balances ───────────────────────────────────────────────
    final = server.accounts().account_id(dist_kp.public_key).call()
    print()
    print("Distribution account balances:")
    for b in final.get("balances", []):
        atype = b.get("asset_type", "")
        if atype == "native":
            code = "XLM"
        else:
            code = b.get("asset_code", atype)
        bal = f"{float(b.get('balance', 0)):,.7f}".rstrip("0").rstrip(".")
        print(f"  {code}: {bal}")

    print()
    print("────────────────────────────────────────────")
    print("Distribution account keys:")
    print(f"  Public: {dist_kp.public_key}")
    print(f"  Secret: {dist_kp.secret}")
    print("────────────────────────────────────────────")


if __name__ == "__main__":
    main()
