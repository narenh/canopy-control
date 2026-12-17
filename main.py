"""yt-speed: hold YouTube Lounge sessions to TVs, per Canopy Account, and expose a tiny HTTP API.

Every route needs `Authorization: Bearer <Canopy session token>` (the iOS app's sign-in). Each
person sees and controls only the TVs they paired; two people can pair the same TV, each with
their own Lounge session. Up to MAX_DEVICES TVs per person. There is no web UI.

GET    /devices                   - the caller's TVs with connection/playback state: {"id", "name",
                                   "connected", "video_id", "title", "channel", "speed", "captions",
                                   "playing", "skip_sponsors"?}, also what pair, PATCH, speed, captions
                                   and playback return. "playing": true (playing or starting), false
                                   (paused, stopped, ended) or null (the TV hasn't said yet)
POST   /pair {"code": "..."}      - pair another TV via its "Link with TV code"
PATCH  /devices/{id} {"name": ..., "skip_sponsors": bool} - either or both: rename a TV (trimmed,
                                   1-40 chars; null or "" = the TV's own name), skip sponsors on it
DELETE /devices/{id}              - forget a TV (ends Live Activities showing it)
GET    /skip-tvs                  - the caller's Sponsor Block only TVs: [{"id", "name"}]
POST   /skip-tvs {"code": "..."}  - add one via its "Link with TV code": {"id", "name"}
PATCH  /skip-tvs/{id} {"name": ...} - rename (same rules as PATCH /devices)
DELETE /skip-tvs/{id}             - forget one: {"removed": id}
POST   /devices/{id}/speed/{x}    - x in 1, 1.25, 1.5, 1.75, 2; with the caller's auto_captions on,
                                   also captions on above 1, off at 1; off: only the speed
POST   /devices/{id}/captions/{on|off}   - last of slider/toggle wins, re-applied to each new video
                                   (with the TV owner's captions_always on: this video only)
POST   /devices/{id}/playback/{play|pause} - 409 with no video; waits briefly for the TV to confirm
GET    /me/settings               - the caller's settings: {"auto_captions": bool (default true),
                                   "captions_always": bool (default false)}
PATCH  /me/settings {"auto_captions": bool, "captions_always": bool} - change either or both
                                   (strict bools; {} is 422); returns all of them. Stored per person
                                   in settings.json, only non-defaults. The two are exclusive: turning
                                   one on turns the other off; both true is 422.
                                   captions_always: every new video on the person's TVs gets captions
                                   on, whatever the speed (and speed requests don't touch captions);
                                   the toggle still works for the current video.
PUT    /installs/{uuid}           - an app install's Live Activity tokens (see below)
DELETE /installs/{uuid}           - forget an install (the app's sign-out)

Errors are JSON {"detail": "<sentence>"}, plus "reason" for: 401 signed_out, 403 email_unverified,
503 account_unreachable, 409 too_many_devices, 403 skip_not_allowed, 409 already_paired (POST
/skip-tvs of a TV that is already one of the caller's paired TVs; the body also has "id" and
"device_id", that TV's id). A speed or caption command
that doesn't reach the TV is a 503 (and starts a fresh Lounge session), not a 500.

Titles (oembed.py): "title" and "channel" are the TV's current video's, from YouTube's public oEmbed
endpoint, fetched in the background when the video changes and cached per video id; null until
fetched, with no video, or when oEmbed has none (private/unembeddable; retried after 10 min).

Shorts (shorts.py): when a TV's video turns out to be a Short (youtube.com/shorts/<id> answers 200,
not a redirect), it's set to 1x with captions off, and want_captions goes off too. Nothing is
restored after the Short: the next video plays at 1x without captions until someone changes it,
except with the owner's captions_always on: the next regular video gets captions on again.

Autoplay guard: YouTube on Apple TV plays the next video when one ends even with autoplay off (it
reports ended, then a new video, with no command from anyone). When a TV reports a different video
within AUTOPLAY_WINDOW_S of the last one ending (and none of our commands since), it's paused once,
when the TV first reports it Playing (within AUTOPLAY_PAUSE_WINDOW_S of the switch; a pause sent
while it's still loading can be dropped). AUTOPLAY_GUARD=0 turns this off.

Skip sponsors (an iSponsorBlockTV container next to this one, isbtv.py): on when ISPONSORBLOCKTV_CONFIG
is set. Each TV in GET /devices etc. then has "skip_sponsors", except for SKIP_HIDDEN_PERSON_IDS (and
for everyone when it's off), who get 403 skip_not_allowed for PATCH {"skip_sponsors": ...}. The TVs
with it on, for anyone not hidden, are rendered into iSponsorBlockTV's config.json.

Sponsor Block only TVs (skip_tvs.json): TVs enrolled in iSponsorBlockTV and nothing else. No Device,
no Lounge session, never in GET /devices or Live Activities. Same gating as skip_sponsors (403
skip_not_allowed when it's off or the person is hidden), up to SKIP_TVS_LIMIT (default 5, per person
overridable with SKIP_TVS_LIMITS, see isbtv.py) per person (409
too_many_devices). Adding one pairs only far enough to learn the TV's screen id and name (POST
/pairing/get_screen; no remote session is opened) and closes that again. POST /pair of a TV the
caller has as one of these converts it: the new Device keeps the custom name, skip_sponsors goes on
(if allowed), and the entry is removed. The config is the union of the paired TVs with skip_sponsors
on and all these entries, minus hidden owners; a rename never rewrites it.

Live Activities (Canopy Control, through the canopy-apns relay; live_push.py): PUT /installs/{uuid}
takes {"environment": "sandbox"|"production", "push_to_start_token": hex, "activity": {"token":
hex, "device_id": "<one of the caller's TVs>"}}, all optional, null clears. When one of a person's
TVs starts playing (a new video, or the first Playing after the session connects or after 30 min
without), each of their installs gets an update if its activity already shows that TV (and is
under 8 h old), else a push-to-start (at most one per install and TV per 2 min). Speed, captions,
connection and name changes go to the activities showing that TV, debounced 0.5 s. When a TV stops
playing (video ended, Stopped, nowPlaying with no video, YouTube closed, or the session ended and
reconnecting failed) and doesn't play again (Playing/Starting; or Paused, after a dropped session)
within LIVE_ACTIVITY_END_GRACE_S, the activities showing it are ended (dismissed now) and
forgotten, as when the TV is removed. Paused alone isn't stopping; a forced _resubscribe() doesn't
count, nor does a session end that reconnects (YouTube ends them every ~5 min; a video that keeps
playing reports nothing new), nor a nowPlaying with no video within RECONNECT_QUIET_S of
connecting while we know the TV's video (the TV's answer to our getNowPlaying).

Env: CANOPY_ACCOUNT_KEY (required; the site key from the Account Manager's Sites tab),
CANOPY_ACCOUNT_URL (default https://account.canopysf.com), DATA_DIR (default /data),
CAPTION_LANG (default en), CANOPY_APNS_KEY (this instance's relay key; unset = no pushes),
CANOPY_APNS_URL (default https://apns.canopysf.com), CANOPY_CONTROL_BUNDLE_ID (default
com.canopysf.CanopyControl), AUTOPLAY_GUARD (default on; 0/false/no/off: off); for skip
sponsors, ISPONSORBLOCKTV_CONFIG, SKIP_HIDDEN_PERSON_IDS and the iSponsorBlockTV settings in isbtv.py.
"""
import asyncio, hashlib, json, logging, os, tempfile, time, uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictBool, model_validator
from pyytlounge import EventListener
from pyytlounge.models import State

import canopy_account
from lounge import LoungeApi
import isbtv
import live_push
import oembed
import shorts

# How our remote appears on the TV ("Canopy Control connected"). iSponsorBlockTV joins under its own
# name (isbtv.DEFAULT_JOIN_NAME), so the two can be told apart there. Display only: the remote id
# comes from lounge.LoungeApi.remote_id.
REMOTE_NAME = "Canopy Control"

