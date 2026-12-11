# Messages to people (Substrait Relay) — full reference

An app can tell people when something happens — "a shipment is more than two hours late",
"the nightly import finished". The app **declares** each kind of message in `substrait.yaml`
and **publishes** one with a single HTTP call. **People choose for themselves** to follow a
message type in the portal (Relay › Following › Browse), optionally with a condition
("Hub is Tuas"); the app never names who receives a message. Relay delivers each message to
the follower's Substrait Mailbox and by email, as each person's own settings say.

The platform builds every message from the declaration: the app's name, the type's title,
the summary, the fields with their labels and units, and an "Open in ‹app›" link. The app
sends values, never HTML or a layout.

## Before the installation turns app messages on

App messages are switched on per installation by a platform operator. While they are off:

- the `relay:` block is still **checked** at every deploy (a mistake still fails the run),
  and the run's events say "Relay: app messages are not turned on for this installation.
  N message types were checked and not registered.";
- no type is registered, no key is made and no variable is injected;
- `relay.publish` therefore writes one log line and returns `None`, like locally;
- a call that does reach the platform is refused with `not_turned_on`.

The app needs **no change** when the installation turns them on: its next deploy, promotion
or rollback registers the types and injects the key.

## 1. Declare the message types

A top-level `relay:` block in `substrait.yaml`. An app with no block deploys exactly as
before, and nothing on this page applies to it.

```yaml
relay:
  publishes:
    - type: shipment.delayed
      version: 1                         # optional; 1 is the only value
      title: A shipment is running late
      description: >-                    # optional; what it is for, who should follow it
        For hub supervisors: a shipment at your hub is more than two hours late.
      kind: alert                        # alert | update
      who_can_follow: org                # app_people | org
      summary: "Shipment {shipment_id} is {minutes_late} min late"
      link: "/shipments/{shipment_id}"   # optional; a path inside the app
      fields:                            # sensitivity defaults to internal
        shipment_id:   { type: string,  label: Shipment, example: SG-4412 }
        hub:           { type: string,  label: Hub,      example: Tuas }
        route:         { type: string,  label: Route,    example: Route 18, optional: true }
        minutes_late:  { type: integer, label: Late by,  unit: min, example: 135 }
        customer_name: { type: string,  label: Customer, example: Acme Pte Ltd,
                         sensitivity: restricted }
```

| Key | Required | What it is |
|---|---|---|
| `type` | yes | The name: two or more parts joined by dots, each starting with a lower-case letter, then lower-case letters, digits and `_` (`shipment.delayed`). At most 64 characters, unique in the app. |
| `version` | no | `1`, the only value. |
| `title` | yes | What people see when they choose what to follow. One line, at most 80 characters. |
| `description` | no | What the type is for and who should follow it. At most 200 characters after line breaks become spaces. Shown as written; no field value goes into it. |
| `kind` | yes | `alert` (something needs attention) or `update` (something happened). It decides the Mailbox folder. |
| `who_can_follow` | yes | `org` — anyone in the organisation can find and follow it in Browse; `app_people` — only the app's owner and the people with an active role on the app. |
| `summary` | yes | One line with field names in braces. At most 200 characters as written. It is the email subject and the Mailbox line. |
| `link` | no | A path inside the app with field names in braces. At most 300 characters. Each value is URL-encoded into it, so the link always opens on the app's own address. |
| `fields` | no | A map of field name → `{type, label, example}` plus optional `unit`, `optional: true`, `sensitivity`. |

Each field:

| Key | Required | What it is |
|---|---|---|
| `type` | yes | `string`, `integer`, `number` or `boolean`. |
| `label` | yes | One line, at most 40 characters. |
| `example` | yes | A value of the field's type. The previews and the test message use it. |
| `unit` | no | Shown after the value (`min`). At most 16 characters. |
| `optional` | no | `true` when the app may leave the field out. Default `false`. |
| `sensitivity` | no | `internal` (default) or `restricted` — see *Restricted fields* below. |

A field name starts with a lower-case letter, then lower-case letters, digits and `_`; at most
40 characters.

### The rules the deploy checks

The block is checked before the build (upload and GitHub-connected apps) or where the
agent's output is checked (apps generated on the platform). Each problem is one line that
names the place, the reason and the correction, and the run fails until all are fixed:

- every key and value above, with its limit; **a key the block does not know is refused**
  (it is never accepted and then ignored);
- `summary` and `link` use only declared fields, and only **`internal`** ones — a summary
  goes into an email and onto a lock screen;
