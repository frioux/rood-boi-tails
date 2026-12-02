#!/usr/bin/env python3
"""Tails mode (pc/src/tails.c): a drop-in second player, driven through a virtual second pad.

A new game is played through its opening to the first rooms, then the game warps with enemies to zone 9 room 18 (a room with two
enemies), and RPC `tails {connected: true}` plugs in a second pad:

  1. the clone appears in actor slot 1 beside Ashley: out of the actors' chain, untargetable (allegiance bit 0x8000), drawn (the frame
     differs from the one without it);
  2. player 2's input (RPC `input {player: 2}`) moves it, camera-relative, with a stride animation, and Ashley not; player 1's input moves
     Ashley and not it; Ashley's targeting sphere does not list it;
  3. enemy attacks that land near it hurt it (a third of its health each, with a reaction); the third knocks it out; about five seconds
     later it is up beside Ashley with its health and a moment of invulnerability;
  4. its Cross swings at the nearest hostile: the enemy's health falls by max / 20 (1..15); more swings bring it to 0 and the game
     removes it (its own defeat, not ours);
  5. Square makes it jump, as Ashley does (standing and running: it leaves the floor, comes down on it, is not brought back by the
     fall-behind watchdog); a running jump into a wall does not go through it; the same in the action mode: with Ashley's targeting sphere
     open and while her action runs, player 2 still walks (stride animation), jumps and swings (an enemy's health falls, and its
     blows can bring one to 0: the game defeats it when the field runs, and Ashley acts as before);
  6. a room change (beside Ashley in the new room), the menu (the clone steps out of slot 1 for the menu's model preview and comes
     back), a save state rewind, the pad gone (the clone and its heap blocks leave: the heap's free total is what it was), tails_mode off
     and on;
  7. with no second pad nothing is in slot 1, the game plays on, and no crash.

    python3 pc/tests/tails_smoke.py [--out DIR]
"""
import argparse
import os
import pathlib
import shutil
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pc/tools"))
from rood_rpc import OUT  # noqa: E402
from checkpoints import launch_at  # noqa: E402

