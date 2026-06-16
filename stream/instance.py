import time

from stellar_sdk import (
    Asset,
    Keypair,
    Network,
    Server,
    TransactionBuilder,
    TransactionEnvelope,
)


# Easy way to normalize and compare trustline (has trustline etc)
class TrustlineAsset:
    def __init__(
        self, asset_type: str, asset_code: str, asset_issuer: str, asset_amount: float
    ):

        self.asset_type = asset_type
        self.asset_code = asset_code
        self.asset_issuer = asset_issuer
        self.asset_amount = asset_amount


# This account object represents pool shares and trustlines (minimum required data)
class Account:
    def __init__(
        self, address: str, trustlines: list[dict], liquidity_pool_share: float
    ):
        self.address = address
        self.liquidity_pool_share = liquidity_pool_share

        # Serialize to TrustlineAsset class
        self.trustlines = [
            TrustlineAsset(
                trustline["asset_type"],
                trustline["asset_code"],
                trustline["asset_issuer"],
                trustline["balance"],
            )
            for trustline in trustlines
            if trustline["asset_type"] in ["credit_alphanum4", "credit_alphanum12"]
        ]

    def has_trustline(self, trustline: TrustlineAsset) -> bool:
        for my_trustline in self.trustlines:
            if (
                my_trustline.asset_code == trustline.asset_code
                and my_trustline.asset_issuer == trustline.asset_issuer
            ):
                return True

        return False


class RewardParticipant:
    def __init__(self, account: Account, reward_amount: float):
        self.account = account
        self.reward_amount = reward_amount


