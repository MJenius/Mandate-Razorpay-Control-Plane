"""End-to-End Test Suite for Real Razorpay Test-Mode Gateway.

CONDITIONAL / OPTIONAL:
This suite only runs when real Razorpay test-mode credentials (RAZORPAY_KEY_ID starting with 'rzp_test_')
and RAZORPAY_KEY_SECRET are provided, with RUN_RAZORPAY_TESTMODE=1 explicitly set.
If credentials are absent or default dummy keys, this test is skipped cleanly without failing local test runs or CI.
"""

import os
import uuid
import pytest
from packages.razorpay.client import (
    RazorpayClient,
    RazorpayOrderRequest,
    RazorpayPaymentLinkRequest,
)
from packages.shared.config import get_settings

settings = get_settings()

has_live_credentials = bool(
    os.environ.get("RUN_RAZORPAY_TESTMODE") == "1"
    and settings.RAZORPAY_KEY_ID
    and settings.RAZORPAY_KEY_SECRET
    and settings.RAZORPAY_KEY_ID.startswith("rzp_test_")
    and "mock" not in settings.RAZORPAY_KEY_ID
    and "dummy" not in settings.RAZORPAY_KEY_ID
    and "placeholder" not in settings.RAZORPAY_KEY_ID
    and "sample" not in settings.RAZORPAY_KEY_SECRET
)

pytestmark = pytest.mark.skipif(
    not has_live_credentials,
    reason="Live sandbox is opt-in: set RUN_RAZORPAY_TESTMODE=1 and real test-mode credentials.",
)


@pytest.mark.asyncio
async def test_live_razorpay_order_lifecycle() -> None:
    """Verifies live test-mode order creation and retrieval against api.razorpay.com."""
    client = RazorpayClient(mock_mode=False)
    order_amount = 50000  # Rs 500.00
    receipt = f"rcpt_live_{uuid.uuid4().hex[:8]}"

    # 1. Create real order on Razorpay Sandbox
    order = await client.create_order(
        RazorpayOrderRequest(
            amount=order_amount,
            currency="INR",
            receipt=receipt,
            notes={"harness": "mandate_live_testmode_verification"},
        )
    )
    assert order.id.startswith("order_")
    assert order.amount == order_amount
    assert order.currency == "INR"
    assert order.status == "created"

    # 2. Fetch and verify order state
    fetched = await client.fetch_order(order.id)
    assert fetched.id == order.id
    assert fetched.amount == order_amount
    assert fetched.receipt == receipt


@pytest.mark.asyncio
async def test_live_razorpay_payment_link_lifecycle() -> None:
    """Verifies live test-mode payment link generation against api.razorpay.com."""
    client = RazorpayClient(mock_mode=False)
    link_amount = 25000  # Rs 250.00

    plink = await client.create_payment_link(
        RazorpayPaymentLinkRequest(
            amount=link_amount,
            currency="INR",
            description="Live Sandbox Mandate Verification",
            customer_name="Mandate Test Bot",
            customer_email="bot@mandate.internal",
        )
    )
    assert plink.id.startswith("plink_")
    assert plink.amount == link_amount
    assert plink.short_url.startswith("http")