DATA = Path(os.environ.get("DATA_DIR", "/data"))
DEVICES_FILE = DATA / "devices.json"
SETTINGS_FILE = DATA / "settings.json"
SKIP_TVS_FILE = DATA / "skip_tvs.json"  # Sponsor Block only TVs: no Device, no Lounge session
LEGACY_AUTH = DATA / "auth.json"  # single-TV file from earlier versions, no owner: ignored
CAPTION_LANG = os.environ.get("CAPTION_LANG", "en")
CAPTION_WAIT = 1.5  # seconds to wait for the TV to confirm a speed or caption change (it takes well under 1)
RESUBSCRIBE_GAP_S = 30  # at most one forced resubscribe per TV this often
SPEEDS = {1.0, 1.25, 1.5, 1.75, 2.0}
MAX_DEVICES = 10  # TVs per person
MAX_NAME = 40  # characters in a TV name set from the app
CANOPY_ACCOUNT_URL = (os.environ.get("CANOPY_ACCOUNT_URL") or "").strip() or canopy_account.DEFAULT_URL
CANOPY_ACCOUNT_KEY = (os.environ.get("CANOPY_ACCOUNT_KEY") or "").strip()
CANOPY_APNS_URL = (os.environ.get("CANOPY_APNS_URL") or "").strip() or live_push.DEFAULT_URL
CANOPY_APNS_KEY = (os.environ.get("CANOPY_APNS_KEY") or "").strip()
CANOPY_CONTROL_BUNDLE_ID = (os.environ.get("CANOPY_CONTROL_BUNDLE_ID") or "").strip() or live_push.DEFAULT_BUNDLE_ID
RECONNECT_S = 10  # wait between failed Lounge connection attempts (a routine session end reconnects at once)
EVENT_SILENCE_S = 60  # the TV sends something at least every 30 s: this long with nothing, the session is dead
# Log every raw Lounge event from the TV (type and a truncated payload), for diagnosing what
# the TV actually reports. On by default while Live Activity starts are being debugged.
LOG_LOUNGE_EVENTS = (os.environ.get("LOG_LOUNGE_EVENTS") or "1").strip().lower() not in ("0", "false", "no", "off")
# Pause a video the TV autoplayed after the last one ended (see Device._autoplay_check).
AUTOPLAY_GUARD = (os.environ.get("AUTOPLAY_GUARD") or "1").strip().lower() not in ("0", "false", "no", "off")
AUTOPLAY_WINDOW_S = 5  # a different video this soon after one ended is an autoplay
AUTOPLAY_PAUSE_WINDOW_S = 15  # it's paused when it first plays within this long of the switch
PLAY_IDLE_S = 30 * 60  # Playing again after this long without counts as starting to play
LIVE_ACTIVITY_END_GRACE_S = 60  # a TV that stopped playing has this long to play again before its activities end
RECONNECT_QUIET_S = 15  # a nowPlaying with no video this soon after connecting answers our getNowPlaying: not a stop
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"  # asctime: "2026-12-17 19:03:09,120", UTC


def setup_logging():
    """UTC timestamps on every line, ours and uvicorn's, in the same form as iSponsorBlockTV's so
    the two services' logs line up. uvicorn has already set up its own loggers (they don't
    propagate to the root) by the time it imports this module: give their handlers our format."""
    logging.Formatter.converter = time.gmtime
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        for handler in logging.getLogger(name).handlers:
            handler.setFormatter(logging.Formatter(LOG_FORMAT))


log = logging.getLogger("yt-speed")
setup_logging()
ISBTV = isbtv.from_env(os.environ)  # None: skip sponsors is off
canopy = canopy_account.CanopyAccount(CANOPY_ACCOUNT_URL, CANOPY_ACCOUNT_KEY) if CANOPY_ACCOUNT_KEY else None
titles = oembed.Titles()  # the current video's title and channel, fetched in the background
shorts_check = shorts.Shorts()  # whether a video is a Short (see Device._reset_for_short)


# iSponsorBlockTV's remote id on a TV, as its patched connect() in docker-compose.yml makes it: lets
# the device-list log line say which remote is which.
ISBTV_REMOTE_ID_NS = uuid.UUID("c9d837e6-a56b-4605-ba6f-bc39a6d9e93c")
SECRET_WORDS = ("token", "key", "secret")  # never log a loungeStatus field whose name has one of these
NOISY_FIELDS = {"capabilities", "experiments", "deviceInfo"}  # long and not identifying (deviceInfo: below)


# Event types pyytlounge (or we) act on; c and S never reach _process_event. Any other type that
# mentions the screen, disconnecting, pairing or an error is logged in full (see _note_event).
HANDLED_EVENTS = {"onStateChange", "nowPlaying", "onVolumeChanged", "onAutoplayModeChanged", "onAdStateChange",
                  "adPlaying", "onSubtitlesTrackChanged", "autoplayUpNext", "onPlaybackSpeedChanged",
                  "loungeStatus", "loungeScreenDisconnected", "noop"}
NOTABLE_WORDS = ("screen", "disconnect", "pair", "error")


def redact(value):
    """A payload with the values of token- or key-like fields replaced, for logging it in full."""
    if isinstance(value, dict):
        return {k: "<redacted>" if any(w in str(k).lower() for w in SECRET_WORDS) else redact(v)
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str) and value[:1] in "{[":
        try:  # Lounge payloads nest JSON in strings
            return json.dumps(redact(json.loads(value)))
        except ValueError:
            pass
    return value


def token_fp(token: str | None) -> str:
    """A short fingerprint of a lounge token, to see in the log when it changes without logging it."""
    return hashlib.sha256(token.encode()).hexdigest()[:8] if token else "none"


def utc(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(ts)) if ts else "unknown"


def describe_lounge_devices(devices: list, ours: str | None = None, isbtv_id: str | None = None) -> str:
    """One line for the devices in a loungeStatus: each one's type, name and the other short string
    fields it carries (ids and the like), sorted so the same set always reads the same. Ids are cut
    to 8 characters except the TV's own (LOUNGE_SCREEN). deviceInfo's fields are added as info.*.
    Fields named like tokens or keys are left out. `ours` / `isbtv_id`: remote ids to mark."""
    def fields(d: dict, prefix: str, full_ids: bool) -> list[str]:
        out = []
        for k in sorted(d):
            v = d[k]
            if k in ("type", "name") and not prefix or k in NOISY_FIELDS:
                continue
            if any(w in k.lower() for w in SECRET_WORDS) or not isinstance(v, (str, int, float, bool)):
                continue
            v = str(v)
            if not full_ids and (k == "id" or k.endswith(("Id", "ID"))):
                v = v[:8]
            elif len(v) > 40:
                v = v[:40] + "…"
            out.append(f"{prefix}{k}={v}")
        return out

    parts = []
    for d in devices:
        if not isinstance(d, dict):
            continue
        screen = d.get("type") == "LOUNGE_SCREEN"
        bits = [str(d.get("type") or "?"), json.dumps(str(d.get("name") or "?"))]
        if ours and d.get("id") == ours:
            bits.append("(us)")
        elif isbtv_id and d.get("id") == isbtv_id:
            bits.append("(isbtv)")
        bits += fields(d, "", screen)
        info = d.get("deviceInfo")
        try:
            info = json.loads(info) if isinstance(info, str) else info
        except ValueError:
            info = None
        if isinstance(info, dict):
            bits += fields(info, "info.", screen)
        parts.append(" ".join(bits))
    return " | ".join(sorted(parts)) or "none"


