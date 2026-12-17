"""Logging whether the TV's YouTube app is in the Lounge session (loungeStatus lists a LOUNGE_SCREEN).

    python -I tests/test_presence.py [repo]

On each connect the state is logged; in between, only a change is.
"""
import asyncio, json, logging, os, sys, tempfile
from pathlib import Path

REPO = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)
sys.path.insert(0, str(REPO))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ.setdefault("CANOPY_ACCOUNT_KEY", "cnp_test")
import main  # noqa: E402

main.RECONNECT_S = 0.05
passed = 0


def check(name, cond, info=""):
    global passed
    assert cond, f"{name}: {info}"
    passed += 1


class Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines, self.devices, self.other = [], [], []

    def emit(self, record):
        msg = record.getMessage()
        if "YouTube app" in msg:
            self.lines.append(msg)
        elif "session devices:" in msg:
            self.devices.append(msg)
        else:
            self.other.append(msg)


cap = Capture()
main.log.addHandler(cap)

TV = {"app": "lb-v4", "name": "Bedroom TV", "id": "tv-device-id", "type": "LOUNGE_SCREEN",
      "deviceInfo": json.dumps({"clientName": "tvhtml5"})}
US = {"app": "web", "name": "Canopy Control", "id": "remote-id-1", "type": "REMOTE_CONTROL"}
ISB = {"app": "web", "name": "iSponsorBlockTV", "id": "remote-id-2", "type": "REMOTE_CONTROL"}


def status(*devices):
    return ["loungeStatus", {"devices": json.dumps(list(devices)), "connectionEventDetails": "{}"}]


async def session(d, at_connect, during):
    """One connect whose bind reply carries `at_connect` events, then a subscription that delivers
    `during` and ends; the next connect blocks until cancelled."""
    api, n = d.api, [0]

    async def connect():
        n[0] += 1
        if n[0] > 1:
            await asyncio.Event().wait()
        if at_connect:
            await api._process_events([[i, e] for i, e in enumerate(at_connect)])
        return True

    async def subscribe():
        for i, e in enumerate(during):
            await api._process_events([[100 + i, e]])

    async def nothing(*a, **k):
        return None

    api.auth.screen_id = "screen-id-not-a-real-tv"
    api.linked = lambda: True
    api.connect, api.subscribe, api.get_now_playing = connect, subscribe, nothing
    task = asyncio.create_task(d._loop())
    await asyncio.sleep(0.3)
    task.cancel()


