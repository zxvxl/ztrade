import json
import logging
from ztrade.infra.log_config import JsonFormatter, setup_logging


def test_json_formatter_outputs_valid_json():
    formatter = JsonFormatter()
    record = logging.LogRecord("test", logging.INFO, "", 0, "hello world", (), None)
    result = formatter.format(record)
    data = json.loads(result)
    assert data["msg"] == "hello world"
    assert data["level"] == "INFO"
    assert "ts" in data


def test_json_formatter_includes_extra_fields():
    formatter = JsonFormatter()
    record = logging.LogRecord("test", logging.INFO, "", 0, "test", (), None)
    record.instrument_id = "BTC-USDT"
    record.client_order_id = "ORD-123"
    result = formatter.format(record)
    data = json.loads(result)
    assert data.get("instrument_id") == "BTC-USDT"
    assert data.get("client_order_id") == "ORD-123"


def test_setup_logging_json_mode(caplog):
    setup_logging(level="DEBUG", json_format=True)
    import logging
    logger = logging.getLogger("ztrade.test")
    # Should not raise
    logger.info("test message", extra={"key": "value"})


def test_setup_logging_text_mode():
    setup_logging(level="INFO", json_format=False)
    import logging
    root = logging.getLogger()
    assert len(root.handlers) == 1
    assert not isinstance(root.handlers[0].formatter, JsonFormatter)