class Device(EventListener):
    """One paired TV: its Lounge session, reconnect loop, and last-known playback state."""

    def __init__(self, owner: str, name: str = "TV", custom_name: str | None = None,
                 skip_sponsors: bool = False):
        self.owner = owner  # Canopy person id of whoever paired it
        self.name = name  # what the TV calls itself
        self.custom_name = custom_name  # what its owner renamed it to, if they did
        self.skip_sponsors = skip_sponsors  # its owner wants iSponsorBlockTV on it
        self.api = LoungeApi(REMOTE_NAME, self, owner)  # its own remote id: see lounge.py
        # whether the TV's YouTube app is in the Lounge session (see _note_lounge_status)
        self._tv_in_session: bool | None = None  # None: no loungeStatus since the last connect
        self._session_remotes: list[str] = []  # the other devices in it: "name (type)"
        self._presence_logged: object = None  # last state logged since the connect; None: not yet
        self._devices_logged: str | None = None  # last device-list line logged (see _log_devices)
        # for logging why a session ended (see _session_end_reason); reset at each connect
        self._last_event: tuple[str, float] | None = None  # last event type other than noop, and when
        self._disconnect_payload: object = None  # the session's loungeScreenDisconnected, if any
        self._silent_for: float | None = None  # _subscribe gave up after this long with nothing
        self._connect_failure: str | None = None  # last failed connect logged; None after a success
        self._watch_presence()
        if LOG_LOUNGE_EVENTS:
            self._log_raw_events()
        self.task: asyncio.Task | None = None
        self._resubscribed_at = float("-inf")
        self._video_id: str | None = None
        self.speed = 1.0
        self.captions = False  # only ever set from the TV's onSubtitlesTrackChanged
        self.playing: bool | None = None  # Playing/Starting vs Paused/Stopped/ended; None until the TV says
        self._playing_changed = asyncio.Event()
        self.want_captions: bool | None = None  # last control wins: slider (on above 1x) or toggle
        self._captions_changed = asyncio.Event()
        self._speed_changed = asyncio.Event()
        self._auto_captioned: str | None = None  # last video want_captions was applied to
        # for Live Activities: when this TV "starts playing" (see _note_state)
        self._fresh = True  # no Playing seen since the session (re)connected
        self._playing = False
        self._paused = False  # last reported state was Paused (on a video)
        self._played_video: str | None = None  # last video reported Playing
        self._stopped_at = 0.0  # when it last stopped being Playing (live.clock time)
        self._end_task: asyncio.Task | None = None  # pending end of its activities (see _stopping)
        self._end_why = ""  # what that end is for
        self._dropped: str | None = None  # a session dropped and we haven't reconnected yet: why (see _loop)
        self._connected_at = float("-inf")  # last successful connect (time.monotonic)
        self._short_task: asyncio.Task | None = None  # see _check_short
        # autoplay guard (see _autoplay_check)
        self._ended_at = float("-inf")  # when the TV last reported a video ended (time.monotonic)
        self._ended_video: str | None = None  # which video that was
        self._commanded_at = float("-inf")  # when we last sent the TV a command
        self._autoplayed: str | None = None  # a video it autoplayed, not paused yet
        self._autoplayed_at = 0.0  # when it switched to it
        self._autoplay_task: asyncio.Task | None = None  # the pause

    @property
    def video_id(self) -> str | None:
        return self._video_id

    @video_id.setter
    def video_id(self, v: str | None):
        if v == self._video_id:
            return
        titles.want(v)  # in the background: info() shows the title once it's known
        self._autoplay_check(v)
        self._video_id = v
        self._check_short(v)
        # Kept in devices.json: after a restart a TV may not say what it's playing until something
        # changes (it answers getNowPlaying with no video), so the app would show nothing playing.
        try:
            save_devices()
        except Exception:
            log.exception("%s: couldn't save its video", self.display_name)

    # --- events from the TV
    async def now_playing_changed(self, e):
        log.info("%s now playing: video=%s state=%s", self.display_name, e.video_id, e.state.name)
        if e.video_id:
            self.video_id = e.video_id
            # Only with a video: the TV also answers getNowPlaying with no video while it plays.
            self._set_playing(e.state)
        self._note_state(e.state, video=bool(e.video_id))
        if e.state == State.Playing and e.video_id:
            self._autoplay_playing()
        if e.state == State.Playing:
            await self._auto_caption()

    async def playback_state_changed(self, e):
        log.info("%s state: %s (video=%s)", self.display_name, e.state.name, self.video_id)
        if e.state == State.Buffering and self.video_id:  # YouTube's state 0, "ended"
            self._ended_at, self._ended_video = time.monotonic(), self.video_id
        self._set_playing(e.state)
        self._note_state(e.state)
        if e.state == State.Playing:
            self._autoplay_playing()
            await self._auto_caption()

    def _set_playing(self, state):
        playing = state in (State.Playing, State.Starting)
        self._playing_changed.set()
        if playing != self.playing:
            self.playing = playing
            self._changed()

    async def playback_speed_changed(self, e):
        self.speed = e.playback_speed
        self._speed_changed.set()
        self._changed()

    async def disconnected(self, e):
        self._changed()  # pyytlounge drops the session right after this returns; the push is debounced
        self._stopping("disconnected")

    # --- autoplay guard (never raise, never block)
    def _autoplay_check(self, video: str | None):
        """The TV switched to `video`: an autoplay if a different video ended within
        AUTOPLAY_WINDOW_S and we sent no command since. Not a new video with no recent end, nor the
        same video starting again. An end counts once: any change of video uses it up."""
        try:
            ended_at, ended = self._ended_at, self._ended_video
            self._ended_at, self._ended_video = float("-inf"), None
            self._autoplayed = None
            now = time.monotonic()
            if (not AUTOPLAY_GUARD or not video or not ended or video == ended
                    or now - ended_at > AUTOPLAY_WINDOW_S or self._commanded_at >= ended_at):
                return
            log.info("%s autoplayed %s after %s ended: pausing it", self.display_name, video, ended)
            self._autoplayed, self._autoplayed_at = video, now
        except Exception:
            log.exception("%s: autoplay check failed", self.display_name)

    def _autoplay_playing(self):
        """The TV reports Playing: if it's a video it autoplayed, pause it (once, in the background).
        Not on Starting: while it loads, the TV goes Starting, Stopped, Starting again, and a
        pause sent then can be dropped."""
        try:
            video = self._autoplayed
            if not video or video != self.video_id:
                return
            self._autoplayed = None
            if time.monotonic() - self._autoplayed_at > AUTOPLAY_PAUSE_WINDOW_S:
                log.info("%s: autoplayed %s didn't play within %gs: leaving it", self.display_name, video,
                         AUTOPLAY_PAUSE_WINDOW_S)
                return
            self._autoplay_task = asyncio.get_running_loop().create_task(self._pause_autoplayed(video))
        except Exception:
            log.exception("%s: autoplay pause failed", self.display_name)

    async def _pause_autoplayed(self, video: str):
        try:
            await self.set_playing(False)
            log.info("%s paused autoplayed %s", self.display_name, video)
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            log.warning("%s: couldn't pause autoplayed %s: %s", self.display_name, video,
                        getattr(ex, "detail", None) or ex)

    # --- Live Activities (never raise, never block)
    def _note_state(self, state, video=True):
        """Starting to play: Playing a different video than the last one reported Playing, or the
        first Playing since the session (re)connected or after PLAY_IDLE_S without Playing.
        Stopping (see _stopping): the video ended, Stopped, or a nowPlaying with no video (`video`
        false; not within RECONNECT_QUIET_S of connecting if we know its video). Paused is neither, but playing again after a pause counts as starting: if the
        Live Activity never showed up (or was swiped away), unpausing brings it back; if it's
        showing, it just gets an update (live.started_playing decides, and rate-limits starts)."""
        try:
            resumed = self._paused and state in (State.Playing, State.Starting)
            self._paused = state == State.Paused and video
            if state in (State.Playing, State.Starting):
                self._playing_again(state.name)
            elif state == State.Paused and video:
                self._playing_again("Paused", connection_only=True)
            elif (not video and self.video_id
                  and time.monotonic() - self._connected_at < RECONNECT_QUIET_S):
                # The TV answering our getNowPlaying with only a listId while it plays: not a stop.
                log.info("%s: no video in nowPlaying just after connecting: keeping %s",
                         self.display_name, self.video_id)
                return
            elif state in (State.Buffering, State.Stopped) or not video:
                # pyytlounge's Buffering is YouTube's state 0, "ended" (see pyytlounge/models.py)
                self._stopping("no video" if not video else "ended" if state == State.Buffering else "stopped")
            now = live.clock()
            # Starting (YouTube's "buffering") counts too: after a session drop the TV may only
            # report a new video as Starting, with no later Playing event to catch.
            if state not in (State.Playing, State.Starting):
                if self._playing:
                    self._playing, self._stopped_at = False, now
                return
            starts = (self._fresh or self.video_id != self._played_video or resumed
                      or (not self._playing and now - self._stopped_at >= PLAY_IDLE_S))
            self._fresh, self._playing, self._played_video = False, True, self.video_id
            if starts:
                log.info("%s %s %s", self.display_name, "resumes" if resumed else "starts playing", self.video_id)
                live.started_playing(self.owner, self.id)
        except Exception:
            log.exception("%s: live activity start check failed", self.display_name)

    def _changed(self):
        try:
            live.changed(self.owner, self.id)
        except Exception:
            log.exception("%s: live activity update failed", self.display_name)

    CONNECTION = ("disconnected", "session ended", "session error")  # _stopping reasons

    def _stopping(self, why: str):
        """The TV stopped playing (why: ended, stopped, no video, or one of CONNECTION): end the
        Live Activities showing it in LIVE_ACTIVITY_END_GRACE_S unless it plays again first (see
        _playing_again). One pending end per TV: a second stop keeps the first one's deadline.
        Nothing to do with pushes off or no activity showing it; ended() ends whatever shows it
        when the grace is up."""
        try:
            if (not live.relay or (self._end_task and not self._end_task.done())
                    or not live.showing(self.owner, self.id)):  # nothing to end
                return
            grace = LIVE_ACTIVITY_END_GRACE_S
            log.info("%s stopped playing (%s): ending its Live Activities in %gs unless it plays again",
                     self.display_name, why, grace)
            self._end_why = why
            self._end_task = asyncio.get_running_loop().create_task(self._end_later(grace))
        except Exception:
            log.exception("%s: live activity end check failed", self.display_name)

    def _playing_again(self, state: str, connection_only=False):
        """Playing or Starting (any video) cancels a pending end. So does Paused on a video, but
        only an end for a dropped session (the TV came back, and Paused isn't stopping); an ended
        or stopped video has to play again."""
        task = self._end_task
        if not task or task.done() or (connection_only and self._end_why not in self.CONNECTION):
            return
        task.cancel()
        self._end_task = None
        log.info("%s reported %s within the grace period: keeping its Live Activities (was: %s)",
                 self.display_name, state, self._end_why)

    async def _end_later(self, grace: float):
        await asyncio.sleep(grace)
        if self._end_task is asyncio.current_task():
            self._end_task = None
        try:
            n = live.ended(self.owner, self.id, activity_state(self))
            log.info("%s didn't play again within %gs (%s): ended %d Live Activit%s", self.display_name, grace,
                     self._end_why, n, "y" if n == 1 else "ies")
            self._fresh = True  # its next Playing (even of the same video) starts a new activity
        except Exception:
            log.exception("%s: ending live activities failed", self.display_name)

    async def set_speed(self, speed: float):
        """Set the speed and, if it changes, wait for the TV to apply it: a caption command
        sent while the TV is still changing speed gets dropped."""
        changing = speed != self.speed
        self._speed_changed.clear()
        await self._send("speed", self.api.set_playback_speed(speed))
        if changing:
            try:
                await asyncio.wait_for(self._speed_changed.wait(), CAPTION_WAIT)
            except asyncio.TimeoutError:
                log.warning("%s: TV didn't report a speed change to %s", self.display_name, speed)
                self._resubscribe()
        self.speed = speed  # callers render the response, even if the TV's event is late
        self._changed()

    def _log_raw_events(self):
        """Wrap pyytlounge's event dispatch to log what the TV sends before it's interpreted."""
        dispatch = getattr(self.api, "_process_event", None)
        if dispatch is None:  # a pyytlounge without it (or a test fake): nothing to wrap
            return

        async def logged(event_type, args):
            if event_type != "noop":
                try:
                    payload = "" if event_type == "loungeStatus" else json.dumps(args, default=str)[:400]
                except Exception:
                    payload = "?"
                log.info("%s lounge event %s %s", self.display_name, event_type, payload)
            return await dispatch(event_type, args)

        self.api._process_event = logged

    def _watch_presence(self):
        """Wrap pyytlounge's event dispatch to note each loungeStatus (see _note_lounge_status)."""
        dispatch = getattr(self.api, "_process_event", None)
        if dispatch is None:  # a test fake: nothing to wrap
            return

        async def watched(event_type, args):
            self._note_event(event_type, args)
            if event_type == "loungeStatus":
                try:
                    self._note_lounge_status(args[0] if args else {})
                except Exception as ex:
                    log.warning("%s: couldn't read loungeStatus: %s", self.display_name, ex)
            return await dispatch(event_type, args)

        self.api._process_event = watched

    def _note_event(self, event_type: str, args):
        """For diagnosing deaf TVs: log loungeScreenDisconnected in full, and any event type we don't
        handle that mentions the screen, disconnecting, pairing or an error; remember the last event
        for the session-end line. Never raises."""
        try:
            if event_type == "noop":
                return
            self._last_event = (event_type, time.monotonic())
            if event_type == "loungeScreenDisconnected":
                self._disconnect_payload = args[0] if args else None
                log.info("%s: loungeScreenDisconnected %s", self.display_name,
                         json.dumps(redact(args), default=str))
            elif event_type not in HANDLED_EVENTS:
                payload = json.dumps(redact(args), default=str)
                if any(w in f"{event_type} {payload}".lower() for w in NOTABLE_WORDS):
                    log.info("%s: unhandled lounge event %s %s", self.display_name, event_type, payload)
        except Exception as ex:
            log.warning("%s: couldn't note lounge event %s: %s", self.display_name, event_type, ex)

    def _session_end_reason(self) -> str:
        """What we know about why the session just ended. Never raises."""
        try:
            api, why = self.api, []
            if self._silent_for is not None:
                why.append(f"nothing from the TV for {self._silent_for:.0f}s")
            result = getattr(api, "session_result", None)
            if result:
                why.append(f"subscribe HTTP {result[0]} {result[1]}")
            if self._disconnect_payload is not None:
                why.append("loungeScreenDisconnected " + json.dumps(redact(self._disconnect_payload), default=str))
            if getattr(api, "token_rejected", False):
                why.append("lounge token dropped")
            why.append("still connected" if api.connected() else "sid cleared")
            if self._last_event:
                why.append(f"last event {self._last_event[0]} {time.monotonic() - self._last_event[1]:.0f}s before")
            return "; ".join(why)
        except Exception as ex:
            return f"unknown ({ex})"

    def _reset_session_notes(self):
        self._last_event = self._disconnect_payload = self._silent_for = None
        if hasattr(self.api, "session_result"):
            self.api.session_result, self.api.token_rejected = None, False

    def _note_lounge_status(self, status: dict):
        """Whether the TV's YouTube app is in the session: loungeStatus lists the session's devices
        (a JSON string), the TV's app as a LOUNGE_SCREEN. A session with only remotes in it gets no
        playback events. Logged after each connect (_log_presence) and on a change in between."""
        devices = status.get("devices") or "[]"
        if isinstance(devices, str):
            devices = json.loads(devices)
        self._log_devices(devices)
        present = any(d.get("type") == "LOUNGE_SCREEN" for d in devices)
        self._tv_in_session = present
        self._session_remotes = [f"{d.get('name') or '?'} ({d.get('type') or '?'})"
                                 for d in devices if d.get("type") != "LOUNGE_SCREEN"]
        if self._presence_logged is not None and self._presence_logged != present:
            self._log_presence()

    def _log_devices(self, devices: list):
        """Log who's in the session, ids and all, when that differs from the last line logged for
        this TV (sessions cycle every few minutes with the same devices). For seeing when and how
        the TV's ids move (a re-paired TV gets a new screen id). Never raises."""
        try:
            sid = self.api.auth.screen_id
            isbtv_id = str(uuid.uuid5(ISBTV_REMOTE_ID_NS, "isponsorblocktv:" + sid)) if sid else None
            line = describe_lounge_devices(devices, getattr(self.api, "remote_id", None), isbtv_id)
        except Exception as ex:
            log.warning("%s: couldn't describe the session's devices: %s", self.display_name, ex)
            return
        if line != self._devices_logged:
            self._devices_logged = line
            log.info("%s: session devices: %s", self.display_name, line)

    def _log_presence(self):
        state = self._tv_in_session
        if state is None:
            log.info("%s: YouTube app presence unknown (no loungeStatus yet)", self.display_name)
        elif state:
            log.info("%s: YouTube app in the session", self.display_name)
        else:
            log.info("%s: YouTube app NOT in the session (only remotes: %s)", self.display_name,
                     ", ".join(self._session_remotes) or "none")
        self._presence_logged = "unknown" if state is None else state

    async def subtitles_track_changed(self, e):
        log.info("%s captions: video=%s lang=%r kind=%r", self.display_name, e.video_id, e.language_code, e.kind)
        # The TV sometimes reports nowPlaying with no video (e.g. after a reconnect) while this
        # event names the one on screen.
        if e.video_id and e.video_id != self.video_id:
            log.info("%s video from captions event: %s (was %s)", self.display_name, e.video_id, self.video_id)
            self.video_id = e.video_id
        self.captions = bool(e.language_code)
        self._captions_changed.set()
        self._changed()

    async def _send(self, what: str, command):
        """Await a Lounge command. If it didn't reach the TV (pyytlounge raised: no session,
        YouTube refused it, the network failed; or returned False: YouTube said the session is
        gone), start a fresh session and raise a 503 for the route to answer with (not a bare 500)."""
        self._commanded_at = time.monotonic()  # a video change after this isn't an autoplay
        try:
            if await command is not False:
                return
            why = "the Lounge session is gone"
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            why = str(ex) or type(ex).__name__
        log.warning("%s: %s command failed: %s", self.display_name, what, why)
        self._resubscribe()
        raise HTTPException(503, f"{self.display_name} isn't answering. Reconnecting; try again in a few seconds.")

    # --- captions
    async def _send_captions(self, on: bool):
        if on:
            await self._send("captions", self.api.set_closed_captions(CAPTION_LANG, self.video_id))
        else:
            # pyytlounge sends languageCode="" for off, which the TV ignores. YouTube's own remote
            # (player remote.js) sends setSubtitlesTrack with only the videoId.
            await self._send("captions", self.api._command("setSubtitlesTrack", {"videoId": self.video_id}))

    async def set_playing(self, play: bool):
        """Play or pause; if that's a change, wait for the TV to say so. If it doesn't in time, the
        answer says what was asked for (the TV's event corrects it)."""
        self._playing_changed.clear()
        await self._send("play" if play else "pause", self.api.play() if play else self.api.pause())
        if self.playing != play:
            try:
                await asyncio.wait_for(self._wait_playing(play), CAPTION_WAIT)
            except asyncio.TimeoutError:
                log.info("%s: TV didn't report %s yet", self.display_name, "playing" if play else "paused")
                self.playing = play
                self._changed()

    async def _wait_playing(self, play: bool):
        while self.playing != play:
            await self._playing_changed.wait()
            self._playing_changed.clear()

    async def _auto_caption(self):
        """The TV keeps the speed across videos but not captions, so re-apply the last choice per video."""
        want = True if person_settings(self.owner)["captions_always"] else self.want_captions
        if want is None or not self.video_id or self.video_id == self._auto_captioned:
            return
        self._auto_captioned = self.video_id
        try:
            # Don't wait for the change here: the TV's reply arrives through this same event loop.
            await self._send_captions(want)
        except Exception as ex:
            log.warning("%s auto-captions failed: %s", self.display_name, ex)

    def _check_short(self, video_id: str | None):
        """In the background (needs a running loop; without one, nothing): see _reset_for_short."""
        if not video_id:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._short_task = loop.create_task(self._reset_for_short(video_id))

    async def _reset_for_short(self, video_id: str):
        """A Short plays at 1x with captions off. Nothing is restored after it: the next video
        stays at 1x, and auto-captions (want_captions) stays off, as if the slider had gone to 1x.
        With the owner's captions_always on, _auto_caption still turns them on for the next video."""
        try:
            if await shorts_check.is_short(video_id) is not True or self.video_id != video_id:
                return
            log.info("%s is playing a Short (%s): 1x, captions off", self.display_name, video_id)
            self.want_captions = False
            self._auto_captioned = video_id  # _auto_caption leaves this video alone
            await self.set_speed(1.0)  # sent even if we think it's 1x: our speed may be stale
            await self.set_captions(False)
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            log.warning("%s: couldn't reset for a Short: %s", self.display_name, getattr(ex, "detail", ex))

    async def set_captions(self, on: bool):
        """Ask the TV for captions; if that's a change, wait for the TV to confirm it."""
        self.want_captions = on
        self._auto_captioned = self.video_id
        self._captions_changed.clear()
        await self._send_captions(on)
        if self.captions != on:
            try:
                await asyncio.wait_for(self._captions_changed.wait(), CAPTION_WAIT)
            except asyncio.TimeoutError:
                log.warning("%s: TV didn't report a caption change for %s", self.display_name, self.video_id)
                self._resubscribe()

    # --- lifecycle
    @property
    def display_name(self) -> str:
        return self.custom_name or self.name

    @property
    def id(self) -> str:
        return self.api.auth.screen_id

    async def start(self):
        await self.api.__aenter__()
        self.task = asyncio.create_task(self._loop())

    def _resubscribe(self):
        """A command got no confirmation. The TV applies our commands even when its events stop
        reaching us: YouTube sometimes lets a subscription go quiet a minute or more before it
        ends the session, and every command then waits out CAPTION_WAIT. Start a fresh session
        now instead of waiting for that (at most once per RESUBSCRIBE_GAP_S)."""
        now = time.monotonic()
        if now - self._resubscribed_at < RESUBSCRIBE_GAP_S or not self.task:
            return
        self._resubscribed_at = now
        log.warning("%s: events stopped arriving; starting a fresh session", self.display_name)
        self.task.cancel()
        self.task = asyncio.create_task(self._loop())

    async def stop(self):
        if self.task:
            self.task.cancel()
        if self._autoplay_task:
            self._autoplay_task.cancel()
        if self._end_task:
            self._end_task.cancel()  # removing the TV ends its activities itself (live.removed)
        await self.api.close()

    async def _loop(self):
        """Keep connected + subscribed. Reconnects when the TV app closes or the token expires."""
        while True:
            up = False  # this iteration's session connected
            started = time.monotonic()
            try:
                if not self.api.linked():
                    before = getattr(self.api.auth, "screen_id", None)
                    await self.api.refresh_auth()
                    self._log_refreshed(before)
                    save_devices()
                was_connected = self.api.connected()
                self._tv_in_session, self._presence_logged = None, None  # its loungeStatus is in the connect
                self._reset_session_notes()
                if await self.api.connect():
                    up = True
                    self._connect_failure = None
                    self._dropped, self._connected_at = None, time.monotonic()
                    if not was_connected:
                        self._fresh = True
                    if self.api.screen_name and self.name != self.api.screen_name:
                        self.name = self.api.screen_name
                        save_devices()
                    self._log_connected()
                    self._log_presence()
                    self._changed()
                    await self.api.get_now_playing()
                    await self._subscribe()  # blocks until the session drops
                    log.info("session ended: %s (%s)", self.display_name, self._session_end_reason())
                    # Routine every ~5 min, and a video that keeps playing reports nothing after the
                    # reconnect: only a failed reconnect counts as stopping (below). Our own
                    # _resubscribe() cancels this task instead, so it never gets here.
                    self._dropped = "session ended"
                else:
                    self._log_connect_failed()
            except asyncio.CancelledError:
                raise
            except Exception as ex:
                log.warning("%s session error: %s: %s (%s)", self.display_name, type(ex).__name__, ex,
                            self._session_end_reason() if up else "while connecting")
                if up:
                    self._dropped = "session error"
            if not up and self._dropped:  # the session dropped and reconnecting failed
                self._stopping(self._dropped)
                self._dropped = None
            self._changed()
            # YouTube ends sessions every few minutes. Reconnect at once after one that lasted: the
            # TV announces a video only when it starts (asked later, it may answer with no video),
            # so one that starts while we're away is missed. Wait only after a failed or short one
            # (TV off, app closed), so a session that keeps failing doesn't spin.
            if not up or time.monotonic() - started < RECONNECT_S:
                await asyncio.sleep(RECONNECT_S)

    def _log_connect_failed(self):
        """connect() returned False (pyytlounge logs any status other than 401 itself). Logged once
        until the reason changes or a connect succeeds: a TV that's off fails every RECONNECT_S."""
        why = "lounge token rejected (401)" if getattr(self.api, "token_rejected", False) else "not connected"
        if why != self._connect_failure:
            self._connect_failure = why
            log.info("%s: connect failed: %s (logged again only if that changes)", self.display_name, why)

    def _log_refreshed(self, before: str | None):
        """After refresh_auth(): the new token's fingerprint, and whether YouTube moved the screen id."""
        try:
            auth = self.api.auth
            after = auth.screen_id
            log.info("%s: lounge token refreshed (token %s), screen id %s", self.display_name,
                     token_fp(auth.lounge_id_token),
                     f"{before} -> {after}" if before != after else f"{after} (unchanged)")
        except Exception as ex:
            log.warning("%s: couldn't log the token refresh: %s", self.display_name, ex)

    def _log_connected(self):
        """The ids and token a session connected with: the screen id in full, our remote id, the
        lounge token's fingerprint, when we last refreshed it and its expiry (if known)."""
        try:
            auth, refreshed = self.api.auth, getattr(self.api, "token_refreshed_at", None)
            log.info("connected to %s (TV %s): screen id %s, our remote id %s, lounge token %s "
                     "last refreshed %s, expiry %s", self.display_name, self.id[:8], auth.screen_id,
                     str(getattr(self.api, "remote_id", "?"))[:8], token_fp(auth.lounge_id_token),
                     f"{utc(refreshed)} UTC" if refreshed else "not since start", auth.expiry or "unknown")
        except Exception as ex:
            log.info("connected to %s (couldn't log its ids: %s)", self.display_name, ex)

    async def _subscribe(self):
        """api.subscribe(), but give up on it once the TV has sent nothing for EVENT_SILENCE_S: a
        subscription can stay open long after its session died, and we'd hear nothing until a
        command failed (iSponsorBlockTV's watchdog does the same)."""
        sub = asyncio.ensure_future(self.api.subscribe())
        try:
            while not sub.done():
                await asyncio.wait({sub}, timeout=EVENT_SILENCE_S / 4)
                last = getattr(self.api, "last_event_at", None)
                if not sub.done() and last is not None and time.monotonic() - last > EVENT_SILENCE_S:
                    self._silent_for = time.monotonic() - last
                    log.warning("%s: nothing from the TV for %ds; starting a fresh session",
                                self.display_name, self._silent_for)
                    return
            sub.result()  # its exception, if it raised
        finally:
            sub.cancel()

    def info(self) -> dict:
        titles.want(self.video_id)  # no-op unless it's not cached yet or a failure has expired
        title, channel = titles.get(self.video_id)
        out = {"id": self.id, "name": self.display_name, "connected": self.api.connected(),
               "video_id": self.video_id, "title": title, "channel": channel,
               "speed": self.speed, "captions": self.captions, "playing": self.playing}
        if skip_allowed(self.owner):  # the app shows the toggle only when this is there
            out["skip_sponsors"] = self.skip_sponsors
        return out


