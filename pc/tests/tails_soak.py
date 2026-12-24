#!/usr/bin/env python3
"""Tails mode soak (pc/src/tails.c): two players mash their pads in room after room, and everything that goes wrong is logged.

A new game is played to the field once and saved as a save state (--out/field.snap, made again when the binary changed); every launch
resumes it and plugs in the virtual second pad (RPC `tails {connected: true}`). Then, for each selected room (seeded order): a Room
Browser warp with the room's enemies, and --vsyncs of seeded play by both players at once:

  player 1  walks (long holds: doors are taken), opens the targeting sphere and attacks, opens and shuts the menu, turns the camera;
  player 2  runs with the stick (long holds into walls, edges and doors), jumps, swings, charges heavy blows, mashes everything;
  now and then  the second pad is pulled and plugged back, tails_mode is switched off and on, a save state is marked and rewound
                to, Ashley is left to die (the Game Over screen, then a relaunch).

--no-pad plays the same with no second pad: what it finds is the game's own (or the soak's), not the helper's.

Findings (findings.jsonl, with the room, the seed's step, the game log's resolved stack):
  crash / unimplemented / exit / stall   the game stopped or stopped answering
  invariant   the game runs but the helper is wrong: standing in a solid or off the floor, an enemy's AI still held by a lunge that
              is over, no helper in the open field for seconds, a helper while the pad is gone, heap blocks lost with the helper

    python3 pc/tests/tails_soak.py --budget 10                      ten minutes of rooms with enemies
    python3 pc/tests/tails_soak.py --rooms 9:18,9:17 --vsyncs 6000  these rooms
    python3 pc/tests/tails_soak.py --shard 2/4 --seed 7 --out pc/build/tsoak2

Exit status 0 with no findings.
"""
import argparse
import json
import os
import pathlib
import random
import re
import shutil
import socket
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pc/tools"))
sys.path.insert(0, str(ROOT / "pc/tests"))
from rood_rpc import OUT, Game, RpcError  # noqa: E402
from checkpoints import launch_at  # noqa: E402
from soak import resolve_stacks  # noqa: E402

DIRECTIONS = ["up", "down", "left", "right"]
P2_BUTTONS = ["cross", "circle", "square", "triangle", "r2", "l1"]
ENV = {"ROOD_GI": "0"}
START_ROOM = (9, 18)


class Stop(Exception):
    def __init__(self, kind, detail):
        super().__init__(f"{kind}: {detail}")
        self.kind, self.detail = kind, detail


