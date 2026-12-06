"""A durable inbox must serialize concurrent and failed deliveries."""

import asyncio
import uuid

import pytest

from expense_agent.database import DeliveryUnfinished, get_store


@pytest.mark.asyncio
async def test_only_one_concurrent_delivery_claim_wins():
    store = get_store()
    key = uuid.uuid4().hex
    results = await asyncio.gather(
        *(store.claim_delivery(key, "fingerprint") for _ in range(4)),
        return_exceptions=True,
    )
    assert sum(result is None for result in results) == 1
    assert sum(isinstance(result, DeliveryUnfinished) for result in results) == 3
    response = {"expense_id": "canonical-expense", "hitl_paused": True}
    await store.finish_delivery(key, response)
    assert await store.claim_delivery(key, "fingerprint") == response


@pytest.mark.asyncio
async def test_failed_delivery_cannot_create_another_expense():
    store = get_store()
    key = uuid.uuid4().hex
    assert await store.claim_delivery(key, "fingerprint") is None
    await store.finish_delivery(key)
    with pytest.raises(DeliveryUnfinished):
        await store.claim_delivery(key, "fingerprint")