def skip_allowed(owner: str) -> bool:
    return ISBTV is not None and owner not in ISBTV.hidden


def activity_state(d: Device) -> dict:
    """The Live Activity content-state for a TV: SpeedAttributes.ContentState in the app."""
    return {"deviceId": d.id, "deviceName": d.display_name, "speed": d.speed, "captions": d.captions,
            "playing": d.playing,
            "connected": d.api.connected()}


devices: dict[tuple[str, str], Device] = {}  # (owner, screen_id) -> Device


def _lookup(owner: str, device_id: str) -> dict | None:
    d = devices.get((owner, device_id))
    return activity_state(d) if d else None


live = live_push.LiveActivities(
    DATA / "installs.json",
    live_push.Relay(CANOPY_APNS_URL, CANOPY_APNS_KEY) if CANOPY_APNS_KEY else None,
    CANOPY_CONTROL_BUNDLE_ID, _lookup)


def save_devices():
    DATA.mkdir(parents=True, exist_ok=True)
    # api.store_auth_state() writes a format load_auth_state() rejects (pyytlounge 3.4 bug)
    DEVICES_FILE.write_text(json.dumps(
        [{"owner": d.owner, "name": d.name, **({"custom_name": d.custom_name} if d.custom_name else {}),
          **({"skip_sponsors": True} if d.skip_sponsors else {}),
          **({"video_id": d.video_id} if d.video_id else {}),
          "auth": d.api.auth.serialize()} for d in devices.values()],
        indent=1))
    render_isbtv()


