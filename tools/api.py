from __future__ import annotations

from typing import Optional

import httpx


def call(
    method: str,
    url: str,
    params: Optional[dict] = None,
    json_body: Optional[dict] = None,
    headers: Optional[dict] = None,
    timeout: float = 15.0,
) -> dict:
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        r = client.request(
            method.upper(),
            url,
            params=params,
            json=json_body,
            headers=headers or {},
        )
    return {
        "status": r.status_code,
        "headers": dict(r.headers),
        "text": r.text[:200_000],
    }
