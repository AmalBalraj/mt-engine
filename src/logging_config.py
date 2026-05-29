import json
import logging

# Attributes present on a vanilla LogRecord. Anything outside this set was
# passed via `extra=` and is part of the structured event we want to emit.
_RESERVED = set(
    vars(logging.makeLogRecord({})).keys()
) | {"message", "asctime", "taskName"}


class JsonFormatter(logging.Formatter):
    """Single-line JSON log records.

    Always emits time / level / logger / msg, then merges any `extra=`
    fields the caller attached (e.g. the risk gate's `ticker`,
    `original_action`, `final_action`, `reasons_blocked`) so structured
    events are actually visible — not silently dropped by the format string.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