DEFAULT_SETTINGS = {"auto_captions": True, "captions_always": False}
settings: dict[str, dict] = {}  # person id -> the settings they changed from DEFAULT_SETTINGS


def person_settings(person_id: str) -> dict:
    s = {**DEFAULT_SETTINGS, **settings.get(person_id, {})}
    if s["captions_always"]:  # exclusive (PATCH keeps them so; this covers a hand-edited file)
        s["auto_captions"] = False
    return s


def write_atomic(path: Path, text: str):
    """A temp file in the same directory, then os.replace: a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def save_settings():
    write_atomic(SETTINGS_FILE, json.dumps(settings, indent=1, sort_keys=True))


def load_settings():
    """settings.json: {person id: {setting: value}}, only values that differ from the defaults.
    Anything unreadable is skipped (that person gets the defaults back)."""
    settings.clear()
    try:
        raw = json.loads(SETTINGS_FILE.read_text()) if SETTINGS_FILE.exists() else {}
    except Exception as ex:
        log.warning("ignoring unreadable %s: %s", SETTINGS_FILE, ex)
        raw = {}
    for pid, values in (raw.items() if isinstance(raw, dict) else ()):
        if not isinstance(pid, str) or not pid or not isinstance(values, dict):
            continue
        kept = {k: v for k, v in values.items()
                if k in DEFAULT_SETTINGS and type(v) is type(DEFAULT_SETTINGS[k]) and v != DEFAULT_SETTINGS[k]}
        if kept:
            settings[pid] = kept


skip_tvs: dict[tuple[str, str], dict] = {}  # (owner, screen_id) -> {"owner","screen_id","name","custom_name"?}


def skip_tv_name(e: dict) -> str:
    return e.get("custom_name") or e["name"]


def skip_tv_info(e: dict) -> dict:
    return {"id": e["screen_id"], "name": skip_tv_name(e)}


def save_skip_tvs():
    write_atomic(SKIP_TVS_FILE, json.dumps(list(skip_tvs.values()), indent=1))


def load_skip_tvs():
    """skip_tvs.json: a list of {"owner","screen_id","name","custom_name"?}. A missing file is
    empty; a file that isn't a JSON list is set aside as skip_tvs.json.corrupt (so the next save
    doesn't destroy it) and treated as empty; single bad entries are skipped. Never raises."""
    skip_tvs.clear()
    try:
        raw = json.loads(SKIP_TVS_FILE.read_text()) if SKIP_TVS_FILE.exists() else []
        if not isinstance(raw, list):
            raise ValueError("not a list")
    except Exception as ex:
        log.warning("ignoring unreadable %s: %s", SKIP_TVS_FILE, ex)
        try:
            os.replace(SKIP_TVS_FILE, SKIP_TVS_FILE.with_name(SKIP_TVS_FILE.name + ".corrupt"))
        except OSError:
            pass
        raw = []
    for e in raw:
        owner, sid = (e.get("owner"), e.get("screen_id")) if isinstance(e, dict) else (None, None)
        if not (isinstance(owner, str) and owner and isinstance(sid, str) and sid):
            log.warning("skipping unreadable entry in %s", SKIP_TVS_FILE)
            continue
        name, custom = e.get("name"), e.get("custom_name")
        skip_tvs.setdefault((owner, sid), {
            "owner": owner, "screen_id": sid, "name": name if isinstance(name, str) and name else "TV",
            **({"custom_name": custom} if isinstance(custom, str) and custom else {})})


