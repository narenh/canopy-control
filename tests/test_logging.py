"""Log lines carry UTC timestamps, ours and uvicorn's alike.

    python -I tests/test_logging.py [repo]
"""
import logging, os, re, sys, tempfile
from pathlib import Path

REPO = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)
sys.path.insert(0, str(REPO))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ.setdefault("CANOPY_ACCOUNT_KEY", "cnp_test")

import uvicorn.config  # noqa: E402
import logging.config  # noqa: E402

logging.config.dictConfig(uvicorn.config.LOGGING_CONFIG)  # what uvicorn does before importing the app
import main  # noqa: E402

passed = 0


def check(name, cond, info=""):
    global passed
    assert cond, f"{name}: {info}"
    passed += 1


STAMP = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} "
record = logging.LogRecord("yt-speed", logging.INFO, __file__, 1, "connected to %s", ("TV",), None)
record.created, record.msecs = 0.0, 120.0  # the epoch: 1970-01-01 00:00:00 UTC whatever the local zone
for name in ("", "uvicorn", "uvicorn.access"):
    handlers = logging.getLogger(name).handlers
    check(f"{name or 'root'} has a handler", handlers, handlers)
    for h in handlers:
        line = h.format(record)
        check(f"{name or 'root'} lines are stamped", re.match(STAMP, line), line)
        check(f"{name or 'root'} lines are in UTC", line.startswith("1970-01-01 00:00:00,120 INFO yt-speed: "), line)

access = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                           ("1.2.3.4:5", "GET", "/devices", "1.1", 200), None)
line = logging.getLogger("uvicorn.access").handlers[0].format(access)
check("access lines keep the request", re.match(STAMP + r'INFO uvicorn.access: 1.2.3.4:5 - "GET /devices HTTP/1.1" 200$',
                                                line), line)
print(f"{passed} checks passed")