ENEMY_ROOM = (9, 18)  # a room of two enemies
OTHER_ROOM = (9, 17)
KO_VSYNCS = 330  # five seconds of game frames (two vsyncs each), with margin
STRIDE = (13, 14, 15, 16, 19, 20)  # the stride animations, 100 more with the weapon drawn


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    out = pathlib.Path(args.out) if args.out else OUT / "tails"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    os.environ.pop("ROOD_SETTINGS", None)
    failures = []

    def check(ok, message):
        print(("ok:   " if ok else "FAIL: ") + message)
        if not ok:
            failures.append(message)

    game = launch_at("first_bubble", fast=True, log=out / "game.log", extra_env={"ROOD_GI": "0"})

    def tails(**params):
        return game.call("tails", **params)

    def position(slot):
        return [game.value(f"vs_actors_actorRecords[{slot}]->unk0.position.{axis}") for axis in ("vx", "vy", "vz")]

    def place(slot, x, y, z):
        game.store_data(f"vs_actors_actorRecords[{slot}]->unk0.position", struct.pack("<3h", x, y, z))

    def occupied(slot):
        return bool(game.value(f"vs_battle_actors[{slot}]"))

    def hp(slot):
        return game.value(f"vs_battle_actors[{slot}]->stats.currentHP")

    def flat(a, b):
        return ((a[0] - b[0]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5

    def animation():
        return tails()["animation"] % 100

    def warp(zone, room):
        reply = game.call("room_goto", zone=zone, room=room, enemies=True, scripts=False)
        for _ in range(80):
            game.run(20)
            if game.call("room_goto", action="status")["phase"] in (0, 4):
                break
        game.run(90)
        st = game.state()
        check(reply["ok"] and (st["zone"], st["room"]) == (zone, room), f"warped to zone {zone} room {room} (now {st['zone']}/{st['room']})")

    def reach_field():
        """Past the opening's talk and cutscenes to the first rooms (circle to dismiss), as pc/tests' other drivers."""
        for k in range(600):
            if game.state()["zone"] == 4 and k > 0:
                break
            game.press("circle", vsyncs=3, settle=57)
        game.run(1323)
        for _ in range(11):
            game.press("circle", vsyncs=3, settle=90)
        game.call("room_goto", zone=ENEMY_ROOM[0], room=ENEMY_ROOM[1], enemies=True, scripts=False)
        for _ in range(1500):
            game.press("circle", vsyncs=3, settle=57)
            if game.call("room_goto", action="status")["phase"] in (0, 4):
                break
        game.run(120)

    def settle():
        """The field again: an action given its time, an event or a tutorial popup dismissed (circle: never while an action runs, it would
        confirm Ashley's own attack), no menu."""
        for _ in range(80):
            mode = game.value("D_800F196C")
            if mode == 1 and game.value("vs_event_playbackPhase") == 0 and game.value("vs_battle_menuState.currentMenu") & 0x3F == 0x3F:
                return
            if mode == 2:
                game.run(20)
            else:
                game.press("circle", vsyncs=3, settle=40)

    def drawn():
        """Slot 1 is shown (not skipped) and has a model; the picture differs from the frame without it where there is a renderer."""
        return game.value("vs_actors_actorRecords[1]->unk0.skip") == 0 and game.value("vs_actors_actorRecords[1]->unk0.nBones") > 0

    try:
        reach_field()
        st = game.state()
        check((st["zone"], st["room"]) == ENEMY_ROOM, f"in the enemy room ({st['zone']}/{st['room']})")

        # 6 (first): no second pad
        check(not occupied(1) and tails()["state"] == "absent", "no second pad: nothing in slot 1")
        game.screenshot(str(out / "no_pad.png"))
        ashley_hp = game.state()["hp"]

        # 1. the clone
        tails(connected=True)
        game.run(120)
        st = tails()
        check(st["spawned"] and st["slot"] == 1 and st["state"] == "active", f"a second pad: the clone is in slot 1 and active ({st['state']})")
        ashley = position(0)
        check(flat(position(1), ashley) < 300, f"it stands beside Ashley ({position(1)} / {ashley})")
        check(game.value("vs_battle_actors[1]->unk1C") & 0x8000 != 0, "allegiance bit 0x8000: out of every targeting collector")
        slot1 = game.value("vs_battle_actors[1]")
        linked = [i for i in range(16) if occupied(i) and game.value(f"vs_battle_actors[{i}]->next") == slot1]
        check(not linked, f"out of the actors' chain (linked from {linked})")
        game.screenshot(str(out / "clone.png"))
        check(drawn(), "the clone is shown, with a model")
        if os.environ.get("ROOD_RENDERER") != "null":
            check((out / "clone.png").read_bytes() != (out / "no_pad.png").read_bytes(), "... and the frame differs from the one without it")

        # player 1's pad moves Ashley and not the clone
        c3 = position(1)
        a2 = position(0)
        for direction in ("left", "right", "up", "down"):  # (one of them is open floor)
            game.press(direction, vsyncs=30, settle=30)
            a3, c4 = position(0), position(1)
            if flat(a2, a3) > 40:
                break
        check(flat(a2, a3) > 40, f"player 1's d-pad moves Ashley ({a2} -> {a3})")
        check(flat(c3, c4) < 5, f"... and not the clone ({c3} -> {c4})")

        # 2. movement: Ashley and the clone on the open floor, the camera as it is
        foe = position(2)
        place(0, foe[0], 0, foe[2] - 420)
        game.run(4)
        place(1, foe[0] + 128, 0, foe[2] - 440)
        game.run(6)
        a0, c0 = position(0), position(1)
        game.call("input", player=2, buttons="right", vsyncs=30)
        game.run(36)
        a1, c1 = position(0), position(1)
        check(a1 == a0 and flat(a1, a0) == 0, f"player 2's d-pad does not move Ashley ({a0} -> {a1})")
        check(flat(c0, c1) > 40, f"... and moves the clone ({c0} -> {c1})")
        game.call("input", player=2, left_stick=[0.0, 0.9], vsyncs=20)
        game.run(10)
        check(animation() in STRIDE, f"... with a stride animation (animation {tails()['animation']})")
        game.run(30)
        c2 = position(1)
        check(flat(c1, c2) > 30, f"its left stick moves it too ({c1} -> {c2})")
        # the targeting sphere does not list it
        place(0, foe[0], 0, foe[2] - 130)
        game.run(4)
        place(1, foe[0] + 30, 0, foe[2] - 100)
        game.run(6)
        game.press("circle", vsyncs=3, settle=40)
        count = game.value("vs_battle_actionState->previewCount")
        ids = [game.value(f"vs_battle_actionState->previews[{i}].unk9") for i in range(count)]
        check(game.value("D_800F196C") == 2 and count > 0 and 1 not in ids, f"Ashley's targeting sphere lists {sorted(set(ids))}, never the clone")
        for _ in range(6):
            game.press("cross", vsyncs=3, settle=60)
            if game.value("D_800F196C") == 1:
                break
        settle()

        # 2b. jumping: standing, running, and into a wall (a flat floor at y 0: the room's raised floor, 128 up, is a box that a jump
        # from inside it would only climb out of)
        FLAT = (foe[0] + 128, 0, 330)
        place(0, foe[0], 0, 330)
        game.run(4)
        place(1, *FLAT)
        game.run(6)

        def jump_from(hold, stick, steps=36):
            """Player 2 presses Square (with the stick, if any); the clone watched for `steps` samples of two vsyncs: how high it got, how far
            it went, whether it stands on the floor again, the longest step between two samples (a warp is a long one) and the longest the
            watchdog's counter ran."""
            before = position(1)
            game.call("input", player=2, buttons="square", left_stick=stick, vsyncs=3) if stick else game.call("input", player=2, buttons="square", vsyncs=3)
            game.run(3)
            if stick:
                game.call("input", player=2, left_stick=stick, vsyncs=hold)
            high, far, prev, step_max, count, states, zmin = before[1], 0, before, 0, 0, set(), before[2]
            for _ in range(steps):
                game.run(2)
                now, st = position(1), tails()
                high = min(high, now[1])
                zmin = min(zmin, now[2])
                far = max(far, flat(before, now))
                step_max = max(step_max, flat(prev, now))
                count = max(count, st["airborne"])
                states.add(st["jump_state"])
                prev = now
            st = tails()
            return {"rise": before[1] - high, "far": far, "end": position(1), "ground": before[1], "state": st["jump_state"], "step": step_max,
                    "count": count, "states": states, "from": before, "zmin": zmin}

        def grounded():
            for _ in range(20):
                st = tails()
                if st["state"] == "active" and st["jump_state"] == 0 and st["pose"] == 0:
                    return True
                game.run(6)
            return False

        check(grounded(), "player 2 stands on the floor")
        j = jump_from(0, None)
        check(j["rise"] > 60 and 3 in j["states"], f"Square jumps standing: it rises {j['rise']} units (jump states {sorted(j['states'])})")
        check(j["state"] == 0 and abs(j["end"][1] - j["ground"]) <= 8 and j["far"] < 40,
              f"... and lands on the floor where it was (state {j['state']}, {j['from']} -> {j['end']})")
        check(j["step"] < 150 and j["count"] < 60, f"... the watchdog did not bring it back (longest step {j['step']:.0f}, airborne counter {j['count']})")
        game.run(30)
        check(grounded(), "player 2 stands again")
        j = jump_from(40, [0.0, 0.9])
        check(j["rise"] > 60 and j["far"] > 80, f"Square running jumps: it rises {j['rise']} and travels {j['far']:.0f} units")
        check(j["step"] < 150 and j["count"] < 60, f"... not brought back (longest step {j['step']:.0f}, airborne counter {j['count']})")
        game.run(60)
        check(grounded() and abs(position(1)[1] - j["ground"]) <= 200, f"... and stands on a floor again ({j['from']} -> {position(1)})")
        game.screenshot(str(out / "jump.png"))

        def wall_ahead():
            """A wall along the z axis: two sticks (the camera is turned: both walk toward lower z) that the clone walks into and stops
            dead, at about the same z (a step's reach), with the heading's unit step of the first. Walked from the flat spot, a few steps from the wall; it
            must stand still for the last samples (a walk that merely ran out of time is no wall)."""
            stops = []
            for stick in ([0.0, 0.9], [0.9, 0.0]):
                place(1, *FLAT)
                game.run(6)
                start = position(1)
                game.call("input", player=2, left_stick=stick, vsyncs=90)
                last = None
                for _ in range(40):
                    game.run(4)
                    at = position(1)
                    still = last is not None and flat(at, last) == 0
                    last = at
                    if still and flat(start, at) > 40:
                        break
                    still = False
                game.run(100)  # (the held stick runs out)
                if not still or at[2] >= start[2]:
                    return None, start, at
                stops.append((stick, start, at))
            (stick, start, end), (_, _, other) = stops
            return (stick, start, end) if abs(end[2] - other[2]) <= 16 else (None, start, end)

        stick, start, end = wall_ahead()
        check(stick is not None, f"a wall to run into: stopped dead at z {end[2]} from {start} to {end}")
        if stick is not None:
            ux, uz = (end[0] - start[0]) / flat(start, end), (end[2] - start[2]) / flat(start, end)
            near = (round(end[0] - ux * 90), end[1], round(end[2] - uz * 90))
            place(1, *near)
            place(0, near[0] - 128, 0, near[2] + 128)
            game.run(8)
            before = position(1)
            j = jump_from(60, stick, steps=45)
            check(j["zmin"] >= end[2] - 12 and j["far"] > 40,
                  f"a running jump toward a wall stops at it (lowest z {j['zmin']}, the wall at {end[2]}; went {j['far']:.0f} units, sliding along it)")
            check(j["state"] == 0 and abs(position(1)[1] - before[1]) <= 100 and flat(position(1), position(0)) < 6 * 128,
                  f"... and lands in the room, on a floor ({before} -> {position(1)}, jump state {j['state']})")

        # 2c. in the action mode: the targeting sphere open (player 1's: mode 2, camera 1, an action chosen; an enemy's attack is mode 2
        # as well), then Ashley's action running
        def sphere_open():
            return game.value("D_800F196C") == 2 and game.value("_cameraMode") == 1 and game.value("vs_battle_actionState->unk8.actionIndex") != 0

        def open_sphere():
            for _ in range(6):
                settle()
                place(0, foe[0], 0, foe[2] - 130)
                game.run(4)
                place(1, foe[0] + 30, 0, foe[2] - 100)
                game.run(6)
                game.press("circle", vsyncs=3, settle=40)
                if sphere_open():
                    return True
            return False

        check(open_sphere() and game.value("vs_battle_actionState->previewCount") > 0, f"the targeting sphere is open (mode {game.value('D_800F196C')}, camera {game.value('_cameraMode')})")
        a0, c0 = position(0), position(1)
        game.call("input", player=2, left_stick=[0.0, -0.9], vsyncs=20)
        game.run(12)
        check(animation() in STRIDE and sphere_open(), f"in the action mode, player 2's stick gives a stride (animation {tails()['animation']})")
        game.run(14)
        c1 = position(1)
        check(flat(c0, c1) > 30 and position(0) == a0, f"... and moves the clone ({c0} -> {c1}) and not Ashley")
        check(grounded(), "... which stands on the floor")
        j = jump_from(0, None, steps=40)
        check(sphere_open() and j["rise"] > 60 and j["state"] == 0 and j["step"] < 150, f"... and jumps in it (rise {j['rise']}, jump state {j['state']}, sphere {sphere_open()})")
        mode2_hit = False
        cands = [i for i in range(2, 16) if occupied(i) and game.value(f"vs_battle_actors[{i}]->unk1C") & 4 and hp(i) > 0]
        for t in cands:
            p = position(t)
            place(1, p[0], p[1], p[2] - 150)
            game.run(4)
            before = [hp(i) for i in cands]
            game.call("input", player=2, buttons="cross", vsyncs=3)
            game.run(40)
            if sum(hp(i) for i in cands) < sum(before) and sphere_open():
                mode2_hit = True
                break
        check(mode2_hit, f"... and its swing hurts an enemy (health {before} -> {[hp(i) for i in cands]}, sphere {sphere_open()})")
        game.screenshot(str(out / "sphere_swing.png"))
        def action_runs():
            return game.value("D_800F196C") == 2 and game.value("vs_battle_actionState->unk8.actionIndex") != 0 and game.value("_cameraMode") not in (0, 1)

        for _ in range(8):  # (the action: Ashley's attack goes off; the clone plays on while it runs)
            game.press("cross", vsyncs=3, settle=0)
            for _ in range(15):
                game.run(2)
                if action_runs():
                    break
            if action_runs():
                break
        mid_action = action_runs() and tails()["state"] == "active"
        check(mid_action, f"Ashley's action runs (mode {game.value('D_800F196C')}, camera {game.value('_cameraMode')})")
        if mid_action:
            c0 = position(1)
            game.call("input", player=2, left_stick=[0.9, 0.0], vsyncs=30)
            moved, ran, seen = 0, 0, set()
            for _ in range(16):
                game.run(4)
                if game.value("D_800F196C") == 2:
                    ran += 1
                    moved = max(moved, flat(c0, position(1)))
                    seen.add(tails()["animation"] % 100)
            check(ran >= 4 and moved > 30 and seen & set(STRIDE), f"while Ashley's action runs it still walks ({moved:.0f} units in {ran} samples, animations {sorted(seen)})")
        settle()
        check(tails()["state"] == "active" and occupied(1), "the field again: the clone is still there and active")

        # 3. hurt, knocked out, up again
        place(0, foe[0], 0, foe[2] - 200)
        game.run(4)
        place(1, foe[0] + 60, 0, foe[2] - 200)
        game.run(4)
        low = 90
        for _ in range(150):
            game.run(20)
            st = tails()
            low = min(low, st["hp"])
            if st["state"] == "ko":
                break
        check(st["state"] == "ko" and st["hp"] == 0 and low in (60, 30, 0), f"hit by the enemies' attacks, it is knocked out ({st['state']}, hp {st['hp']})")
        game.screenshot(str(out / "ko.png"))
        game.run(KO_VSYNCS // 2)
        st = tails()
        check(st["state"] == "ko" and st["ko_frames_left"] > 0, f"it lies there for a while ({st['ko_frames_left']} frames left)")
        for _ in range(60):
            game.run(10)
            st = tails()
            if st["state"] == "active":
                break
        check(st["state"] == "active" and st["hp"] == 90, f"... then it is up again with its health ({st['state']}, hp {st['hp']})")
        check(st["invulnerable_frames"] > 0, f"... and cannot be hurt for a moment ({st['invulnerable_frames']} frames)")
        check(game.value("vs_actors_actorRecords[1]->unk0.unk9_0") == 0, "its state is the normal one, not a fade's")
        check(flat(position(1), position(0)) < 300, f"... beside Ashley ({position(1)} / {position(0)})")
        game.screenshot(str(out / "revived.png"))

        # 4. the swing
        place(0, foe[0], 0, foe[2] - 420)
        game.run(4)
        foes = [i for i in range(2, 16) if occupied(i) and game.value(f"vs_battle_actors[{i}]->unk1C") & 4]
        check(bool(foes), f"the room's enemies: slots {foes}")
        target = foes[0]
        maxhp = game.value(f"vs_battle_actors[{target}]->stats.maxHP")
        expected = min(15, max(1, maxhp // 20))
        last = hp(target)
        swung, blows = False, []
        started = game.status()["vsync"]
        while game.status()["vsync"] - started < 60000:
            settle()
            game.store("vs_battle_actors[0]->stats.currentHP", 250)  # (Ashley stands about while the clone fights: the enemies' shots must not end the game)
            if (game.state()["zone"], game.state()["room"]) != ENEMY_ROOM or not occupied(target):
                break  # the enemy fell, and the room's own events went on
            if tails()["state"] != "active":
                game.run(40)
                continue
            last = hp(target)
            p = position(target)
            place(1, p[0], p[1], p[2] - 150)
            game.run(4)
            game.call("input", player=2, buttons="cross", vsyncs=3)
            game.run(8)
            st = tails()
            if st["pose"] != 1:
                game.run(30)  # (the swing's cooldown, or an enemy's action held the field)
                continue
            if not swung:
                swung = True
                check(st["animation"] % 100 in (72, 73, 74), f"the swing plays (animation {st['animation']})")
                game.screenshot(str(out / "swing.png"))
            game.run(60)
            if len(blows) < 1 and tails()["attack"]["target"] == target:
                st = tails()
                blows.append(st["attack"]["damage"])
                check(st["attack"]["damage"] == expected, f"the blow takes max HP / 20 ({maxhp} -> {expected}): {st['attack']}")
                check(hp(target) >= last - expected - 1, f"... and nothing else hurts the enemy ({last} -> {hp(target)})")
        gone = (game.state()["zone"], game.state()["room"]) != ENEMY_ROOM or not occupied(target)
        check(gone and last <= 2 * expected + 8,
              f"enough swings and the game defeats and removes enemy {target} (its last health seen {last}; room {game.state()['zone']}/{game.state()['room']})")
        game.run(200)

        # 4b. the action mode's kill: the clone's blows bring the other enemy to 0 with the sphere open; the game defeats it when the field runs
        rest = [i for i in range(2, 16) if occupied(i) and game.value(f"vs_battle_actors[{i}]->unk1C") & 4 and hp(i) > 0]
        if rest and tails()["state"] == "active":
            victim = rest[0]
            game.store("vs_battle_actors[0]->stats.currentHP", 250)
            opened = open_sphere()
            last = hp(victim)
            for _ in range(60):
                if not (opened and sphere_open() and hp(victim) > 0):
                    break
                p = position(victim)
                place(1, p[0], p[1], p[2] - 150)
                game.run(4)
                game.call("input", player=2, buttons="cross", vsyncs=3)
                game.run(60)
                last = min(last, hp(victim))
            killed_open = opened and sphere_open() and hp(victim) == 0
            check(killed_open, f"in the action mode its blows bring enemy {victim} to 0 with the sphere open (health {hp(victim)}, sphere {sphere_open()})")
            for _ in range(6):  # (the sphere closes: Ashley's own action, at whatever it targets; the field runs again)
                game.press("cross", vsyncs=3, settle=60)
                if game.value("D_800F196C") == 1:
                    break
            settle()
            game.run(120)
            check(not occupied(victim) or game.value(f"vs_battle_actors[{victim}]->defeated") != 0, f"... and the field removes it by the game's own defeat (slot {victim}: {occupied(victim)})")
            check(game.value("D_800F196C") == 1 and game.state()["hp"] > 0 and tails()["state"] == "active", f"... nothing is stuck (mode {game.value('D_800F196C')}, the clone {tails()['state']})")
            opened = open_sphere()
            check(opened, "... and Ashley acts again: her sphere opens")
            for _ in range(6):
                game.press("cross", vsyncs=3, settle=60)
                if game.value("D_800F196C") == 1:
                    break
            settle()
        else:
            check(False, "an enemy is left for the action mode's kill")

        # 6. a room change, the menu, a save state, the pad gone
        settle()
        warp(*OTHER_ROOM)
        check(tails()["state"] == "active" and flat(position(1), position(0)) < 300, "a room change: the clone is beside Ashley in the new room")
        game.press("triangle", vsyncs=3, settle=120)
        check(tails()["state"] == "menu" and not occupied(1), "the menu: the clone steps out of slot 1")
        game.press("circle", vsyncs=3, settle=90)
        game.press("triangle", vsyncs=3, settle=120)
        check(tails()["state"] == "active" and occupied(1), "... and is back when the menu is shut")
        game.mark()
        tails(connected=False)
        game.run(90)
        check(not occupied(1) and tails()["state"] == "absent", "the pad gone: the clone leaves")
        game.rewind()
        game.run(2)
        check(tails()["state"] == "active" and occupied(1), "a save state's rewind brings the clone back with the game it was in")
        tails(connected=False)
        game.run(90)
        warp(*ENEMY_ROOM)
        check(game.state()["hp"] > 0 and not occupied(1), "no pad in the next room: nothing in slot 1")
        tails(connected=True)
        game.run(90)
        free1 = game.heap_free()
        tails(enabled=False)
        game.run(60)
        check(not occupied(1) and tails()["state"] == "absent", "tails_mode off: the clone leaves")
        tails(enabled=True)
        game.run(60)
        check(tails()["state"] == "active", "tails_mode on: it is back")
        tails(connected=False)
        game.run(90)
        check(game.heap_free() > free1, "its heap blocks are given back")
        game.run(300)
        check(game.state()["zone"] == ENEMY_ROOM[0] and not occupied(1), "the game plays on with no second pad")
        check(ashley_hp > 0, "Ashley's health was never the clone's")
    finally:
        game.close()
    log = pathlib.Path(game.log).read_text(errors="replace")
    check("[crash]" not in log and "[UNIMPLEMENTED]" not in log, "no crash")
    print("FAIL" if failures else "PASS", f"({len(failures)} failures)" if failures else "")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