def render_isbtv():
    """iSponsorBlockTV's config.json from the TVs with skip sponsors on and the Sponsor Block only
    TVs (rewritten only on a change, since every rewrite restarts it). Never raises: a failure here
    mustn't fail a pairing."""
    if ISBTV is None:
        return
    try:
        tvs = [(d.id, isbtv.label(d.id)) for d in devices.values() if d.skip_sponsors and skip_allowed(d.owner)]
        tvs += [(e["screen_id"], isbtv.label(e["screen_id"])) for e in skip_tvs.values() if skip_allowed(e["owner"])]
        if ISBTV.write(tvs):
            log.info("iSponsorBlockTV config: %d TV(s) skipping sponsors", len(ISBTV.devices(tvs)))
    except Exception:
        log.exception("couldn't write iSponsorBlockTV's config %s", ISBTV.path)


def _normalize_auth(data: dict) -> dict:
    if "version" in data:
        return data
    return {"version": 0, "screenId": data.get("screenId"),  # old store_auth_state() format
            "loungeIdToken": data.get("lounge_id_token"),
            "refreshToken": data.get("refresh_token"), "expiry": None}


def load_devices() -> tuple[list[Device], int]:
    """The saved TVs, and how many ownerless (pre-accounts) entries were dropped."""
    entries = json.loads(DEVICES_FILE.read_text()) if DEVICES_FILE.exists() else []
    if not DEVICES_FILE.exists() and LEGACY_AUTH.exists():
        log.warning("ignoring %s from before Canopy Accounts: re-pair the TV from the app", LEGACY_AUTH)
    out, dropped = [], 0
    for entry in entries:
        owner = entry.get("owner")
        if not isinstance(owner, str) or not owner:
            dropped += 1
            continue
        custom = entry.get("custom_name")
        d = Device(owner, entry.get("name", "TV"), custom if isinstance(custom, str) and custom else None,
                   entry.get("skip_sponsors") is True)
        video = entry.get("video_id")
        d._video_id = video if isinstance(video, str) and video else None  # what it last reported
        try:
            d.api.load_auth_state(_normalize_auth(entry["auth"]))
            out.append(d)
        except Exception as ex:
            log.warning("skipping unreadable device entry (re-pair needed): %s", ex)
    if dropped:
        log.warning("dropped %d TV(s) paired before Canopy Accounts (no owner): re-pair them from the app",
                    dropped)
    return out, dropped