class Soak:
    def __init__(self, args):
        self.args = args
        self.out = pathlib.Path(args.out).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        self.snap = self.out / "field.snap"
        self.game = None
        self.launches = 0
        self.rng = random.Random(args.seed)
        self.rooms_log = open(self.out / "rooms.jsonl", "a")
        self.findings_log = open(self.out / "findings.jsonl", "a")
        self.findings = []
        self.covered = []
        self.stats = {"doors": 0, "game_overs": 0, "rewinds": 0, "unplugs": 0, "menus": 0, "kos": 0, "blows": 0, "lunges": 0}
        self.trail = []  # the last steps played, for a finding
        self.seen = set()

    # ---- process ----
    def make_snapshot(self):
        """A new game played to the field (as pc/tests/tails_smoke.py reaches it), saved for every launch after."""
        log = self.out / "make.log"
        game = launch_at("first_bubble", fast=True, log=log, extra_env=ENV)
        try:
            for k in range(600):
                if game.state()["zone"] == 4 and k > 0:
                    break
                game.press("circle", vsyncs=3, settle=57)
            game.run(1323)
            for _ in range(11):
                game.press("circle", vsyncs=3, settle=90)
            game.call("room_goto", zone=START_ROOM[0], room=START_ROOM[1], enemies=True, scripts=False)
            for _ in range(1500):
                game.press("circle", vsyncs=3, settle=57)
                if game.call("room_goto", action="status")["phase"] in (0, 4):
                    break
            game.run(120)
            st = game.state()
            if (st["zone"], st["room"]) != START_ROOM:
                raise Stop("setup", f"the new game did not reach the field ({st})")
            game.call("snapshot", action="save", path=str(self.snap))
            rooms = game.call("rooms")["rooms"]
            (self.out / "rooms.json").write_text(json.dumps(rooms))
        finally:
            game.close()

    def launch(self):
        self.close()
        self.launches += 1
        run = self.out / f"run{self.launches:03d}"
        shutil.rmtree(run, ignore_errors=True)
        run.mkdir()
        self.run_dir = run
        self.log = run / "game.log"
        os.environ.pop("ROOD_SETTINGS", None)
        for attempt in range(4):
            if not self.snap.exists():
                self.make_snapshot()
            try:
                self.game = Game.launch(snapshot=str(self.snap), fast=True, log=str(self.log), extra_env=ENV)
                break
            except OSError:  # (the socket was not ready to be connected to: once more)
                if attempt == 3:
                    raise
            except RpcError:
                if attempt or "cannot resume" not in self.log.read_text(errors="replace"):
                    raise
                self.snap.unlink()  # another binary's: made again
        self.game.sock.settimeout(self.args.rpc_timeout)
        self.game.run(16)
        self.connected, self.enabled = not self.args.no_pad, True
        self.call("tails", connected=self.connected)
        self.field_frames = 0
        self.marked = None
        self.run(90)

    def close(self):
        if self.game:
            try:
                self.game.close()
            except Exception:
                pass
            for p in self.game.processes:
                if p.poll() is None:
                    p.kill()
            self.game = None

    def stopped(self, why):
        """The game no longer answers: classify from its log."""
        p = self.game.processes[0]
        try:
            p.wait(timeout=10)
        except Exception:
            return Stop("stall", why)
        text = self.log.read_text(errors="replace")
        if "[exit] clean quit" in text:
            return Stop("quit", "the pad's presses chose Quit")
        stacks = resolve_stacks(text)
        tail = "\n  " + stacks[-1] if stacks else ""
        m = re.search(r"\[UNIMPLEMENTED\] ([^\n]*)", text)
        if m:
            return Stop("unimplemented", m.group(1) + tail)
        m = re.search(r"\[crash\] ([^\n]*)", text)
        if m:
            return Stop("crash", m.group(1) + tail)
        m = re.search(r"panic[^\n]*", text)
        if m:
            return Stop("crash", m.group(0) + tail)
        return Stop("exit", f"status {p.returncode} ({why})" + tail)

    def guard(self, what, fn):
        try:
            return fn()
        except (socket.timeout, TimeoutError):
            raise Stop("stall", f"{what} unanswered for {self.args.rpc_timeout}s")
        except (RpcError, OSError, json.JSONDecodeError) as e:
            if isinstance(e, RpcError) and "timed out" in str(e):
                raise Stop("stall", str(e))
            raise self.stopped(f"{what}: {e}")

    def call(self, method, **params):
        return self.guard(f"RPC {method}", lambda: self.game.call(method, **params))

    def run(self, vsyncs):
        return self.guard(f"{vsyncs}-vsync step", lambda: self.game.run(vsyncs))

    def value(self, path):
        return self.guard(f"value {path}", lambda: self.game.value(path))

    def p1(self, buttons, vsyncs):
        self.call("input", buttons=buttons if isinstance(buttons, list) else [buttons], vsyncs=vsyncs)

    def p2(self, vsyncs, buttons=None, stick=None):
        params = {"player": 2, "vsyncs": vsyncs}
        if buttons:
            params["buttons"] = buttons
        if stick:
            params["left_stick"] = stick
        self.call("input", **params)

    # ---- the play ----
    def warp(self, zone, room):
        for attempt in range(3):
            for _ in range(2):
                self.p1("cross", 3)
                self.run(23)
            reply = self.call("room_goto", zone=zone, room=room, enemies=True, scripts=self.args.scripts)
            if not reply["ok"]:
                return False, reply.get("message", "")
            status = reply
            for _ in range(40):
                self.run(20)
                status = self.call("room_goto", action="status")
                if status["phase"] in (0, 4):
                    break
            if status["phase"] in (0, 4):
                self.run(30)
                st = self.call("state")
                return (st["zone"], st["room"]) == (zone, room), status.get("message", "")
            self.call("room_goto", action="cancel")
            for b in ("triangle", "cross", "cross", "circle", "cross"):
                self.p1(b, 3)
                self.run(33)
            self.run(120)
        return False, status.get("message", "")

    def step_p1(self):
        """One of player 1's moves; returns its name and how long it holds the pad."""
        r, rng = self.rng.random(), self.rng
        if r < 0.20:
            return "wait", rng.randint(20, 120)
        if r < 0.50:  # a walk, often a long one (through a door)
            n = rng.choice([20, 40, 80, 160, 320])
            self.p1(rng.sample(DIRECTIONS, rng.choice([1, 1, 2])), n)
            return "walk", n
        if r < 0.75:  # the targeting sphere and an attack
            self.p1("circle", 3)
            return "circle", rng.randint(8, 40)
        if r < 0.82:
            self.p1("cross", 3)
            return "cross", rng.randint(8, 30)
        if r < 0.87:  # the menu: the helper steps aside
            self.p1("triangle", 3)
            self.stats["menus"] += 1
            return "triangle", rng.randint(10, 150)
        if r < 0.93:
            self.p1(rng.choice(["l1", "r1"]), rng.randint(3, 30))
            return "camera", 12
        if r < 0.97:
            self.p1("square", 3)  # a jump, a chest, a crate
            return "square", rng.randint(8, 40)
        self.p1(rng.choice(["l2", "r2", "start", "select"]), 3)
        return "other", rng.randint(8, 40)

    def step_p2(self, n):
        """Player 2's pad over the same `n` vsyncs."""
        r, rng = self.rng.random(), self.rng
        import math
        angle = rng.random() * 2 * math.pi
        stick = [round(math.cos(angle), 3), round(math.sin(angle), 3)]
        if r < 0.35:  # a run, as long as player 1's move
            self.p2(n, stick=stick)
            return "run"
        if r < 0.50:  # a running jump
            self.p2(n, stick=stick)
            self.p2(3, buttons=["square"], stick=stick)
            return "jump"
        if r < 0.70:
            self.p2(3, buttons=[rng.choice(["cross", "circle"])], stick=stick if rng.random() < 0.5 else None)
            return "swing"
        if r < 0.82:
            self.p2(rng.choice([3, 10, 20, 45, 90]), buttons=["triangle"], stick=stick if rng.random() < 0.3 else None)
            return "charge"
        if r < 0.92:  # everything at once
            self.p2(rng.randint(2, 30), buttons=rng.sample(P2_BUTTONS, rng.randint(2, 4)), stick=stick)
            return "mash"
        return "idle"

    def meddle(self):
        """Now and then: the pad pulled, the setting switched, a save state rewound to."""
        r, rng = self.rng.random(), self.rng
        if self.args.no_pad:
            r = max(r, 0.045)  # (the same moves otherwise)
        if r < 0.03:
            self.connected = not self.connected
            self.call("tails", connected=self.connected)
            self.stats["unplugs"] += 1
            return "pad " + ("in" if self.connected else "out")
        if r < 0.045:
            self.enabled = not self.enabled
            self.call("tails", enabled=self.enabled)
            return "mode " + ("on" if self.enabled else "off")
        if self.args.no_rewind:
            return None
        if r < 0.06 and self.marked is None:
            self.call("snapshot", action="mark")
            self.marked = (self.connected, self.enabled, self.call("state"))
            return "mark"
        if r < 0.08 and self.marked is not None:
            self.call("snapshot", action="rewind")
            self.call("room_goto", action="reset")
            self.connected, self.enabled, _ = self.marked
            self.call("tails", connected=self.connected, enabled=self.enabled)
            self.gone_frames = 0
            self.marked = None
            self.field_frames = 0
            self.stats["rewinds"] += 1
            return "rewind"
        return None

    def invariant(self, room, key, detail):
        if (room["zone"], room["room"], key) in self.seen:
            return
        self.seen.add((room["zone"], room["room"], key))
        self.finding(room, Stop("invariant", f"{key}: {detail}"))

    def check(self, room, ran):
        """What must hold whenever the game is paused between moves."""
        t = self.call("tails")
        field = (self.value("D_800F196C") == 1 and self.value("vs_event_playbackPhase") == 0
                 and self.value("vs_battle_menuState.currentMenu") & 0x3F == 0x3F
                 and self.value("vs_battle_screenTransitionStep") == 0)
        self.field_frames = self.field_frames + ran if field and self.connected and self.enabled else 0
        self.stats["kos"] += t["state"] == "ko" and self.last_state != "ko"
        self.last_state = t["state"]
        self.stats["blows"] = max(self.stats["blows"], 0) + max(0, t["attack"]["sparks"] - self.last_sparks)
        self.last_sparks = t["attack"]["sparks"]
        self.stats["lunges"] += max(0, t["lunge"]["started"] - self.last_lunges)
        self.last_lunges = t["lunge"]["started"]
        if self.field_frames > 400 and not t["spawned"] and not t["foreign_slot1"]:
            self.invariant(room, "no-helper", f"the field for {self.field_frames} vsyncs with the pad in, and no helper ({t['state']})")
        if not self.connected and t["spawned"] and self.gone_frames > 200:
            self.invariant(room, "lingers", "the pad has been gone for seconds and the helper is still here")
        self.gone_frames = self.gone_frames + ran if field and not self.connected else 0
        if "holds" in t and t["holds"] > (1 if t["lunge"]["slot"] else 0):
            self.invariant(room, "stuck-hold", f"an enemy's AI is held with no lunge running ({t['holds']} held, lunge slot {t['lunge']['slot']})")
        if t.get("embedded", 0) > 40:  # (its own watchdog brings it back at 15)
            self.invariant(room, "off-floor", f"the helper stands at {t['position']} where the floor is {t['floor']}, for {t['embedded']} frames")
        return t

    def play(self, room, vsyncs):
        played = 0
        self.last_state, self.last_sparks, self.last_lunges, self.gone_frames = "", 0, 0, 0
        t = self.call("tails")
        self.last_sparks, self.last_lunges = t["attack"]["sparks"], t["lunge"]["started"]
        mortal = self.rng.random() < self.args.mortal
        here = (room["zone"], room["room"])
        while played < vsyncs:
            st = self.call("state")
            if st.get("game_over"):
                self.stats["game_overs"] += 1
                for _ in range(8):  # the Game Over screen, with the helper's leftovers
                    self.p1("circle", 3)
                    self.run(80)
                raise Stop("game_over", "Ashley died")
            now = (st["zone"], st["room"])
            if now != here:
                self.stats["doors"] += 1
                here = now
            if not mortal and st.get("hp", 0) and st["hp"] < st["max_hp"]:
                try:
                    self.game.store("vs_battle_actors[0]->stats.currentHP", st["max_hp"])
                except Exception:
                    pass
            what = self.meddle()
            name, n = self.step_p1()
            name2 = self.step_p2(n)
            self.trail = (self.trail + [f"{played}:{what + ' ' if what else ''}{name}/{name2}/{n}"])[-30:]
            self.run(n)
            played += n
            self.check(room, n)
        # leave it as the next room wants it: the pad in, the mode on, no stale mark
        if not self.args.no_pad and (not self.connected or not self.enabled):
            self.connected = self.enabled = True
            self.call("tails", connected=True, enabled=True)
        self.marked = None

    def record(self, entry):
        self.rooms_log.write(json.dumps(entry) + "\n")
        self.rooms_log.flush()
        self.covered.append(entry)

    def finding(self, room, stop):
        f = {"zone": room["zone"], "room": room["room"], "location": room["location"], "name": room["name"], "kind": stop.kind,
             "detail": stop.detail, "run": str(self.run_dir), "seed": self.args.seed, "trail": self.trail}
        self.findings.append(f)
        self.findings_log.write(json.dumps(f) + "\n")
        self.findings_log.flush()
        print(f"FINDING {stop.kind} in zone {room['zone']} room {room['room']} (MAP{room['location']:03d}): {stop.detail}", flush=True)

    def visit(self, room, retry=False):
        entry = {"zone": room["zone"], "room": room["room"], "location": room["location"], "name": room["name"]}
        ok, message = self.warp(room["zone"], room["room"])
        entry["warped"] = ok
        if not ok and not retry:
            raise Stop("warp", message)
        if not ok:
            entry["outcome"] = f"warp failed: {message}"
            self.record(entry)
            return
        if abs(self.call("tails")["ashley_floor"]) >= 3000:
            # warped to without its script, the room leaves Ashley outside its map: a place the game cannot be in (its code reads
            # her tile's cell, and there is none)
            entry["outcome"] = "skipped: Ashley is outside the room's map"
            self.record(entry)
            return
        try:
            self.play(room, self.args.vsyncs)
            entry["outcome"] = "ok"
            t = self.call("tails")
            entry["helper"], entry["heap_room"] = t["state"], t.get("heap_room")
        finally:
            entry.setdefault("outcome", "stopped")
            self.record(entry)

    def main(self, rooms):
        deadline = time.monotonic() + self.args.budget * 60
        i, retried = 0, -1
        while i < len(rooms):
            if time.monotonic() > deadline:
                print(f"budget reached after {i} of {len(rooms)} rooms", flush=True)
                break
            room = rooms[i]
            try:
                if self.game is None:
                    self.launch()
                print(f"[{i + 1}/{len(rooms)}] zone {room['zone']} room {room['room']} MAP{room['location']:03d}"
                      f" {room['name'] or room['area']}", flush=True)
                self.visit(room, retry=retried == i)
                i += 1
            except Stop as stop:
                if stop.kind == "warp" and retried != i:
                    print(f"warp stuck ({stop.detail}); relaunching", flush=True)
                    retried = i
                    self.close()
                    continue
                if stop.kind not in ("game_over", "warp", "quit"):
                    self.finding(room, stop)
                self.close()
                i += 1
        self.close()
        summary = {"rooms": len(self.covered), "findings": len(self.findings), "launches": self.launches, **self.stats}
        (self.out / "summary.json").write_text(json.dumps(summary, indent=1))
        print(json.dumps(summary), flush=True)
        return 1 if self.findings else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(OUT.parent / "tails_soak"))
    ap.add_argument("--rooms", default="all", help="all, or zone:room,zone:room...")
    ap.add_argument("--vsyncs", type=int, default=3000, help="play per room")
    ap.add_argument("--shard", default="1/1", help="k/n: every n-th room starting at k")
    ap.add_argument("--budget", type=float, default=30, help="minutes")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--mortal", type=float, default=0.1, help="the share of rooms where Ashley is not healed (a Game Over may follow)")
    ap.add_argument("--scripts", action="store_true", help="warp with the rooms' scripts (events play)")
    ap.add_argument("--no-pad", action="store_true", help="the control: the same play with no second pad (the game's own findings)")
    ap.add_argument("--no-rewind", action="store_true", help="no save state marks and rewinds")
    ap.add_argument("--rpc-timeout", type=float, default=120)
    ap.add_argument("--heap-check", action="store_true", help="ROOD_HEAP_CHECK=1: the game stops at the first heap check that fails")
    args = ap.parse_args()
    if args.heap_check:
        ENV["ROOD_HEAP_CHECK"] = "1"
    soak = Soak(args)
    if not soak.snap.exists() or not (soak.out / "rooms.json").exists():
        soak.make_snapshot()
    listed = [r for r in json.loads((soak.out / "rooms.json").read_text()) if r["entries"]]
    if args.rooms == "all":
        rooms = sorted(listed, key=lambda r: (r["zone"], r["room"]))
        random.Random(args.seed).shuffle(rooms)
    else:
        want = [tuple(int(v) for v in w.split(":")) for w in args.rooms.split(",")]
        rooms = [r for w in want for r in listed if (r["zone"], r["room"]) == w]
    k, n = (int(v) for v in args.shard.split("/"))
    rooms = rooms[k - 1::n]
    return soak.main(rooms)


if __name__ == "__main__":
    sys.exit(main())
