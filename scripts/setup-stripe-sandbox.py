"""Create the idempotent Stripe test catalog used by Kusama."""

from __future__ import annotations

import json
import os

import stripe

EVENT_NAME = "kusama_compute_microusd"
PRODUCT_MARKER = {"application": "kusama", "environment": "sandbox"}


def _product() -> stripe.Product:
    for product in stripe.Product.list(active=True, limit=100).auto_paging_iter():
        if all(
            product.metadata.get(key) == value for key, value in PRODUCT_MARKER.items()
        ):
            return product
    return stripe.Product.create(
        name="Kusama Pro",
        description="Kusama Pro subscription and metered compute",
        metadata=PRODUCT_MARKER,
    )


def _meter() -> stripe.billing.Meter:
    for meter in stripe.billing.Meter.list(
        status="active", limit=100
    ).auto_paging_iter():
        if meter.event_name == EVENT_NAME:
            return meter
    return stripe.billing.Meter.create(
        display_name="Kusama compute micro-USD",
        event_name=EVENT_NAME,
        default_aggregation={"formula": "sum"},
        customer_mapping={
            "type": "by_id",
            "event_payload_key": "stripe_customer_id",
        },
        value_settings={"event_payload_key": "value"},
    )


def _price(lookup_key: str, **values: object) -> stripe.Price:
    existing = stripe.Price.list(active=True, lookup_keys=[lookup_key], limit=1)
    if existing.data:
        return existing.data[0]
    return stripe.Price.create(lookup_key=lookup_key, **values)


def main() -> None:
    secret = os.environ.get("STRIPE_SECRET_KEY", "")
    if not secret.startswith("sk_test_"):
        raise SystemExit("STRIPE_SECRET_KEY must be a Stripe sandbox key")
    stripe.api_key = secret
    stripe.api_version = "2026-06-24.dahlia"
    stripe.max_network_retries = 2

    product = _product()
    meter = _meter()
    base_price = _price(
        "kusama_pro_monthly",
        product=product.id,
        currency="usd",
        unit_amount=2000,
        recurring={"interval": "month"},
    )
    compute_price = _price(
        "kusama_compute_microusd",
        product=product.id,
        currency="usd",
        unit_amount_decimal="0.0001",
        recurring={
            "interval": "month",
            "usage_type": "metered",
            "meter": meter.id,
        },
    )
    print(
        json.dumps(
            {
                "product_id": product.id,
                "meter_id": meter.id,
                "base_price_id": base_price.id,
                "compute_price_id": compute_price.id,
                "event_name": EVENT_NAME,
            }
        )
    )


if __name__ == "__main__":
    main()
