"""Create the idempotent Stripe test catalog used by Kusama."""

from __future__ import annotations

import json
import os
from decimal import Decimal

import stripe

EVENT_NAME = "kusama_compute_microusd"
PRODUCT_MARKER = {"application": "kusama", "environment": "sandbox"}


def _stripe_dict(value: object) -> dict:
    if isinstance(value, dict):
        return value
    converter = getattr(value, "_to_dict_recursive", None)
    return converter() if callable(converter) else {}


def _find_product() -> stripe.Product | None:
    for product in stripe.Product.list(active=True, limit=100).auto_paging_iter():
        metadata = _stripe_dict(product.metadata)
        if all(
            metadata.get(key) == value for key, value in PRODUCT_MARKER.items()
        ):
            return product
    return None


def _product() -> stripe.Product:
    if product := _find_product():
        return product
    try:
        return stripe.Product.create(
            name="Kusama Pro",
            description="Kusama Pro subscription and metered compute",
            metadata=PRODUCT_MARKER,
            idempotency_key="kusama-sandbox-product-v1",
        )
    except stripe.IdempotencyError:
        if product := _find_product():
            return product
        raise


def _find_meter() -> stripe.billing.Meter | None:
    for meter in stripe.billing.Meter.list(
        status="active", limit=100
    ).auto_paging_iter():
        if meter.event_name == EVENT_NAME:
            return meter
    return None


def _meter() -> stripe.billing.Meter:
    if meter := _find_meter():
        return meter
    try:
        return stripe.billing.Meter.create(
            display_name="Kusama compute micro-USD",
            event_name=EVENT_NAME,
            default_aggregation={"formula": "sum"},
            customer_mapping={
                "type": "by_id",
                "event_payload_key": "stripe_customer_id",
            },
            value_settings={"event_payload_key": "value"},
            idempotency_key="kusama-sandbox-meter-v1",
        )
    except stripe.IdempotencyError:
        if meter := _find_meter():
            return meter
        raise


def _resource_id(value: object) -> object:
    return getattr(value, "id", value)


def _validate_price(
    price: stripe.Price, lookup_key: str, values: dict[str, object]
) -> None:
    recurring = values.get("recurring")
    expected_recurring = recurring if isinstance(recurring, dict) else {}
    actual_recurring = _stripe_dict(price.recurring)
    mismatches = []
    if _resource_id(price.product) != values.get("product"):
        mismatches.append("product")
    if price.currency != values.get("currency"):
        mismatches.append("currency")
    if "unit_amount" in values and price.unit_amount != values["unit_amount"]:
        mismatches.append("unit_amount")
    if "unit_amount_decimal" in values and Decimal(
        str(price.unit_amount_decimal)
    ) != Decimal(str(values["unit_amount_decimal"])):
        mismatches.append("unit_amount_decimal")
    for field, default in (
        ("interval", None),
        ("usage_type", "licensed"),
        ("meter", None),
    ):
        expected = expected_recurring.get(field, default)
        actual = _resource_id(actual_recurring.get(field))
        if actual != expected:
            mismatches.append(f"recurring.{field}")
    if mismatches:
        fields = ", ".join(mismatches)
        raise SystemExit(
            f"Stripe sandbox price {lookup_key!r} has incompatible {fields}; "
            "archive or migrate it before rerunning setup"
        )


def _price(lookup_key: str, **values: object) -> stripe.Price:
    existing = stripe.Price.list(active=True, lookup_keys=[lookup_key], limit=1)
    if existing.data:
        price = existing.data[0]
        _validate_price(price, lookup_key, values)
        return price
    try:
        return stripe.Price.create(
            lookup_key=lookup_key,
            idempotency_key=f"kusama-sandbox-price-{lookup_key}-v1",
            **values,
        )
    except stripe.IdempotencyError:
        existing = stripe.Price.list(active=True, lookup_keys=[lookup_key], limit=1)
        if not existing.data:
            raise
        price = existing.data[0]
        _validate_price(price, lookup_key, values)
        return price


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