def check_writable(path: Path):
    """Fail at startup, not at the first pairing, if the data dir isn't writable (the image runs
    as uid 10001: a volume made by an older, root image needs a chown)."""
    probe = path / ".write-test"
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok")
        probe.unlink()
    except OSError as ex:
        log.critical("%s isn't writable by uid %s (%s): refusing to start. Give the volume to this "
                     "user (chown -R 10001:10001) or start from an empty volume.", path, os.getuid(), ex)
        raise RuntimeError(f"{path} isn't writable") from ex


@asynccontextmanager
async def lifespan(_):
    if canopy is None:
        log.critical("CANOPY_ACCOUNT_KEY is not set: refusing to start. Make a site in the Account "
                     "Manager's Sites tab and set its key as CANOPY_ACCOUNT_KEY.")
        raise RuntimeError("CANOPY_ACCOUNT_KEY is not set")
    log.info("Canopy Accounts at %s", canopy.base)
    if live.relay:
        log.info("Live Activity pushes for %s via %s", live.bundle_id, live.relay.base)
    else:
        log.info("CANOPY_APNS_KEY is not set: Live Activity pushes are off (installs are still stored)")
    if ISBTV:
        log.info("skip sponsors on: iSponsorBlockTV config at %s, %d hidden person(s)", ISBTV.path,
                 len(ISBTV.hidden))
    else:
        log.info("ISPONSORBLOCKTV_CONFIG is not set: skip sponsors is off")
    check_writable(DATA)
    live.load()
    load_settings()
    load_skip_tvs()
    loaded, dropped = load_devices()
    for d in loaded:
        devices[(d.owner, d.id)] = d
    if dropped:
        save_devices()  # rewrite without the ownerless entries
    render_isbtv()  # also drops TVs of people added to SKIP_HIDDEN_PERSON_IDS since the last run
    for d in devices.values():
        await d.start()
    yield
    for d in devices.values():
        await d.stop()
    await live.close()
    await titles.close()
    await shorts_check.close()
    await canopy.close()


app = FastAPI(lifespan=lifespan)


class ApiError(HTTPException):
    """An HTTPException that also says why, as a machine-readable `reason`."""

    def __init__(self, status: int, detail: str, reason: str, headers: dict | None = None,
                 extra: dict | None = None):
        super().__init__(status, detail, headers)
        self.reason = reason
        self.extra = extra or {}  # more fields for the JSON body


@app.exception_handler(ApiError)
async def api_error(_: Request, ex: ApiError):
    return JSONResponse({"detail": ex.detail, "reason": ex.reason, **ex.extra}, ex.status_code, headers=ex.headers)


async def require_person(request: Request) -> dict:
    """The signed-in Canopy person calling, from `Authorization: Bearer <token>`. Fails closed."""
    signed_out = ApiError(401, "Sign in with your Canopy Account.", "signed_out", {"WWW-Authenticate": "Bearer"})
    token = canopy_account.read_token(request.headers.get("authorization"))
    if not token:
        raise signed_out
    if canopy is None:  # only if started without the lifespan check
        raise ApiError(503, "Canopy Accounts isn't set up on this server.", "account_unreachable")
    try:
        answer = await canopy.who_is(token)
    except canopy_account.Unreachable:
        raise ApiError(503, "Canopy Accounts could not be reached. Try again in a minute.",
                       "account_unreachable")
    person = answer["person"]
    if answer["unverified"] or (person and person.get("emailVerified") is False):
        raise ApiError(403, "Confirm your email with Canopy Accounts first.", "email_unverified")
    if not person:
        raise signed_out
    return person


def get(owner: str, device_id: str, need_video=False) -> Device:
    d = devices.get((owner, device_id))
    if not d:
        raise HTTPException(404, "unknown device")
    if not d.api.connected():
        raise HTTPException(503, f"{d.display_name} not connected (is YouTube open on it?)")
    if need_video and not d.video_id:
        raise HTTPException(409, "no video playing")
    return d


class Pair(BaseModel):
    code: str


@app.get("/devices")
async def list_devices(person: dict = Depends(require_person)):
    return [d.info() for d in devices.values() if d.owner == person["id"]]


@app.post("/pair")
async def pair(body: Pair, person: dict = Depends(require_person)):
    owner = person["id"]
    d = Device(owner)
    await d.api.__aenter__()
    if not await d.api.pair(body.code.replace(" ", "")):
        await d.api.close()
        raise HTTPException(400, "pairing failed")
    d.name = d.api.screen_name or "TV"
    key = (owner, d.id)
    # Checked after pairing (only then is the TV known), so re-pairing a TV at the limit works.
    # No await between this check and the insert, so concurrent pairs can't overshoot.
    if key not in devices and sum(x.owner == owner for x in devices.values()) >= MAX_DEVICES:
        await d.api.close()
        raise ApiError(409, f"You can pair up to {MAX_DEVICES} TVs. Remove one first.", "too_many_devices")
    old = devices.get(key)  # re-pairing the same TV replaces this person's entry
    only = skip_tvs.get(key)  # or their Sponsor Block only entry for it, which this converts
    devices[key] = d
    if old:
        d.custom_name = old.custom_name  # but keeps their name for it
        d.skip_sponsors = old.skip_sponsors  # and their skip choice
        await old.stop()
    else:
        d.skip_sponsors = skip_allowed(owner)  # on by default for a new TV; turning it off is deliberate
    if only:
        d.custom_name = d.custom_name or only.get("custom_name")
        skip_tvs.pop(key)
        try:
            save_skip_tvs()
        except Exception:
            log.exception("couldn't save %s after converting a TV; it stays listed there", SKIP_TVS_FILE)
    d.task = asyncio.create_task(d._loop())
    save_devices()  # also renders the config, with the entry gone and the Device in
    return d.info()


def require_skip_allowed(person: dict):
    if not skip_allowed(person["id"]):
        raise ApiError(403, "Skipping sponsors isn't available for this account.", "skip_not_allowed")


def skip_tv_mutation(change, render: bool):
    """Apply `change()` to skip_tvs and save it; if saving fails, put it back. The config follows
    (`render`) only when the set of TVs changed: a rename never rewrites it."""
    before = {k: dict(v) for k, v in skip_tvs.items()}
    try:
        change()
        save_skip_tvs()
    except BaseException:
        skip_tvs.clear()
        skip_tvs.update(before)
        raise
    if render:
        render_isbtv()


@app.get("/skip-tvs")
async def list_skip_tvs(person: dict = Depends(require_person)):
    require_skip_allowed(person)
    return [skip_tv_info(e) for e in skip_tvs.values() if e["owner"] == person["id"]]


@app.post("/skip-tvs")
async def add_skip_tv(body: Pair, person: dict = Depends(require_person)):
    require_skip_allowed(person)
    owner = person["id"]
    # Only far enough to learn the screen id and name: pyytlounge's pair() is one POST to
    # /pairing/get_screen. No connect(), so no remote or Lounge session is left behind.
    api = LoungeApi(REMOTE_NAME, None, owner)
    await api.__aenter__()
    screen_id = name = None
    try:
        ok = await api.pair(body.code.replace(" ", ""))
        if ok:
            screen_id, name = api.auth.screen_id, api.screen_name or "TV"
    except Exception as ex:
        log.warning("skip-only pairing failed: %s", ex)
        ok = False
    finally:
        await api.close()
    if not ok or not screen_id:
        raise HTTPException(400, "pairing failed")
    if (owner, screen_id) in devices:
        raise ApiError(409, "That TV is already paired. Turn on skipping sponsors for it instead.",
                       "already_paired", extra={"id": screen_id, "device_id": screen_id})
    key = (owner, screen_id)
    if key in skip_tvs:  # pairing it again just finds it, with the name they gave it
        return skip_tv_info(skip_tvs[key])
    # No await between this check and the insert, so concurrent adds can't overshoot.
    limit = ISBTV.limit_for(owner)
    if sum(e["owner"] == owner for e in skip_tvs.values()) >= limit:
        raise ApiError(409, f"You can add up to {limit} Sponsor Block only TV{'s' if limit != 1 else ''}. Remove one first.",
                       "too_many_devices")
    skip_tv_mutation(lambda: skip_tvs.__setitem__(key, {"owner": owner, "screen_id": screen_id, "name": name}),
                     render=True)
    return skip_tv_info(skip_tvs[key])


