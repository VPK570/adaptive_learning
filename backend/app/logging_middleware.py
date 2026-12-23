import json
import logging
import re
import uuid
from contextvars import ContextVar

request_id_var: ContextVar[str] = ContextVar("request_id", default="")

_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
TEXT_FORMAT = "%(asctime)s | %(levelname)-8s | %(request_id)s | %(name)s | %(message)s"


def new_request_id(incoming: str | None = None) -> str:
    """Reuse a caller-supplied X-Request-ID if it is safe to log, else make one."""
    if incoming and _VALID_REQUEST_ID.match(incoming):
        return incoming
    return uuid.uuid4().hex[:12]


class RequestIDFilter(logging.Filter):
    def filter(self, record):
        record.request_id = request_id_var.get() or "-"
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line: easy to grep, ship, and join on request_id."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S") + f".{int(record.msecs):03d}",
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", None) or request_id_var.get() or None,
            "msg": record.getMessage(),
        }
        for key in ("method", "path", "status", "duration_ms", "task"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(fmt: str = "text", level: int = logging.INFO) -> None:
    """Root logging with the request ID on every record (API and Celery processes)."""
    old_factory = logging.getLogRecordFactory()
    if not getattr(old_factory, "_adds_request_id", False):
        def _make_record(*args, **kwargs):
            record = old_factory(*args, **kwargs)
            record.request_id = request_id_var.get() or "-"
            return record
        _make_record._adds_request_id = True
        logging.setLogRecordFactory(_make_record)

    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if fmt == "json" else logging.Formatter(TEXT_FORMAT))
    logging.basicConfig(level=level, handlers=[handler], force=True)

    # uvicorn installs its own handlers before it imports the app. Send its messages through ours,
    # and drop its access lines: the API logs every request itself, and uvicorn's include the query
    # string, which for chat images holds the signature that grants access.
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
