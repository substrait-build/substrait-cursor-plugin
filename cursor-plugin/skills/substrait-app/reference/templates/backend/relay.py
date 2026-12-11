"""Send a message to people through Substrait Relay — the same code locally and deployed.

Declare each message type first; the manifest is the only trigger:

    # substrait.yaml
    relay:
      publishes:
        - type: shipment.delayed
          title: A shipment is running late
          description: >-
            For hub supervisors: a shipment at your hub is more than two hours late.
          kind: alert                      # alert | update
          who_can_follow: org              # app_people | org
          summary: "Shipment {shipment_id} is {minutes_late} min late"
          link: "/shipments/{shipment_id}"
          fields:
            shipment_id:  { type: string,  label: Shipment, example: SG-4412 }
            minutes_late: { type: integer, label: Late by,  unit: min, example: 135 }

Then publish one of them:

    import relay
    message_id = relay.publish("shipment.delayed",
                               {"shipment_id": "SG-4412", "minutes_late": 135},
                               dedupe_key="SG-4412:late")

Deployed: the platform injects SUBSTRAIT_RELAY_URL and SUBSTRAIT_RELAY_TOKEN (this
environment's own key) once a build that declares a type is deployed. People choose to
follow a type in the portal; the app never names who receives a message.
Locally:  neither variable is set, so `publish` writes one log line and returns None —
          the app carries on. Nothing is sent.

The two variables are read at each call, never at import. Never log the token.

`publish` is SYNCHRONOUS and blocking — it makes an HTTP call, and after a network error or
a 5xx it waits a moment and tries again. Call it from a plain `def` handler (FastAPI already
runs those in a threadpool), or, from an `async def` one, hop out of the event loop:

    from starlette.concurrency import run_in_threadpool
    await run_in_threadpool(relay.publish, "shipment.delayed", data, dedupe_key=key)

A refusal raises `RelayError` with the platform's `code`, its `detail` (one sentence that
says what to correct) and the code's extra keys in `extra`. Catch it where a message that
was not sent must not fail the request. The codes are in the skill's `reference/relay.md`.

Standard library only: nothing to add to requirements.txt.
"""
import http.client
import json
import logging
import os
import time
import urllib.error
import urllib.request
import uuid

log = logging.getLogger("relay")

# A try, and the wait before each try that follows. Every try sends the SAME dedupe_key,
# so a message the platform accepted before the connection dropped is not made twice.
WAITS_S = (0.5, 1.5)
TIMEOUT_S = 10

# The helper's own code, for a call that never got an answer from the platform.
UNREACHABLE = "unreachable"
# The helper's own code, for an answer that is not the platform's (a proxy's page, a redirect).
UNEXPECTED_ANSWER = "unexpected_answer"


class RelayError(Exception):
    """A publish the platform refused, or one that could not reach it.

    `code` is the platform's (`paused`, `invalid_fields`, …) or one of the helper's own
    (`unreachable`, `unexpected_answer`); `status` is the HTTP status (None when there was no
    answer); `extra` holds the code's extra keys (`reason`, `field`, `retry_at`, …).
    """

    def __init__(self, code: str, detail: str, status: int | None = None,
                 extra: dict | None = None):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.status = status
        self.extra = extra or {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is never followed: it would send the key to another address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def publish(type: str, data: dict, *, dedupe_key: str | None = None) -> str | None:
    """Publish one message of a declared `type` with its field values in `data`.

    Returns the message's id (the same id again for a repeat of the same `type` and
    `dedupe_key`). Returns None, after one log line, when this environment has no key
    (local development). Raises `RelayError` for a refusal, or when the platform could not be
    reached after the tries.

    `dedupe_key` (optional, at most 191 characters): give one that names the event — two
    calls with the same type and key make one message. When you give none, one is made for
    this call so that its own tries cannot make two messages.
    """
    url = os.getenv("SUBSTRAIT_RELAY_URL", "")
    token = os.getenv("SUBSTRAIT_RELAY_TOKEN", "")
    if not url or not token:
        log.warning("relay: not sent (%s): SUBSTRAIT_RELAY_URL / SUBSTRAIT_RELAY_TOKEN are "
                    "not set. That is expected locally; deployed, declare the type in the "
                    "relay block of substrait.yaml and deploy.", type)
        return None

    body = json.dumps({"type": type, "data": data,
                       "dedupe_key": dedupe_key or uuid.uuid4().hex}).encode()
    request = urllib.request.Request(
        url.rstrip("/") + "/messages", data=body, method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})

    last = "no answer"
    for attempt in range(len(WAITS_S) + 1):
        if attempt:
            time.sleep(WAITS_S[attempt - 1])
        try:
            with _opener.open(request, timeout=TIMEOUT_S) as response:
                return str(json.loads(response.read())["id"])
        except urllib.error.HTTPError as answer:
            if answer.code >= 500:
                last = f"HTTP {answer.code}"
                continue
            raise _refusal(answer) from None
        except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
            last = str(getattr(error, "reason", None) or error)
            continue
        except (ValueError, KeyError, TypeError):
            raise RelayError(UNEXPECTED_ANSWER,
                             "The platform accepted the call but its answer had no message id.",
                             202) from None
    raise RelayError(UNREACHABLE,
                     f"Relay could not be reached after {len(WAITS_S) + 1} tries ({last}). "
                     "Publish again later with the same dedupe_key.")


def _refusal(answer: urllib.error.HTTPError) -> RelayError:
    """The platform's refusal, `{"code", "detail", ...}`, as a RelayError."""
    try:
        payload = json.loads(answer.read())
    except (ValueError, OSError):
        payload = None
    if not isinstance(payload, dict) or not isinstance(payload.get("code"), str):
        return RelayError(UNEXPECTED_ANSWER,
                          f"HTTP {answer.code} with no Relay code. Check SUBSTRAIT_RELAY_URL.",
                          answer.code)
    extra = {k: v for k, v in payload.items() if k not in ("code", "detail")}
    return RelayError(payload["code"], str(payload.get("detail") or ""), answer.code, extra)
