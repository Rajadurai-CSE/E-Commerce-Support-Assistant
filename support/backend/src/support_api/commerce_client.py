"""Read validated customer/order context from the commerce HTTP API."""

from typing import Annotated
from uuid import UUID

import httpx2
from fastapi import Depends, HTTPException, Request

from support_api.logging_config import request_id


class CommerceClient:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def _get(self, path: str) -> dict:
        try:
            with httpx2.Client(timeout=5) as client:
                response = client.get(
                    self.base_url + path, headers={"X-Request-ID": request_id.get()}
                )
            if response.status_code == 404:
                raise HTTPException(
                    404,
                    detail={
                        "code": "not_found",
                        "message": "Commerce record was not found for this customer.",
                    },
                )
            if response.status_code != 200:
                raise HTTPException(
                    503,
                    detail={
                        "code": "commerce_unavailable",
                        "message": "Commerce information is temporarily unavailable.",
                    },
                )
            return response.json()
        except httpx2.HTTPError:
            raise HTTPException(
                503,
                detail={
                    "code": "commerce_unavailable",
                    "message": "Commerce information is temporarily unavailable.",
                },
            ) from None

    def get_customer(self, customer_id: UUID) -> dict:
        return self._get(f"/api/v1/customers/{customer_id}")

    def get_order(self, customer_id: UUID, order_id: UUID) -> dict:
        return self._get(f"/api/v1/customers/{customer_id}/orders/{order_id}")


def get_commerce(request: Request) -> CommerceClient:
    return request.app.state.commerce_client


Commerce = Annotated[CommerceClient, Depends(get_commerce)]
