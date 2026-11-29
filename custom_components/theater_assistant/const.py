"""Constants for Theater Assistant."""

from __future__ import annotations

DOMAIN = "theater_assistant"

SUBENTRY_DEVICE = "device"
SUBENTRY_ROOM = "room"
SUBENTRY_ACTIVITY = "activity"
OPT_ACTIVITIES = "activities"
OPT_REMOTES = "remotes"

ENTITY_PREFIX = "ta_"

ROLE_SOURCE = "source"
ROLE_SWITCH = "switch"
ROLE_PROCESSOR = "processor"
ROLE_DISPLAY = "display"
ROLES = [ROLE_SOURCE, ROLE_SWITCH, ROLE_PROCESSOR, ROLE_DISPLAY]
# Release order: display first, switches last (spec 6.4).
RELEASE_ORDER = {ROLE_DISPLAY: 0, ROLE_PROCESSOR: 1, ROLE_SOURCE: 2, ROLE_SWITCH: 3}

CONTROLLER_HA = "ha"
CONTROLLER_NONE = "none"
CONTROLLER_SOFABATON = "sofabaton"

ROOM_OFF = "off"
ROOM_STARTING = "starting"
ROOM_ON = "on"
ROOM_DEGRADED = "degraded"
ROOM_STOPPING = "stopping"
ROOM_STATES = [ROOM_OFF, ROOM_STARTING, ROOM_ON, ROOM_DEGRADED, ROOM_STOPPING]

SOURCE_OTHER = "other"
OPTION_OFF = "Off"

EVENT_ROOM_CHANGED = "theater_assistant_room_changed"

OFF_STATES = frozenset({"off", "standby", "unavailable", "unknown", ""})

# Defaults (seconds)
DEFAULT_WARMUP = 20
DEFAULT_RETRY_DELAY = 3
DEFAULT_BUSY_TIMEOUT = 100
DEFAULT_WAKE_DELAY = 0
POLL_INTERVAL = 0.5
RUN_HISTORY = 20
