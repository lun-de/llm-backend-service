"""通过 Gmail API 发送纯文本/Markdown 日报。"""

from __future__ import annotations

import asyncio
import base64
from email.message import EmailMessage
from typing import Any

import httpx


class GmailClientError(RuntimeError):
    """Gmail API 调用失败。"""


class GmailApiClient:
    def __init__(
        self,
        *,
        base_url: str,
        access_token: str,
        user_id: str = "me",
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
    ) -> None:
        if not access_token.strip():
            raise ValueError("Gmail access token is required")
        self.base_url = base_url.rstrip("/")
        self._access_token = access_token
        self.user_id = user_id
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

    async def send_markdown(
        self,
        *,
        to: str,
        subject: str,
        markdown: str,
        sender: str | None = None,
    ) -> str:
        message = EmailMessage()
        message["To"] = to
        message["Subject"] = subject
        if sender:
            message["From"] = sender
        message.set_content(markdown, subtype="plain", charset="utf-8")
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii").rstrip("=")
        payload = {"raw": raw}
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.post(
                        f"{self.base_url}/users/{self.user_id}/messages/send",
                        json=payload,
                        headers={"Authorization": f"Bearer {self._access_token}"},
                    )
                if response.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                    await asyncio.sleep(0.25 * (2**attempt))
                    continue
                response.raise_for_status()
                value: Any = response.json()
                return str(value.get("id", "")) if isinstance(value, dict) else ""
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    break
                await asyncio.sleep(0.25 * (2**attempt))
        raise GmailClientError("Gmail API request failed") from last_error