# Runs queries, builds and sends transactions
class Instance:
    def __init__(
        self,
        pool_name: str,
        pool_id: str,
        reward_asset_type: str,
        reward_asset_code: str,
        reward_asset_issuer: str,
        reward_amount: float,
        minimum_payment: float,
        memo: str,
        disallow: list[str],
        horizon_url: str,
        secret_key: str,
        base_fee: int,
    ):
        self.secret_key = secret_key
        self.requires_trustline_check = True
        self.pool_name = pool_name
        self.pool_id = pool_id
        self.reward_asset_type = reward_asset_type
        self.reward_asset_code = reward_asset_code
        self.reward_asset_issuer = reward_asset_issuer
        self.reward_amount = reward_amount
        self.server = Server(horizon_url)
        self.disallow = disallow
        self.minimum_payment = minimum_payment
        self.base_fee = base_fee
        self.memo = memo

        # Auto-detect network passphrase from horizon URL
        if "testnet" in horizon_url.lower():
            self.network_passphrase = Network.TESTNET_NETWORK_PASSPHRASE
        elif "futurenet" in horizon_url.lower():
            self.network_passphrase = Network.FUTURENET_NETWORK_PASSPHRASE
        else:
            self.network_passphrase = Network.PUBLIC_NETWORK_PASSPHRASE

        # Find out if trustline_check is True/False by querying the liquidity pool
        liquidity_pool_query = (
            self.server.liquidity_pools().liquidity_pool(pool_id).call()
        )
        for reserve in liquidity_pool_query["reserves"]:
            if (
                self.reward_asset_type == "native"
                or reserve["asset"]
                == f"{self.reward_asset_code}:{self.reward_asset_issuer}"
            ):
                self.requires_trustline_check = False

    def get_pool_voters_and_eligible_shares(self) -> tuple[list[Account], float]:
        provider_list = []
        eligible_shares = 0

        # Fetch the accounts of this liquidity pool
        query = self.server.accounts().limit(200).for_liquidity_pool(self.pool_id)

        requires_asset = TrustlineAsset(
            self.reward_asset_type, self.reward_asset_code, self.reward_asset_issuer, 0
        )

        accounts = query.call()
        disallowed_addresses = set(self.disallow)

        while True:
            if len(accounts["_embedded"]["records"]) > 0:
                for account in accounts["_embedded"]["records"]:
                    pool_share = 0
                    # Find the account's pool share of the instance pool
                    for balance in account["balances"]:
                        if (
                            balance["asset_type"] == "liquidity_pool_shares"
                            and balance["liquidity_pool_id"] == self.pool_id
                        ):
                            pool_share = float(balance["balance"])

                    account_object = Account(
                        address=account["id"],
                        trustlines=account["balances"],
                        liquidity_pool_share=float(pool_share),
                    )

                    if account_object.address in disallowed_addresses:
                        continue

                    if (not self.requires_trustline_check) or (
                        account_object.has_trustline(requires_asset)
                    ):
                        provider_list.append(account_object)
                        eligible_shares += account_object.liquidity_pool_share
                accounts = query.next()
            else:
                break

        return provider_list, eligible_shares

    # Using the eligible pool shares, calculate the rewards for each account
    def calculate_reward_values(self) -> list[RewardParticipant]:

        reward_participants = []

        liquidity_pool_providers, eligible_pool_shares = (
            self.get_pool_voters_and_eligible_shares()
        )
        if eligible_pool_shares <= 0:
            return reward_participants

        for provider in liquidity_pool_providers:
            reward = round(
                self.reward_amount
                * (provider.liquidity_pool_share / eligible_pool_shares),
                7,
            )
            if self.minimum_payment <= reward and reward > 0.0000001:
                reward_participants.append(
                    RewardParticipant(account=provider, reward_amount=reward)
                )

        return reward_participants

    def build_and_sign(self, transaction: TransactionBuilder) -> TransactionEnvelope:
        transaction = transaction.build()
        keypair = Keypair.from_secret(self.secret_key)
        transaction.sign(keypair)
        return transaction

    # Broadcast payments on the stellar blockchain after building them
    def send_payments(self) -> list[str]:
        if not self.reward_amount <= 0:
            reward_participants = self.calculate_reward_values()

            operations = 0

            keypair = Keypair.from_secret(self.secret_key)
            public_key = keypair.public_key

            print(f"[DEBUG] public_key  = {public_key}")
            print(f"[DEBUG] horizon_url = {self.server}")

            source_account = self.server.load_account(public_key)

            for balance in (
                source_account.raw_data.get("balances", [])
                if source_account.raw_data
                else []
            ):
                print(f"[DEBUG] balance = {balance}")

            network_passphrase = self.network_passphrase
            print(f"[DEBUG] network_passphrase = {network_passphrase}")

            print(f"[DEBUG] sequence = {source_account.sequence}")
            print(f"[DEBUG] num_recipients = {len(reward_participants)}")
            print(f"[DEBUG] reward_asset_type = {self.reward_asset_type}")
            print(f"[DEBUG] reward_asset_code = {self.reward_asset_code}")
            print(f"[DEBUG] reward_asset_issuer = {self.reward_asset_issuer}")
            print(f"[DEBUG] reward_amount = {self.reward_amount}")
            print(f"[DEBUG] memo = {self.memo}")
            print(f"[DEBUG] base_fee = {self.base_fee}")

            transaction = (
                TransactionBuilder(
                    source_account=source_account,
                    network_passphrase=network_passphrase,
                    base_fee=self.base_fee,
                )
                .set_timeout(300)
                .add_text_memo(self.memo)
            )

            payment_asset = (
                Asset.native()
                if self.reward_asset_type == "native"
                else Asset(self.reward_asset_code, self.reward_asset_issuer)
            )
            for recipient in reward_participants:
                operations += 1

                transaction.append_payment_op(
                    destination=recipient.account.address,
                    asset=payment_asset,
                    amount=str(recipient.reward_amount),
                )
                # When operations is 100, send the payment
                if operations == 100:
                    operations = 0
                    built = self.build_and_sign(transaction)
                    payment_response = self.server.submit_transaction(built)
                    yield f"payment: {payment_response['hash']}"
                    print(f"[DEBUG] submitted hash = {payment_response['hash']}")
                    time.sleep(0.5)
                    # Reload account to get the updated sequence number
                    source_account = self.server.load_account(public_key)
                    print(
                        f"[DEBUG] new sequence after batch = {source_account.sequence}"
                    )
                    transaction = (
                        TransactionBuilder(
                            source_account=source_account,
                            network_passphrase=network_passphrase,
                            base_fee=self.base_fee,
                        )
                        .set_timeout(300)
                        .add_text_memo(self.memo)
                    )

            # If there are any operations left over, send the payment
            if operations > 0:
                operations = 0
                built = self.build_and_sign(transaction)
                payment_response = self.server.submit_transaction(built)
                yield f"payment: {payment_response['hash']}"
                print(f"[DEBUG] submitted hash = {payment_response['hash']}")

        else:
            pass
