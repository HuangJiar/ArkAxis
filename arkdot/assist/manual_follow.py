"""Optional, foreground-only recognition of an explicitly selected manual step."""

import threading
import time
from dataclasses import replace

from arkdot.operators.catalog import canonical
from arkdot.recording.session import Game, InputSampler, button_down
from arkdot.recording.gestures import BattleTake, Options


class ManualGame(Game):
    def __init__(self, io, controls):
        self.h, self.pid = io.h, io.pid
        self.size = self.check_size()
        self.controls = controls

    def active(self):
        return not self.controls.automatic and not self.controls.closed.is_set() and super().active()

    def buttons(self):
        # F7/F9 have different meanings in the recorder. The session owns all
        # function keys. The sampler reads E/Q only over a visible panel.
        return button_down(1), button_down(2), False, False


def matches(take, event, target):
    step = target.step
    if not event.confirmed or event.op != step.kind or event.tile != tuple(step.tile):
        return False
    if step.kind == "deploy" and step.face != event.face:
        return False
    if step.kind in ("skill", "retreat") and not event.selected:
        return False
    if step.kind not in ("deploy", "skill", "retreat"):
        return False
    if not step.name:
        return step.kind != "deploy"
    if step.name.startswith("@"):
        return False
    row = take.row(event, target.base, True, 1, {}).action
    if canonical(row.get("name", "")) != canonical(step.name):
        return False
    return not target.skill or row.get("_skill") == target.skill


class Follower:
    def __init__(self, io, controls, engine, stage, cycle):
        self.sampler = InputSampler(ManualGame(io, controls), threading.Event())
        self.take = BattleTake(engine, Options(stage, cycle, variable=True))
        self.error = ""
        self.last = 0.0

    def poll(self):
        if not self.error:
            try:
                self.sampler.poll(time.monotonic())
            except Exception as exc:
                self.error = str(exc) or type(exc).__name__

    def reset(self):
        self.sampler.listen_panel = False
        self.sampler.drain(self.take)
        self.take.gap()
        self.take.events.clear()

    def observe(self, picture, reading, target):
        """Read the already captured frame. Retain neither a take nor a mouse trace."""
        now = time.monotonic()
        take = self.take
        self.sampler.drain(take)
        if not reading:
            if take.latest and now - take.latest.at > 0.4:
                self.reset()
            return None
        take.feed(replace(reading, at=now), picture)
        self.sampler.listen_panel = bool(take.field and reading.mode.speed == 0.2 and not reading.mode.aiming)
        while take.events:
            event = take.events[0]
            if not event.confirmed and now - event.time <= 0.5:
                break
            take.events.pop(0)
            if matches(take, event, target):
                self.last = time.monotonic()
                return event.mark.read
        return None