- a brace in a summary or link must close a field name (`{name}`);
- `link` starts with one `/`, names no host, and has no `//`, backslash or space;
- type names are unique in the app;
- every field has an example of its own type;
- at most **25 types** in an app and **30 fields** in a type.

### Writing `description` and choosing `who_can_follow`

People pick what to follow from a list of titles and descriptions, so write each description
for them: what the message is about and who should follow it ("For hub supervisors: …").

Choose `app_people` only for a type that is for the app's own team (a failed job, a data
problem): nobody else sees it in Browse. Choose `org` for anything other people in the
organisation would want. You can change it later in `substrait.yaml` — the portal has no
control for it — and the next deploy applies it.

## 2. Publish a message

### Python (the scaffold's helper)

`backend/relay.py` ships in the scaffold (standard library only; it is inert until imported):

```python
import relay

message_id = relay.publish(
    "shipment.delayed",
    {"shipment_id": "SG-4412", "hub": "Tuas", "minutes_late": 135,
     "customer_name": "Acme Pte Ltd"},
    dedupe_key="SG-4412:late",
)
```

- It returns the message's id. The answer comes at once; delivery happens afterwards.
- **`dedupe_key`** (optional, 1–191 characters): name the *event*, so that a repeat — a
  retried job, a second worker — makes no second message. The same type and key from the same
  environment answer with the first message's id (`"duplicate": true`) for at least 30 days.
  With none, the helper makes one per call so its own tries cannot send twice.
- After a network error or a 5xx it waits a moment and tries again with the **same**
  `dedupe_key`; after three tries it raises `RelayError` with code `unreachable`.
- A refusal raises `RelayError` (`code`, `detail`, `status`, and `extra` with the code's
  extra keys). Catch it where a message that was not sent must not fail the request:

  ```python
  try:
      relay.publish("shipment.delayed", values, dedupe_key=f"{shipment_id}:late")
  except relay.RelayError as e:
      log.warning("not sent: %s %s", e.code, e.detail)
  ```

- It is **synchronous**. From an `async def` handler call it through
  `await run_in_threadpool(relay.publish, …)` (`from starlette.concurrency import
  run_in_threadpool`), or the event loop stalls while it waits.
- With no key (locally, or before the installation turns app messages on) it writes one log
  line and returns `None`; the app carries on.

### Any other language

The platform injects two variables into the app's pods once a build that declares a type has
been deployed to the environment:

- `SUBSTRAIT_RELAY_URL` — the address of the publish API (an in-cluster address);
- `SUBSTRAIT_RELAY_TOKEN` — this environment's own key (`sbr_…`). **Never log it.**

Read both at each call. The call:

```
POST $SUBSTRAIT_RELAY_URL/messages
Authorization: Bearer $SUBSTRAIT_RELAY_TOKEN
Content-Type: application/json

{"type": "shipment.delayed",
 "data": {"shipment_id": "SG-4412", "hub": "Tuas", "minutes_late": 135,
          "customer_name": "Acme Pte Ltd"},
 "dedupe_key": "SG-4412:late"}

→ 202 {"id": "1000814", "duplicate": false}
```

`data` holds one value per field, by field name: every field that is not `optional`, each of
its declared type, and no field the type does not declare (a `null` on an optional field is
the same as leaving it out; a whole-number decimal such as `135.0` is read as an integer). The
body is at most 16 KB. Try again after a network error or a 5xx with the same `dedupe_key`;
never try again after a 4xx without correcting what it names. Do not follow a redirect.

The app, the environment and the organisation come from the key, never from the body: the
Dev key can only publish Dev's types.

## 3. The answers

A refused call answers JSON `{"code", "detail", …}`. `detail` is one sentence that says what
to correct. The checks run in this order:

| `code` | Status | Extra keys | What to correct |
|---|---|---|---|
| `not_authenticated` | 401 | — | The key is missing, unknown, rotated or removed. Read `SUBSTRAIT_RELAY_TOKEN` at each call (after a rotation the pods restart with the new key). |
| `not_turned_on` | 409 | — | App messages are off for the installation. Nothing to fix in the app; ask a platform operator. |
| `paused` | 409 | `reason` | A person paused this environment's messages, with `reason`. Nothing is kept for later. It is resumed on Relay › Publishing. |
| `invalid_request` | 400 | — | The body is not a JSON object with a `type` (text) and a `data` object, or `dedupe_key` is not text of 1–191 characters. |
| `too_large` | 413 | — | The message is over 16 KB. Send fewer or shorter values. |
| `too_many_messages` | 429 | `limit` (`minute`, `day` or `copies`), `retry_at` | Over a limit (below). Publish again at `retry_at` (UTC). |
| `type_not_registered` | 422 | `type`, `environment` | The type is not registered for this environment: declare it and deploy *this* environment (a type only in Dev cannot be published from Production until it goes live). Also the answer when the environment's last deploy could not register its types. |
| `invalid_fields` | 422 | `field`, `problem` (`missing`, `wrong_type` or `not_declared`) | Send `field` with a value of its declared type, or remove a field the type does not declare. |