class SkipTvPatch(BaseModel):
    """name: null or "" goes back to the TV's own name."""
    name: str | None = None

    @model_validator(mode="after")
    def _some(self):
        if not self.model_fields_set:
            raise ValueError("send name")
        return self


@app.patch("/skip-tvs/{tv_id}")
async def patch_skip_tv(tv_id: str, body: SkipTvPatch, person: dict = Depends(require_person)):
    require_skip_allowed(person)
    e = skip_tvs.get((person["id"], tv_id))
    if not e:
        raise HTTPException(404, "unknown device")
    name = None if body.name in (None, "") else body.name.strip()
    if name is not None and not 1 <= len(name) <= MAX_NAME:
        raise HTTPException(400, f"name must be 1 to {MAX_NAME} characters (or empty to use the TV's own name)")

    def rename():
        if name is None:
            e.pop("custom_name", None)
        else:
            e["custom_name"] = name
    skip_tv_mutation(rename, render=False)  # the config uses isbtv.label(), not names
    return skip_tv_info(skip_tvs[(person["id"], tv_id)])


@app.delete("/skip-tvs/{tv_id}")
async def remove_skip_tv(tv_id: str, person: dict = Depends(require_person)):
    require_skip_allowed(person)
    key = (person["id"], tv_id)
    if key not in skip_tvs:
        raise HTTPException(404, "unknown device")
    skip_tv_mutation(lambda: skip_tvs.pop(key), render=True)
    return {"removed": tv_id}


class DevicePatch(BaseModel):
    """At least one of the two. name: null or "" goes back to the TV's own name."""
    name: str | None = None
    skip_sponsors: StrictBool | None = None  # true or false; null is refused below

    @model_validator(mode="after")
    def _some(self):
        if not self.model_fields_set:
            raise ValueError("send name, skip_sponsors or both")
        if "skip_sponsors" in self.model_fields_set and self.skip_sponsors is None:
            raise ValueError("skip_sponsors must be true or false")
        return self


@app.patch("/devices/{device_id}")
async def patch_device(device_id: str, body: DevicePatch, person: dict = Depends(require_person)):
    d = devices.get((person["id"], device_id))
    if not d:
        raise HTTPException(404, "unknown device")
    sent = body.model_fields_set
    # everything is checked before anything changes, so a refused PATCH changes nothing
    if "skip_sponsors" in sent and not skip_allowed(person["id"]):
        raise ApiError(403, "Skipping sponsors isn't available for this account.", "skip_not_allowed")
    if "name" in sent:
        name = None if body.name in (None, "") else body.name.strip()
        if name is not None and not 1 <= len(name) <= MAX_NAME:
            raise HTTPException(400, f"name must be 1 to {MAX_NAME} characters (or empty to use the TV's own name)")
        d.custom_name = name
    if "skip_sponsors" in sent:
        d.skip_sponsors = body.skip_sponsors
    save_devices()
    if "name" in sent:
        d._changed()
    return d.info()


@app.delete("/devices/{device_id}")
async def remove(device_id: str, person: dict = Depends(require_person)):
    d = devices.pop((person["id"], device_id), None)
    if not d:
        raise HTTPException(404, "unknown device")
    state = activity_state(d)
    await d.stop()
    save_devices()
    live.removed(person["id"], device_id, state)
    return {"removed": device_id}


@app.post("/devices/{device_id}/speed/{speed}")
async def set_speed(device_id: str, speed: float, person: dict = Depends(require_person)):
    if speed not in SPEEDS:
        raise HTTPException(400, f"speed must be one of {sorted(SPEEDS)}")
    d = get(person["id"], device_id)
    # The sender's setting (d is theirs). Off: only the speed changes; no caption command, and
    # want_captions stays as the last control (the toggle, or the slider while it was on) left it.
    # captions_always: auto_captions is off (they're exclusive), so speed doesn't touch captions.
    auto = person_settings(person["id"])["auto_captions"]
    await d.set_speed(speed)
    if auto:
        if d.video_id:
            await d.set_captions(speed > 1)
        else:
            d.want_captions = speed > 1  # applied when the next video starts
    return d.info()


@app.post("/devices/{device_id}/captions/{mode}")
async def set_captions(device_id: str, mode: str, person: dict = Depends(require_person)):
    if mode not in ("on", "off"):
        raise HTTPException(400, "mode must be on or off")
    d = get(person["id"], device_id, need_video=True)
    await d.set_captions(mode == "on")
    if d.captions != (mode == "on"):
        hint = f" (does this video have '{CAPTION_LANG}' captions?)" if mode == "on" else ""
        # not 502: Cloudflare replaces 502 bodies with its own page, hiding the detail
        raise HTTPException(409, f"{d.display_name} didn't turn captions {mode}{hint}")
    return d.info()


@app.post("/devices/{device_id}/playback/{action}")
async def set_playback(device_id: str, action: str, person: dict = Depends(require_person)):
    if action not in ("play", "pause"):
        raise HTTPException(400, "action must be play or pause")
    d = get(person["id"], device_id, need_video=True)
    await d.set_playing(action == "play")
    return d.info()


class SettingsPatch(BaseModel):
    auto_captions: StrictBool | None = None  # true or false; null is refused below
    captions_always: StrictBool | None = None

    @model_validator(mode="after")
    def _some(self):
        if not self.model_fields_set:
            raise ValueError("send auto_captions or captions_always")
        for k in self.model_fields_set:
            if getattr(self, k) is None:
                raise ValueError(f"{k} must be true or false")
        if self.auto_captions and self.captions_always:
            raise ValueError("auto_captions and captions_always can't both be on")
        return self


@app.get("/me/settings")
async def get_settings(person: dict = Depends(require_person)):
    return person_settings(person["id"])


@app.patch("/me/settings")
async def patch_settings(body: SettingsPatch, person: dict = Depends(require_person)):
    pid = person["id"]
    new = {**person_settings(pid), **{k: getattr(body, k) for k in body.model_fields_set}}
    # Exclusive: whichever one this PATCH turns on turns the other off.
    if body.captions_always:
        new["auto_captions"] = False
    elif body.auto_captions:
        new["captions_always"] = False
    changed = {k: v for k, v in new.items() if v != DEFAULT_SETTINGS[k]}
    if changed != settings.get(pid, {}):
        old = settings.get(pid)
        if changed:
            settings[pid] = changed
        else:
            settings.pop(pid, None)
        try:
            save_settings()
        except BaseException:
            if old is None:
                settings.pop(pid, None)
            else:
                settings[pid] = old
            raise
    return person_settings(pid)


class ActivityBody(BaseModel):
    token: str
    device_id: str


class InstallBody(BaseModel):
    """All optional: an absent field is left as is, null clears it."""
    environment: str | None = None
    push_to_start_token: str | None = None
    activity: ActivityBody | None = None


def _install_id(install_id: str) -> str:
    if not live_push.UUID_RE.match(install_id):
        raise HTTPException(400, "install_id must be a UUID")
    return install_id.lower()


@app.put("/installs/{install_id}")
async def put_install(install_id: str, body: InstallBody, person: dict = Depends(require_person)):
    install_id = _install_id(install_id)
    owner = person["id"]
    changes = {k: getattr(body, k) for k in body.model_fields_set}
    if changes.get("environment") is not None and changes["environment"] not in live_push.ENVIRONMENTS:
        raise HTTPException(400, "environment must be sandbox or production")
    if changes.get("push_to_start_token") is not None:
        if not live_push.valid_token(changes["push_to_start_token"]):
            raise HTTPException(400, "push_to_start_token must be hex, up to 200 characters")
        changes["push_to_start_token"] = changes["push_to_start_token"].lower()
    if changes.get("activity") is not None:
        a = changes["activity"]
        if not live_push.valid_token(a.token):
            raise HTTPException(400, "activity.token must be hex, up to 200 characters")
        if (owner, a.device_id) not in devices:
            raise HTTPException(404, "unknown device")
        changes["activity"] = {"token": a.token.lower(), "device_id": a.device_id}
    live.put(install_id, owner, changes)
    return {"ok": True}


@app.delete("/installs/{install_id}")
async def delete_install(install_id: str, person: dict = Depends(require_person)):
    if not live.delete(_install_id(install_id), person["id"]):
        raise HTTPException(404, "unknown install")
    return {"ok": True}
