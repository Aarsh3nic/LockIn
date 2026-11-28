"""HTTP adapter for the foreign notification service (implements domain.ports.Notifier).

Translates transport-level outcomes into the domain's NotificationError:
  2xx                          -> success
  timeout / connection error   -> transient (retry)
  5xx, 408, 429                -> transient (retry)
  other 4xx                    -> permanent (dead-letter: retrying the same request can't help)
"""
import requests

from app.domain.exceptions import NotificationError

TRANSIENT_4XX = {408, 429}


class HttpNotifier:
    def __init__(self, base_url: str, timeout_seconds: float = 2.0,
                 session: requests.Session | None = None):
        self.url = base_url.rstrip("/") + "/notify"
        self.timeout = timeout_seconds
        self.http = session or requests.Session()

    def send(self, event_type, payload, idempotency_key, correlation_id):
        headers = {"Idempotency-Key": idempotency_key}
        if correlation_id:
            headers["X-Correlation-ID"] = correlation_id
        try:
            resp = self.http.post(self.url, json={"type": event_type, "data": payload},
                                  headers=headers, timeout=self.timeout)
        except requests.Timeout as exc:
            raise NotificationError(f"timeout after {self.timeout}s") from exc
        except requests.RequestException as exc:
            raise NotificationError(f"connection error: {exc.__class__.__name__}") from exc
        if 200 <= resp.status_code < 300:
            return
        permanent = 400 <= resp.status_code < 500 and resp.status_code not in TRANSIENT_4XX
        raise NotificationError(f"HTTP {resp.status_code}: {resp.text[:200]}", permanent=permanent)