A duplicate is found after `paused` and before the limits, so a retry is never refused for a
limit and counts in none. The helper adds two codes of its own, which no answer of the
platform carries: `unreachable` (no answer after its tries; `status` is `None`) and
`unexpected_answer` (an answer that is not Relay's — check `SUBSTRAIT_RELAY_URL`).

## 4. Limits

Each environment of an app is one **sender**. By default (an installation can change them):

| Limit | Production | Dev |
|---|---|---|
| Messages in the last 60 seconds | 60 | 60 |
| Messages in a UTC day | 1,000 | 200 |
| Copies in a UTC day (one message to one follower) | 10,000 | 1,000 |

A message counts when it is accepted; a refused call and a duplicate count in none. A message
to 500 followers is 500 copies. The first time in a day an environment reaches a daily limit,
the app's owner and its Deploy role holders get one Alert. An app in a loop is the usual cause:
publish on a change of state, not on every poll.

## 5. Dev and Production

- **Each environment has its own types and its own key.** A Dev deploy registers the block of
  that build for Dev; Go live registers it for Production from the promoted build. A rollback
  registers the block of the build it returns to. A run that fails changes nothing.
- The run's events say what happened: "Relay: 1 message type registered for dev",
  "Relay: 2 follows ended".
- **Dev messages reach only the app's people** who follow the type in Dev ("Include Dev" when
  they follow). Nobody else in the organisation sees Dev's types.
- **Relay › Publishing** shows each environment's types, followers, previews of the Mailbox
  item and the email, and **Send a test message** — it goes only to the person who pressed,
  labelled "Test", with the example values. A Deploy role holder can pause and resume the
  environment's messages there; a Secrets holder can rotate its key (the pods restart with the
  new one).
- Deleting an environment withdraws its types, revokes its key and ends its follows; the other
  environments are not changed. Tearing the app down does the same for all of them.

## 6. What a follower sees

- **Mailbox**: the app's name, the type's title, the summary, the fields with their labels and
  units, and "Open in ‹app›" to the `link` on the environment's own address. A Dev message
  carries "Dev".
- **Email** (now, or in the person's daily summary — their choice): the subject is
  "‹app›: ‹summary›" ("‹app› (Dev): …" for Dev), the first line says the app sent it through
  Substrait Relay, then the fields.
- Every value is shown as plain text everywhere: no value becomes HTML or a link. A summary
  longer than 300 characters with its values is cut at 300.
- A message shows as its type was declared when it was accepted; a later deploy changes no
  message people already have. The field values are kept for 30 days, then the message shows
  its summary only.

### Restricted fields

Mark a field `sensitivity: restricted` when its value should stay inside the portal (a
customer's name, an amount). Its value is shown only to the app's own people, in the portal;
every other follower sees "Open the app" in its place, and **every email shows "Open the
app"**. It can never be in the `summary` or the `link`, and a follow's condition cannot use
it. A value that must not leave the app at all is not put in a message: there is no level
above `restricted`.

## 7. Changing a type later

A later build may change a type in any way; no deploy is refused for it. When it goes live:

- a follow whose condition uses a field that is gone, changed type or became `restricted`
  ends;
- a type changed to `app_people` ends the follows of people who are not app people;
- a type removed from the block (or renamed: a new name is a new type) is withdrawn, and its
  follows end.

Each person whose follow ends gets one Update that says why; every other follow continues.
Changing only a title, description, label, unit or example ends nothing.

## 8. Locally

Nothing to run: with no `SUBSTRAIT_RELAY_URL` / `SUBSTRAIT_RELAY_TOKEN`, `relay.publish` logs
"relay: not sent (‹type›) …" and returns `None`. To see a real message, deploy to Dev and use
**Send a test message** on Relay › Publishing, or publish from the Dev app and follow the type
in Dev.
