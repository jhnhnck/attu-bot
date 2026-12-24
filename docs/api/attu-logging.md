# attu-logging

structured logging configuration and discord webhook integration.

## attu_logging.config

`packages/attu-logging/attu_logging/config.py`

attu_logging.config | one-shot stdlib + structlog configuration.

#### `set_webhook_url`

```python
set_webhook_url(url: str) -> None
```

set the discord error webhook url independently of the idempotent configure guard.

call this from on_load() after config.error_hook is available. configure() runs at
startup before the url is known, so this function bridges the timing gap.

#### `set_bot_name`

```python
set_bot_name(name: str) -> None
```

set the bot name used as the discord webhook username.

call this from on_load() after config.bot.name is available, alongside set_webhook_url().

#### `configure`

```python
configure(*, json: bool | None=None, level: str | None=None, webhook_url: str | None=None) -> None
```

one-shot stdlib + structlog config; idempotent across re-imports and re-calls.

args:
    json: force json renderer (true) or console renderer (false). defaults to the
          LOG_FORMAT env var (`json` enables; anything else is console).
    level: root logger level override. defaults to the LOG_LEVEL env var, then INFO.
    webhook_url: optional discord error webhook url. if provided, stored for later use by
                 attu_logging.webhook. prefer set_webhook_url() when the url is not
                 available at startup time.

## attu_logging.webhook

`packages/attu-logging/attu_logging/webhook.py`

attu_logging.webhook | error webhook reporter.

#### `send_to_webhook`

```python
async send_to_webhook(error: Exception, location: str='', logger_name: str='?') -> None
```

post a traceback for `error` to the configured discord error webhook.

the webhook url is read at call time from attu_logging.config._webhook_url so that
startup-vs-on_load timing is handled without re-calling configure().

args:
    error: the exception instance to report
    location: human-readable origin string ("triggered by `user` at <link>", "job: name", etc.)
    logger_name: name of the calling logger; used in the fallback location line
