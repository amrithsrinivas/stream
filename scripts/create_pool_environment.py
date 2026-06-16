#!/usr/bin/env python3
"""
Create a test environment on Stellar testnet for Stream Rewards.

Generates:
  - 1 master/issuer account (funded via friendbot)
  - 1 or 2 custom assets issued by the master
  - 1 liquidity pool (either ASSET + XLM or ASSET_A + ASSET_B)
  - 101 funded accounts with trustlines and varying pool deposits

Outputs a JSON file with all account details for use in reward distribution testing.
"""

import json
import os
import sys
import time
from pathlib import Path

import requests
from stellar_sdk import (
    Asset,
    Keypair,
    LiquidityPoolAsset,
    LiquidityPoolDeposit,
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
NUM_ACCOUNTS = 101
INITIAL_XLM = "5"  # fund each test account with this much XLM
POOL_FEE_BPS = 30  # 0.3% pool fee

OUTPUT_FILE = Path(__file__).resolve().parent.parent / "test_environment.json"


# ── Helpers ────────────────────────────────────────────────────────────────


def _echo(msg: str) -> None:
    print(f"  {msg}")


def _fund_via_friendbot(public_key: str) -> None:
    """Fund an account on testnet using friendbot (10,000 XLM)."""
    resp = requests.get(f"{FRIENDBOT_URL}?addr={public_key}")
    if resp.status_code == 200:
        _echo(f"Funded {public_key[:8]}... via friendbot")
    else:
        # Friendbot may rate-limit or the account may already be funded
        detail = resp.json().get("detail", resp.text)
        raise RuntimeError(f"Friendbot failed for {public_key[:8]}...: {detail}")


def _load_or_fund(server: Server, secret: str) -> Keypair:
    """Load an account; fund it if it doesn't exist yet."""
    kp = Keypair.from_secret(secret)
    try:
        server.load_account(kp.public_key)
        _echo(f"Account {kp.public_key[:8]}... already exists")
    except NotFoundError:
        _fund_via_friendbot(kp.public_key)
        time.sleep(1)
    return kp


def _sign_and_submit(server: Server, tx: TransactionBuilder, kp: Keypair) -> dict:
    """Build, sign and submit a transaction. Returns the Horizon response."""
    tx = tx.build()
    tx.sign(kp)
    resp = server.submit_transaction(tx)
    return resp


# ── Main ───────────────────────────────────────────────────────────────────


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print("Usage: python scripts/create_pool_environment.py [1|2]")
        print()
        print("  1 = one custom asset + XLM pool")
        print("  2 = two custom asset pool (default)")
        print()
        print("Creates a full test environment on Stellar testnet with")
        print("101 funded accounts, custom assets, and a liquidity pool.")
        print("Output written to test_environment.json")
        sys.exit(0)

    asset_count = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    if asset_count not in (1, 2):
        print("Usage: python scripts/create_pool_environment.py [1|2]", file=sys.stderr)
        print("  1 = one custom asset + XLM pool", file=sys.stderr)
        print("  2 = two custom asset pool (default)", file=sys.stderr)
        sys.exit(1)

    server = Server(HORIZON_URL)
    print(f"Creating test environment on {HORIZON_URL}")
    print(f"  Pool type: {'ASSET + XLM' if asset_count == 1 else 'ASSET_A + ASSET_B'}")
    print(f"  Target accounts: {NUM_ACCOUNTS}")
    print()

    # ── 1. Master / issuer account ────────────────────────────────────
    print("1. Setting up master (issuer) account …")
    master_kp = Keypair.random()
    _load_or_fund(server, master_kp.secret)
    master_public = master_kp.public_key
    print(f"   Master: {master_public}")
    print()

    # ── 2. Define assets ──────────────────────────────────────────────
    print(f"2. Defining {asset_count} custom asset(s) …")
    assets: list[Asset] = []

    for idx in range(asset_count):
        code = f"AST{idx + 1}"
        asset = Asset(code, master_public)
        assets.append(asset)
        print(f"   Asset {idx + 1}: {code}:{master_public}")

    # ── 3. Create liquidity pool ──────────────────────────────────────
    print()
    print("3. Creating liquidity pool …")
    if asset_count == 1:
        pool_asset = LiquidityPoolAsset(Asset.native(), assets[0], fee=POOL_FEE_BPS)
    else:
        pool_asset = LiquidityPoolAsset(assets[0], assets[1], fee=POOL_FEE_BPS)

    master_account = server.load_account(master_public)

    # Establish trustline to the pool share asset
    _echo("Establishing pool share trustline …")
    tx = (
        TransactionBuilder(
            source_account=master_account,
            network_passphrase=NETWORK_PASSPHRASE,
            base_fee=BASE_FEE,
        )
        .set_timeout(30)
        .append_change_trust_op(asset=pool_asset)
    )
    _sign_and_submit(server, tx, master_kp)
    time.sleep(3)

    # ── 4. Initial pool deposit (1:1 ratio, 1000 units each side) ────
    print()
    print("4. Making initial pool deposit …")
    master_account = server.load_account(master_public)
    deposit_amount_a = "1000"
    deposit_amount_b = "1000"

    tx = (
        TransactionBuilder(
            source_account=master_account,
            network_passphrase=NETWORK_PASSPHRASE,
            base_fee=BASE_FEE,
        )
        .set_timeout(30)
        .append_liquidity_pool_deposit_op(
            liquidity_pool_id=pool_asset.liquidity_pool_id,
            max_amount_a=deposit_amount_a,
            max_amount_b=deposit_amount_b,
            min_price="0.5",
            max_price="2.0",
        )
    )
    _sign_and_submit(server, tx, master_kp)
    time.sleep(3)

    print(f"   Pool ID: {pool_asset.liquidity_pool_id}")

    # ── 5. Create & fund 101 accounts ─────────────────────────────────
    print()
    print(f"5. Creating {NUM_ACCOUNTS} accounts with trustlines and pool deposits …")
    created_accounts: list[dict] = []

    master_account = server.load_account(master_public)

    for i in range(NUM_ACCOUNTS):
        user_kp = Keypair.random()
        _fund_via_friendbot(user_kp.public_key)
        time.sleep(0.5)

        # Establish trustlines for each custom asset
        user_account = server.load_account(user_kp.public_key)
        tx_builder = TransactionBuilder(
            source_account=user_account,
            network_passphrase=NETWORK_PASSPHRASE,
            base_fee=BASE_FEE,
        ).set_timeout(30)
        for asset in assets:
            tx_builder.append_change_trust_op(asset=asset, limit=None)

        # Also establish trustline to the pool share asset
        tx_builder.append_change_trust_op(asset=pool_asset)

        tx_builder_resp = _sign_and_submit(server, tx_builder, user_kp)
        time.sleep(3)

        # Mint differing amounts of each custom asset to the user (1–20)
        master_account = server.load_account(master_public)
        mint_tx = TransactionBuilder(
            source_account=master_account,
            network_passphrase=NETWORK_PASSPHRASE,
            base_fee=BASE_FEE,
        ).set_timeout(30)

        balances: dict[str, str] = {}

        for asset in assets:
            amount = str(round(1 + (i % 20), 7))
            mint_tx.append_payment_op(
                destination=user_kp.public_key,
                asset=asset,
                amount=amount,
            )
            balances[f"{asset.code}:{asset.issuer}"] = amount

        _sign_and_submit(server, mint_tx, master_kp)
        time.sleep(3)

        # Deposit into the pool — match the ratio (1:1)
        user_account = server.load_account(user_kp.public_key)
        pool_deposit_amount = str(round(1 + (i % 20), 7))

        if asset_count == 1:
            # For XLM + ASSET pool, we need to deposit both XLM and the asset
            # Deposit same amount of XLM + custom asset
            pool_tx = (
                TransactionBuilder(
                    source_account=user_account,
                    network_passphrase=NETWORK_PASSPHRASE,
                    base_fee=BASE_FEE,
                )
                .set_timeout(30)
                .append_liquidity_pool_deposit_op(
                    liquidity_pool_id=pool_asset.liquidity_pool_id,
                    max_amount_a=pool_deposit_amount,
                    max_amount_b=pool_deposit_amount,
                    min_price="0.5",
                    max_price="2.0",
                )
            )
        else:
            pool_tx = (
                TransactionBuilder(
                    source_account=user_account,
                    network_passphrase=NETWORK_PASSPHRASE,
                    base_fee=BASE_FEE,
                )
                .set_timeout(30)
                .append_liquidity_pool_deposit_op(
                    liquidity_pool_id=pool_asset.liquidity_pool_id,
                    max_amount_a=pool_deposit_amount,
                    max_amount_b=pool_deposit_amount,
                    min_price="0.5",
                    max_price="2.0",
                )
            )

        _sign_and_submit(server, pool_tx, user_kp)
        time.sleep(3)

        balances["XLM"] = INITIAL_XLM

        entry = {
            "index": i,
            "public_key": user_kp.public_key,
            "secret_key": user_kp.secret,
            "balances": balances,
        }
        created_accounts.append(entry)

        if (i + 1) % 20 == 0:
            print(f"   … {i + 1}/{NUM_ACCOUNTS} accounts created")

    print(f"   Done. {len(created_accounts)} accounts ready.")

    # ── 6. Gather pool info ───────────────────────────────────────────
    print()
    print("6. Fetching pool details …")
    pool_info = (
        server.liquidity_pools().liquidity_pool(pool_asset.liquidity_pool_id).call()
    )
    pool_reserves = pool_info.get("reserves", [])

    # ── 7. Write output ───────────────────────────────────────────────
    print()
    print(f"7. Writing output to {OUTPUT_FILE} …")

    output = {
        "horizon_url": HORIZON_URL,
        "network_passphrase": NETWORK_PASSPHRASE,
        "master": {
            "public_key": master_public,
            "secret_key": master_kp.secret,
        },
        "assets": [f"{asset.code}:{asset.issuer}" for asset in assets],
        "pool": {
            "pool_id": pool_asset.liquidity_pool_id,
            "asset_a": pool_info.get("asset_a", ""),
            "asset_b": pool_info.get("asset_b", ""),
            "fee_bps": POOL_FEE_BPS,
            "reserves": pool_reserves,
        },
        "accounts": created_accounts,
    }

    OUTPUT_FILE.write_text(json.dumps(output, indent=2))
    print(f"   Wrote {len(created_accounts)} accounts to {OUTPUT_FILE}")
    print()
    print("Done! You can now:")
    print(f"  1. Import the master secret key into Stream Rewards wallets")
    print(
        f"  2. Create a reward instance using pool ID: {pool_asset.liquidity_pool_id}"
    )
    print(
        f"  3. Register one of the test accounts as a disallow entry to test exclusions"
    )
    print(f"  4. Run preview / execute to verify reward calculations")


if __name__ == "__main__":
    main()