async def run():
    # Present at connect, gone, back, a repeat: one line each for connect and the two changes.
    d = main.Device("owner-1", "Bedroom TV")
    cap.lines.clear()
    await session(d, [status(US, TV)], [status(US, TV), status(US, ISB), status(US, ISB),
                                        status(TV, US, ISB), status(TV, US)])
    check("present at connect, then only changes", cap.lines == [
        "Bedroom TV: YouTube app in the session",
        "Bedroom TV: YouTube app NOT in the session (only remotes: Canopy Control (REMOTE_CONTROL), "
        "iSponsorBlockTV (REMOTE_CONTROL))",
        "Bedroom TV: YouTube app in the session",
    ], cap.lines)
    check("no ids in the log", not any("remote-id" in l or "tv-device-id" in l for l in cap.lines), cap.lines)
    check("pyytlounge still sees the screen", d.api.screen_name == "Bedroom TV", d.api.screen_name)

    # Absent at connect: logged at once, even though nothing changed.
    d = main.Device("owner-1", "Living Room TV")
    cap.lines.clear()
    await session(d, [status(US)], [status(US)])
    check("absent at connect is logged", cap.lines == [
        "Living Room TV: YouTube app NOT in the session (only remotes: Canopy Control (REMOTE_CONTROL))",
    ], cap.lines)

    # No loungeStatus in the connect: unknown, then the first one counts as a change.
    d = main.Device("owner-1", "Den TV")
    cap.lines.clear()
    await session(d, [], [status(US, TV)])
    check("no loungeStatus at connect: unknown, then its state", cap.lines == [
        "Den TV: YouTube app presence unknown (no loungeStatus yet)",
        "Den TV: YouTube app in the session",
    ], cap.lines)

    # A malformed loungeStatus doesn't break presence logging.
    d = main.Device("owner-1", "Odd TV")
    cap.lines.clear()
    d._note_lounge_status({"devices": [US]})  # already a list, not a string
    check("a list instead of a JSON string works", d._tv_in_session is False and d._session_remotes ==
          ["Canopy Control (REMOTE_CONTROL)"], d._session_remotes)
    check("nothing logged before a connect", cap.lines == [], cap.lines)

    # The device list: logged with ids, only when it differs from the last one for that TV.
    tv = dict(TV, id="tv-device-id-full", deviceInfo=json.dumps({"brand": "Apple", "model": "AppleTV14,1",
                                                                  "clientName": "tvhtml5"}),
              capabilities="que,dsdtr,atp", loungeToken="secret-value")
    line = main.describe_lounge_devices([US, tv, ISB], ours="remote-id-1")
    check("describe: one entry per device, sorted, ids cut but the TV's", line ==
          'LOUNGE_SCREEN "Bedroom TV" app=lb-v4 id=tv-device-id-full info.brand=Apple info.clientName=tvhtml5 '
          'info.model=AppleTV14,1 | REMOTE_CONTROL "Canopy Control" (us) app=web id=remote-i | '
          'REMOTE_CONTROL "iSponsorBlockTV" app=web id=remote-i', line)
    check("describe: no tokens or keys", "secret" not in line and "que," not in line, line)
    check("describe: order doesn't matter", main.describe_lounge_devices([ISB, tv, US], ours="remote-id-1") == line)
    check("describe: nothing", main.describe_lounge_devices([]) == "none")
    check("describe: junk is skipped", main.describe_lounge_devices(["x", None, {"type": 3}]) == '3 "?"')

    d = main.Device("owner-1", "Bedroom TV")
    cap.devices.clear()
    await session(d, [status(US, TV)], [status(TV, US), status(US, TV), status(US, ISB), status(US, ISB),
                                        status(ISB, US, TV)])
    check("device list: logged at connect, then only when it differs", len(cap.devices) == 3, cap.devices)
    check("device list: the TV's full id", "id=tv-device-id " in cap.devices[0] + " ", cap.devices[0])
    check("device list: the TV's name", cap.devices[0].startswith("Bedroom TV: session devices: "), cap.devices[0])
    us_id = d.api.remote_id
    d._note_lounge_status({"devices": json.dumps([US, TV, ISB])})  # a later session, same devices: no line
    check("device list: same devices after a reconnect aren't logged again", len(cap.devices) == 3, cap.devices)
    d._note_lounge_status({"devices": json.dumps([dict(TV, id="new-screen"), dict(US, id=us_id), ISB])})
    check("device list: a new TV id is logged", len(cap.devices) == 4 and "id=new-screen" in cap.devices[-1],
          cap.devices)
    check("device list: our remote is marked", '"Canopy Control" (us)' in cap.devices[-1], cap.devices[-1])
    isb = str(main.uuid.uuid5(main.ISBTV_REMOTE_ID_NS, "isponsorblocktv:" + d.api.auth.screen_id))
    d._note_lounge_status({"devices": json.dumps([TV, dict(ISB, id=isb)])})
    check("device list: iSponsorBlockTV's remote is marked", '"iSponsorBlockTV" (isbtv)' in cap.devices[-1],
          cap.devices[-1])
    d2 = main.Device("owner-1", "Other TV")
    d2._note_lounge_status({"devices": json.dumps([TV, dict(ISB, id=isb)])})
    check("device list: deduped per TV", len(cap.devices) == 6 and cap.devices[-1].startswith("Other TV:"),
          cap.devices)

    # Why a session ended, and unhandled events that mention the screen, logged in full.
    d = main.Device("owner-1", "Bedroom TV")
    cap.other.clear()
    await session(d, [status(US, TV)], [["loungeScreenConnected", {"screenId": "abc", "loungeToken": "tok"}],
                                        ["somethingElse", {"x": 1}],
                                        ["loungeScreenDisconnected", {"reason": "disconnectedByUser"}]])
    unhandled = [l for l in cap.other if "unhandled lounge event" in l]
    check("unhandled screen event logged in full, token redacted", unhandled == [
        'Bedroom TV: unhandled lounge event loungeScreenConnected [{"screenId": "abc", "loungeToken": "<redacted>"}]'],
        cap.other)
    check("disconnect payload logged", 'Bedroom TV: loungeScreenDisconnected [{"reason": "disconnectedByUser"}]'
          in cap.other, cap.other)
    ended = [l for l in cap.other if l.startswith("session ended:")]
    check("session end has its reason", len(ended) == 1 and 'loungeScreenDisconnected {"reason": '
          '"disconnectedByUser"}' in ended[0] and "lounge token dropped" in ended[0] and "sid cleared" in ended[0]
          and "last event loungeScreenDisconnected" in ended[0], ended)
    check("redact: nested JSON strings", main.redact({"a": json.dumps({"refreshToken": "x"})}) ==
          {"a": '{"refreshToken": "<redacted>"}'})

    # A connect that keeps failing is logged once, then again only when the reason changes.
    d = main.Device("owner-1", "Off TV")
    cap.other.clear()
    for rejected in (False, False, True, True):
        d.api.token_rejected = rejected
        d._log_connect_failed()
    check("connect failures: once per reason", [l for l in cap.other if "connect failed" in l] == [
        "Off TV: connect failed: not connected (logged again only if that changes)",
        "Off TV: connect failed: lounge token rejected (401) (logged again only if that changes)"], cap.other)


asyncio.run(run())
print(f"{passed} checks passed")
