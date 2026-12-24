# Telnyx SMS — Hermes Agent Contribution

This repository contains the Telnyx SMS/MMS platform adapter for
[Hermes Agent](https://github.com/NousResearch/hermes-agent).

It is a **plugin-first platform adapter**. Hermes already has a built-in
`gateway/platforms/sms.py`, but that adapter is Twilio-based. This contribution
keeps Twilio untouched and adds Telnyx as `telnyx_sms` so the integration is
safe, reversible, and consistent with Hermes' platform-plugin architecture.

## What's inside

| File | Purpose |
|------|---------|
| `__init__.py` | Hermes directory-plugin entry point that exposes `register(ctx)` |
| `adapter.py` | Hermes platform adapter implementation |
| `plugin.yaml` | Platform plugin metadata and config UI env var definitions |
| `.env.example` | Copyable environment variable template |
| `tests/test_telnyx_sms_static.py` | Manifest/static/API shape checks |
| `tests/test_telnyx_sms_runtime.py` | Mocked outbound send and inbound webhook runtime tests |
| `tests/test_telnyx_sms_live.py` | Optional live SMS send test, gated by `TELNYX_SMS_LIVE_TEST=1` |

## Fresh clone setup

Requirements:

- Python 3.10+; Python 3.12 is recommended because local Hermes checkouts may
  use modern typing syntax.
- A local Hermes Agent checkout for tests that import `gateway.*` modules.
  Set `HERMES_AGENT_ROOT` if it is not at `~/.hermes/hermes-agent`.
- `uv` is recommended for reproducible local test dependencies.

```bash
git clone https://github.com/team-telnyx/telnyx-hermes-sms.git
cd telnyx-hermes-sms
export HERMES_AGENT_ROOT="$HOME/.hermes/hermes-agent"  # adjust if needed
uv run --extra test python -m pytest tests/test_telnyx_sms_static.py tests/test_telnyx_sms_runtime.py tests/test_telnyx_sms_plugin_loading.py -q
```

Without `uv`, use any Python 3.10+ virtualenv:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[test]"
export HERMES_AGENT_ROOT="$HOME/.hermes/hermes-agent"
python -m pytest tests/test_telnyx_sms_static.py tests/test_telnyx_sms_runtime.py tests/test_telnyx_sms_plugin_loading.py -q
```

## Integration into hermes-agent

### User plugin install

Copy this repository's plugin files into the plugin directory of your Hermes home:

```bash
mkdir -p "${HERMES_HOME:-$HOME/.hermes}/plugins/telnyx_sms"
cp __init__.py adapter.py plugin.yaml "${HERMES_HOME:-$HOME/.hermes}/plugins/telnyx_sms/"
```

Enable the plugin in Hermes. Depending on the Hermes CLI version, use the
plugin manifest name/key shown by `hermes plugins list`; for this plugin that is
usually `telnyx-sms-platform` or the directory key `telnyx_sms`:

```bash
hermes plugins list
hermes plugins enable telnyx-sms-platform  # or: hermes plugins enable telnyx_sms
```

Then set the credentials and enable the platform. `hermes setup` also works.

```bash
hermes config set TELNYX_API_KEY "KEY..."
hermes config set TELNYX_SMS_FROM_NUMBER "+15551234567"
hermes config set TELNYX_PUBLIC_KEY "<base64 public key from GET /v2/public_key>"
hermes config set TELNYX_SMS_ALLOWED_USERS "+15551230001,+15551230002"
hermes config set gateway.platforms.telnyx_sms.enabled true
```

Restart the Hermes gateway after installing/enabling the plugin so the platform
registry can discover `telnyx_sms`.

### Bundled upstream plugin path

For an upstream Hermes contribution, copy the plugin under:

```text
plugins/platforms/telnyx_sms/
  plugin.yaml
  __init__.py
  adapter.py
```

No core Hermes code changes are required. Hermes' platform registry handles:

- adapter creation via `ctx.register_platform(...)`
- dynamic `Platform("telnyx_sms")` enum support
- env-driven enablement
- allowed-user / allow-all auth checks
- cron/home-channel delivery
- standalone out-of-process sends
- `hermes status` / setup UI display
- platform prompt hints
- SMS message chunking

## Provider details

| Field | Value |
|-------|-------|
| Platform ID | `telnyx_sms` |
| Plugin manifest name | `telnyx-sms-platform` |
| Outbound API | `POST https://api.telnyx.com/v2/messages` |
| Inbound webhook | `/webhooks/telnyx/sms` |
| Auth | `TELNYX_API_KEY` Bearer token |
| Sender | `TELNYX_SMS_FROM_NUMBER` |
| Optional profile | `TELNYX_MESSAGING_PROFILE_ID` |
| Message limit | 1600 chars per chunk |
| MMS outbound | Public `media_urls` only (no local file upload) |
| MMS inbound | Downloaded from Telnyx media hosts over https (5 MB / file limit). The plugin deletes its downloads after the turn; Hermes may keep its own copy |

## Environment variables

Required:

```bash
export TELNYX_API_KEY="KEY..."
export TELNYX_SMS_FROM_NUMBER="+15551234567"
```

Required for inbound SMS — set **at least one** so Hermes knows who can talk to
your bot:

```bash
# Allowlist specific numbers (recommended):
export TELNYX_SMS_ALLOWED_USERS="+15551230001,+15551230002"
# OR allow any sender (dev/testing only):
export TELNYX_SMS_ALLOW_ALL_USERS=true
```

Required to start: the webhook public key.

```bash
# https://portal.telnyx.com → Account Settings → Public Key, or GET /v2/public_key
export TELNYX_PUBLIC_KEY="<base64 Ed25519 public key>"
```

Optional:

```bash
export TELNYX_MESSAGING_PROFILE_ID="400..."
export TELNYX_SMS_API_BASE="https://api.telnyx.com/v2"
export TELNYX_SMS_WEBHOOK_HOST="0.0.0.0"      # default: 127.0.0.1
export TELNYX_SMS_WEBHOOK_PORT=8087           # default: 8087
export TELNYX_SMS_WEBHOOK_PATH="/webhooks/telnyx/sms"
export TELNYX_SMS_HOME_CHANNEL="+15551230001" # cron/default delivery
export TELNYX_SMS_SIGNATURE_TOLERANCE=300      # seconds; 0 disables freshness check
export TELNYX_SMS_MEDIA_HOSTS=""              # extra inbound media hostnames
export TELNYX_SMS_INSECURE_NO_SIGNATURE=false  # true: local development only
```

## Hermes configuration

```yaml
gateway:
  platforms:
    telnyx_sms:
      enabled: true
      extra:
        from_number: "+15551234567"
        webhook_host: "0.0.0.0"
        webhook_port: 8087
        webhook_path: "/webhooks/telnyx/sms"
```

The plugin also supports env-driven auto-enablement when
`TELNYX_API_KEY` and `TELNYX_SMS_FROM_NUMBER` are present.

## Webhook setup

Configure the Telnyx Messaging Profile inbound webhook URL to:

```text
https://your-public-host.example/webhooks/telnyx/sms
```

For local development, expose the webhook listener with a tunnel such as
Cloudflare Tunnel or ngrok and set `TELNYX_SMS_WEBHOOK_HOST=0.0.0.0` if the
listener must bind beyond localhost.

The adapter processes inbound `message.received` events and ignores other
message lifecycle webhooks so delivery receipts do not trigger agent replies.

## Security notes

- Use `TELNYX_SMS_ALLOWED_USERS` in production unless every sender should be
  allowed.
- The adapter refuses to start without `TELNYX_PUBLIC_KEY`, and rejects webhooks
  with a missing, stale or invalid signature. PyNaCl is a required dependency.
- `TELNYX_SMS_INSECURE_NO_SIGNATURE=true` accepts unsigned webhooks when no key
  is set. Anyone who can reach the listener can then drive the agent, so use it
  for local development only.
- Inbound media is fetched only over https from `media.telnyx.com`,
  `tlnx-mms-media.s3.us-east-1.amazonaws.com` and any host listed in
  `TELNYX_SMS_MEDIA_HOSTS`, without redirects, and never from a private,
  loopback or link-local address.
- Phone numbers are redacted in logs where Hermes' helpers support it.

## Running tests

```bash
# No credentials needed; does not send SMS
uv run --extra test python -m pytest tests/test_telnyx_sms_static.py tests/test_telnyx_sms_runtime.py tests/test_telnyx_sms_plugin_loading.py -q

# Full suite; live test skips unless explicitly enabled
uv run --extra test python -m pytest -q
```

Live SMS send test requires an explicit safety flag and sends a real SMS:

```bash
export TELNYX_API_KEY="KEY..."
export TELNYX_SMS_FROM_NUMBER="+15551234567"
export TELNYX_SMS_TEST_TO="+15557654321"
export TELNYX_SMS_LIVE_TEST=1
uv run --extra test python -m pytest tests/test_telnyx_sms_live.py -q -m live
```

## Linear

AIF-206

OpenClaw equivalent: AIF-125 — Telnyx SMS Channel.

## References

- [Telnyx Messaging API](https://developers.telnyx.com/docs/api/v2/messaging)
- [Telnyx Messaging webhooks](https://developers.telnyx.com/docs/messaging/messages/webhooks)
- [Hermes platform adapter guide](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/developer-guide/adding-platform-adapters.md)
