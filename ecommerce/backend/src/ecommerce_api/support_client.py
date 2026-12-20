"""HTTP boundary to the independent support project; no support table access."""

from typing import Any

import httpx2

from ecommerce_api.logging_config import request_id


class SupportError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)


class SupportClient:
    def __init__(self, base_url: str, timeout: float = 10):
        self.http = httpx2.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def close(self) -> None:
        self.http.close()

    def request(self, method: str, path: str, payload: dict | None = None) -> Any:
        try:
            response = self.http.request(
                method, path, json=payload, headers={"X-Request-ID": request_id.get()}
            )
        except httpx2.HTTPError as exc:
            raise SupportError(
                503, "support_unavailable", "Support is temporarily unavailable. Please try again."
            ) from exc
        if response.is_error:
            try:
                detail = response.json().get("detail", {})
            except (ValueError, AttributeError):
                detail = {}
            if not isinstance(detail, dict):
                detail = {}
            raise SupportError(
                response.status_code,
                str(detail.get("code", "support_request_failed")),
                str(detail.get("message", "The support request could not be completed.")),
            )
        return response.json()

    def conversation(self, customer_id: str, conversation_id: str) -> dict:
        return self.request(
            "GET", f"/api/v1/customers/{customer_id}/conversations/{conversation_id}"
        )

    def context(self, conversation_id: str, payload: dict) -> dict:
        return self.request(
            "POST", f"/api/v1/internal/conversations/{conversation_id}/context", payload
        )

    def assistant(self, conversation_id: str, payload: dict) -> dict:
        return self.request(
            "POST", f"/api/v1/internal/conversations/{conversation_id}/assistant", payload
        )

    def ticket(self, payload: dict) -> dict:
        return self.request("POST", "/api/v1/internal/tickets", payload)

    def handoff(self, payload: dict) -> dict:
        return self.request("POST", "/api/v1/internal/handoffs", payload)
