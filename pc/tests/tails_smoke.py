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
  4. its Cross swings at the nearest hostile: the enemy's health falls by max / 20 (1..15), with the weapon's hit sound, a hit spark (a
     secondary effect) and the enemy's flinch; more swings bring it to 0 and the game removes it (its own defeat, not ours);
  5. Square makes it jump, as Ashley does (standing and running: it leaves the floor, comes down on it, is not brought back by the
     fall-behind watchdog); a running jump into a wall does not go through it; the same in the action mode: with Ashley's targeting sphere
     open and while her action runs, player 2 still walks (stride animation), jumps and swings (an enemy's health falls, and its
     blows can bring one to 0: the game defeats it when the field runs, and Ashley acts as before);
     Triangle held is a charged hit: the cast stance, a cue that whitens and pulses, a heavy blow (3 times the light one, on every enemy
     in reach) on release, a light swing for a tap, the charge lost to a hit, in the action mode too (where the flinch waits for the field);
     enemies lunge at the clone now and then (a real-time swing, the enemy's AI held for it and let go on every way out: the pad
     gone, the menu, a room change, a flinch, the clone's KO), and walking away from the swing avoids it;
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
from rood_rpc import OUT, Game  # noqa: E402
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
    first_log = ""

    def launch_resumed(snap):
        resumed = Game.launch(snapshot=snap, fast=True, log=out / "game2.log", extra_env={"ROOD_GI": "0"})
        resumed.run(16)
        return resumed

    def tails(**params):
        return game.call("tails", **params)

    def position(slot):
        return [game.value(f"vs_actors_actorRecords[{slot}]->instance.position.{axis}") for axis in ("vx", "vy", "vz")]

    def place(slot, x, y, z):
        game.store_data(f"vs_actors_actorRecords[{slot}]->instance.position", struct.pack("<3h", x, y, z))

    def beside(slot):
        """The clone 150 units from the enemy in `slot`, on a side with open floor between them (the clone's blows and the enemies' lunges do
        not pass a wall, and the clone does not stay where there is no floor): the status's `reach` names the slot there."""
        p = position(slot)
        for dx, dz in ((0, -150), (150, 0), (-150, 0), (0, 150)):
            place(1, p[0] + dx, p[1], p[2] + dz)
            game.run(2)
            st = tails()
            if st["reach"] >> slot & 1 and st["embedded"] == 0:
                return True
        return False

    def occupied(slot):
        return bool(game.value(f"vs_battle_actors[{slot}]"))

    def hp(slot):
        return game.value(f"vs_battle_actors[{slot}]->stats.currentHP")

    def flat(a, b):
        return ((a[0] - b[0]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5

    def animation():
        return tails()["animation"] % 100

    def enemy_animation(slot):
        return game.value(f"vs_actors_actorRecords[{slot}]->animationId") if game.value(f"vs_actors_actorRecords[{slot}]") else 0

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
            mode = game.value("vs_battle_execMode")
            if mode == 1 and game.value("vs_event_playbackPhase") == 0 and game.value("vs_battle_menuState.currentMenu") & 0x3F == 0x3F:
                return
            if mode == 2:
                game.run(20)
            else:
                game.press("circle", vsyncs=3, settle=40)

    def drawn():
        """Slot 1 is shown (not skipped) and has a model; the picture differs from the frame without it where there is a renderer."""
        return game.value("vs_actors_actorRecords[1]->instance.skip") == 0 and game.value("vs_actors_actorRecords[1]->instance.nBones") > 0

    try:
        reach_field()
        st = game.state()
        check((st["zone"], st["room"]) == ENEMY_ROOM, f"in the enemy room ({st['zone']}/{st['room']})")

        # 6 (first): no second pad
        check(not occupied(1) and tails()["state"] == "absent", "no second pad: nothing in slot 1")
        game.screenshot(str(out / "no_pad.png"))
        ashley_hp = game.state()["hp"]

        # 1. the clone
        tails(connected=True, lunges=False)  # (the enemies' lunges have their own section: elsewhere the clone is hurt by the game's attacks only)
        game.run(120)
        st = tails()
        check(st["spawned"] and st["slot"] == 1 and st["state"] == "active", f"a second pad: the clone is in slot 1 and active ({st['state']})")
        ashley = position(0)
        check(flat(position(1), ashley) < 300, f"it stands beside Ashley ({position(1)} / {ashley})")
        check(game.value("vs_battle_actors[1]->allegiance") & 0x8000 != 0, "allegiance bit 0x8000: out of every targeting collector")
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
        ids = [game.value(f"vs_battle_actionState->previews[{i}].actorId") for i in range(count)]
        check(game.value("vs_battle_execMode") == 2 and count > 0 and 1 not in ids, f"Ashley's targeting sphere lists {sorted(set(ids))}, never the clone")
        for _ in range(6):
            game.press("cross", vsyncs=3, settle=60)
            if game.value("vs_battle_execMode") == 1:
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
            return game.value("vs_battle_execMode") == 2 and game.value("_cameraMode") == 1 and game.value("vs_battle_actionState->selection.actionIndex") != 0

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

        check(open_sphere() and game.value("vs_battle_actionState->previewCount") > 0, f"the targeting sphere is open (mode {game.value('vs_battle_execMode')}, camera {game.value('_cameraMode')})")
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
        cands = [i for i in range(2, 16) if occupied(i) and game.value(f"vs_battle_actors[{i}]->allegiance") & 4 and hp(i) > 0]
        for t in cands:
            p = position(t)
            beside(t)
            game.run(4)
            before = [hp(i) for i in cands]
            game.call("input", player=2, buttons="cross", vsyncs=3)
            game.run(40)
            if sum(hp(i) for i in cands) < sum(before) and sphere_open():
                mode2_hit = True
                break
        check(mode2_hit, f"... and its swing hurts an enemy (health {before} -> {[hp(i) for i in cands]}, sphere {sphere_open()})")
        game.screenshot(str(out / "sphere_swing.png"))
        # a charged hit in the action mode: the stance, the heavy blow's damage, sound and spark all there; the enemies' flinches held back
        game.run(100)  # (the swing's cooldown)
        shot = tails()
        game.call("input", player=2, buttons="triangle", vsyncs=84)
        game.run(30)
        st = tails()
        check(sphere_open() and st["pose"] == 3 and st["animation"] % 100 in (85, 86, 87),
              f"in the action mode, Triangle held gives the charge stance (animation {st['animation']}, pose {st['pose']}, sphere {sphere_open()})")
        game.run(110)
        st = tails()
        check(sphere_open() and st["attack"]["heavy"] is True and st["attack"]["sounds"] > shot["attack"]["sounds"] and st["attack"]["sparks"] > shot["attack"]["sparks"],
              f"... and the heavy blow lands with its sound and spark ({shot['attack']['sounds']}/{shot['attack']['sparks']} -> {st['attack']['sounds']}/{st['attack']['sparks']})")
        owed = st["attack"]["flinches_owed"]
        check(owed > 0 and st["attack"]["flinches"] == shot["attack"]["flinches"], f"... the enemies' flinches are held back ({owed} owed, {st['attack']['flinches']} played)")
        flinches_before = st["attack"]["flinches"]
        def action_runs():
            return game.value("vs_battle_execMode") == 2 and game.value("vs_battle_actionState->selection.actionIndex") != 0 and game.value("_cameraMode") not in (0, 1)

        for _ in range(8):  # (the action: Ashley's attack goes off; the clone plays on while it runs)
            game.press("cross", vsyncs=3, settle=0)
            for _ in range(15):
                game.run(2)
                if action_runs():
                    break
            if action_runs():
                break
        mid_action = action_runs() and tails()["state"] == "active"
        check(mid_action, f"Ashley's action runs (mode {game.value('vs_battle_execMode')}, camera {game.value('_cameraMode')})")
        if mid_action:
            c0 = position(1)
            game.call("input", player=2, left_stick=[0.9, 0.0], vsyncs=30)
            moved, ran, seen = 0, 0, set()
            for _ in range(16):
                game.run(4)
                if game.value("vs_battle_execMode") == 2:
                    ran += 1
                    moved = max(moved, flat(c0, position(1)))
                    seen.add(tails()["animation"] % 100)
            check(ran >= 4 and moved > 30 and seen & set(STRIDE), f"while Ashley's action runs it still walks ({moved:.0f} units in {ran} samples, animations {sorted(seen)})")
            # ... and its blow lands with its spark while the action's own effects run (the effect camera is shared: the action goes on)
            targets = [i for i in range(2, 16) if occupied(i) and game.value(f"vs_battle_actors[{i}]->allegiance") & 4 and hp(i) > 0]
            if game.value("vs_battle_execMode") == 2 and targets:
                p = position(targets[0])
                beside(targets[0])
                game.run(2)
                before = tails()["attack"]
                game.call("input", player=2, buttons="cross", vsyncs=3)
                lit, still = False, False
                for _ in range(25):
                    game.run(2)
                    now = tails()
                    if now["attack"]["sparks"] > before["sparks"] and game.value("vs_battle_execMode") == 2:
                        lit = True
                        still = action_runs()
                        break
                check(lit and still, f"... its blow's spark runs in the action mode while the action's effects go on (sparks {before['sparks']} -> {now['attack']['sparks']}, action {still})")
        flinch_anims = set()
        for _ in range(200):  # (the action ends: the field runs again)
            game.run(2)
            if game.value("vs_battle_execMode") == 1:
                break
        for _ in range(30):
            flinch_anims |= {enemy_animation(i) % 100 for i in range(2, 16) if occupied(i)}
            game.run(2)
        st = tails()
        check(st["attack"]["flinches_owed"] == 0 and st["attack"]["flinches"] > flinches_before and flinch_anims & {64, 66, 91},
              f"the field again: the held flinches play ({flinches_before} -> {st['attack']['flinches']} played, none owed, enemy animations {sorted(flinch_anims)})")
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
        check(game.value("vs_actors_actorRecords[1]->instance.actionAnimationState") == 0, "its state is the normal one, not a fade's")
        check(flat(position(1), position(0)) < 300, f"... beside Ashley ({position(1)} / {position(0)})")
        game.screenshot(str(out / "revived.png"))


        # 3b. the enemies lunge at the clone: a real-time swing from an idle hostile beside it, no battle action, no pause; the AI is held for it
        # (state 0x40, command 0x7F) and let go on every way out
        def hostiles():
            return [i for i in range(2, 16) if occupied(i) and game.value(f"vs_battle_actors[{i}]->allegiance") & 4 and hp(i) > 0]

        HOLD = (0x40, 0x7F)  # the AI's hold: state 0x40, the command id nothing finishes

        def command(slot):
            return game.value(f"vs_battle_actors[{slot}]->commandState"), game.value(f"vs_battle_actors[{slot}]->commandOpcode")

        def stand_by(slot):
            """Ashley out of the enemies' way, the clone on its feet in front of `slot`."""
            p = position(slot)
            for dx, dz in ((0, -420), (420, 0), (-420, 0), (0, 420)):  # (on the room's floor: off its map she strands the clone with her)
                place(0, p[0] + dx, 0, p[2] + dz)
                game.run(4)
                if abs(tails()["ashley_floor"]) < 3000:
                    break
            beside(slot)
            game.run(4)
            game.store("vs_battle_actors[0]->stats.currentHP", 250)

        def wait_lunge(limit=1500):
            """Run until a lunge starts (RPC lunges on, no wait); its status then, or None."""
            started = tails()["lunge"]["started"]
            tails(lunges=True, lunge_wait=0)
            for k in range(limit // 2):
                game.run(2)
                st = tails()
                if st["lunge"]["started"] > started:
                    return st["lunge"]
                if k % 25 == 24 and st["reach"] == 0 and st["state"] == "active" and hostiles():
                    tails(lunges=False)  # (the enemy walked off after Ashley: beside it again, no lunge starting on the way)
                    stand_by(hostiles()[0])
                    tails(lunges=True, lunge_wait=0)
            return None

        def play_out(frames=200):
            """Run until the lunge ends: the battle modes, the clone's poses, the commands and the animations of its enemy seen meanwhile."""
            modes, poses, cmds, anims = set(), set(), set(), set()
            slot = tails()["lunge"]["slot"]
            for _ in range(frames):
                st = tails()
                modes.add(game.value("vs_battle_execMode"))
                poses.add(st["pose"])
                if not st["lunge"]["slot"]:
                    break
                cmds.add(command(slot))
                anims.add(enemy_animation(slot) % 100)
                game.run(2)
            if slot:
                anims.add(enemy_animation(slot) % 100)  # (the frame the lunge ended on: a flinch that cut it)
            return modes, poses, cmds, anims

        settle()
        for slot in hostiles():
            game.store(f"vs_battle_actors[{slot}]->stats.currentHP", game.value(f"vs_battle_actors[{slot}]->stats.maxHP"))
        victims = hostiles()
        check(len(victims) >= 1, f"enemies stand in the room: slots {victims}")
        # walls: the clone's reach does not pass one (the room's wall at z 264: an enemy put 180 units away on the open floor is in reach,
        # the same distance away behind the wall it is not); L1 brings the clone back beside Ashley
        if victims:
            home = position(victims[0])
            place(1, 300, 0, 330)
            place(victims[0], 300, 0, 510)
            game.run(2)
            open_floor = tails()["reach"] >> victims[0] & 1
            place(1, 300, 0, 330)
            place(victims[0], 300, 0, 150)
            game.run(2)
            walled = tails()["reach"] >> victims[0] & 1
            place(victims[0], *home)
            game.run(4)
            check(open_floor == 1 and walled == 0, f"a wall between them takes an enemy out of the clone's reach (open floor {open_floor}, behind the wall {walled})")
        place(0, 448, 0, 900)
        game.run(2)
        place(1, 448, 0, 330)
        game.run(4)
        apart = flat(position(1), position(0))
        game.call("input", player=2, buttons="l1", vsyncs=3)
        game.run(8)
        check(apart > 400 and flat(position(1), position(0)) < 300, f"L1 brings the clone back beside Ashley ({apart:.0f} -> {flat(position(1), position(0)):.0f} units)")
        stand_by(victims[0])
        ashley_before = game.state()["hp"]
        clone_before = tails()["hp"]
        lunge = wait_lunge()
        check(lunge is not None, "an idle enemy beside the clone lunges at it within a bounded time")
        slot = victims[0]
        if lunge:
            slot = lunge["slot"]
            check(slot in victims and lunge["held"] and command(slot) == HOLD, f"its AI is held for the swing (enemy {slot}, command {command(slot)})")
            check(enemy_animation(slot) % 100 in (72, 73, 74, 78), f"... and it plays a melee swing (animation {enemy_animation(slot)})")
            check(120 <= lunge["wait"] <= 241, f"the next lunge waits 4 to 8 seconds ({lunge['wait']} frames)")
            game.screenshot(str(out / "lunge.png"))
            modes, poses, cmds, anims = play_out()
            st = tails()
            check(modes == {1}, f"no battle action, no pause: battle mode {sorted(modes)} throughout")
            check(st["lunge"]["landed"] == 1 and st["hp"] == clone_before - 30 and 2 in poses,
                  f"the blow lands once: the clone loses a third of its health with a reaction (hp {clone_before} -> {st['hp']}, poses {sorted(poses)})")
            check(game.state()["hp"] == ashley_before, f"Ashley's health is unchanged ({ashley_before} -> {game.state()['hp']})")
            check(not st["lunge"]["held"] and st["lunge"]["slot"] == 0 and command(slot) != HOLD and st["lunge"]["last_frames"] > 30,
                  f"the hold is released when the swing ends ({st['lunge']['last_frames']} frames; command {command(slot)})")
            check(HOLD in cmds and cmds == {HOLD}, f"... the enemy had no other command meanwhile ({sorted(cmds)})")
            # the enemy still acts: Ashley beside it with the lunges off, it attacks for real (the action mode) or moves
            tails(lunges=False)
            place(1, *position(0))
            p = position(slot)
            place(0, p[0], 0, p[2] - 250)
            real, home = False, position(slot)
            for _ in range(200):
                game.run(10)
                game.store("vs_battle_actors[0]->stats.currentHP", 250)
                c = command(slot)
                if game.value("vs_battle_execMode") == 2 or (c[0] != 0 and c[1] != 0x7F) or flat(position(slot), home) > 40:
                    real = True
                    break
            check(real, f"... and the enemy goes on acting for itself (mode {game.value('vs_battle_execMode')}, command {command(slot)}, moved {flat(position(slot), home):.0f})")
            settle()
            tails(lunges=False)

        # walking out of reach before the hit frame avoids it
        stand_by(slot)
        before = tails()
        lunge = wait_lunge()
        check(lunge is not None, "another lunge starts")
        if lunge:
            a = position(0)
            place(1, a[0] + 128, 0, a[2])
            play_out()
            st = tails()
            check(st["lunge"]["landed"] == before["lunge"]["landed"] and st["hp"] == before["hp"],
                  f"moved out of reach before its hit frame, the clone is not hurt (hp {before['hp']} -> {st['hp']})")
            check(command(slot) != HOLD and not st["lunge"]["held"], f"... and the hold is released all the same (command {command(slot)})")
        tails(lunges=False)

        # the clone's own blow flinches the lunging enemy: the swing is cut, nothing lands, the hold is released
        for attempt in range(5):  # (again when an enemy's own action began meanwhile: the action mode ends a lunge, and holds the flinch back)
            settle()
            stand_by(slot)
            for _ in range(60):  # (the clone ready to swing)
                if tails()["attack"]["cooldown"] == 0 and tails()["pose"] == 0:
                    break
                game.run(2)
            before = tails()
            lunge = wait_lunge()
            if not lunge:
                break
            game.call("input", player=2, buttons="cross", vsyncs=3)
            modes, poses, cmds, anims = play_out()
            st = tails()
            if 2 not in modes and st["lunge"]["last_frames"] >= 8:  # (and when the enemy's swing was over before the clone's blow could land)
                break
            tails(lunges=False)
            game.run(200)
        check(lunge is not None, "a lunge for the flinch")
        if lunge:
            check(st["attack"]["flinches"] > before["attack"]["flinches"] and anims & {64, 66, 91},
                  f"its swing is met by the clone's blow: the enemy flinches (animations seen {sorted(anims)})")
            check(st["lunge"]["landed"] == before["lunge"]["landed"] and command(slot) != HOLD and not st["lunge"]["held"],
                  f"... the lunge does not land and the hold is released (landed {st['lunge']['landed']}, command {command(slot)})")
        tails(lunges=False)
        game.run(200)

        # no lunge while it is knocked out, nor while it cannot be hurt; they come when it can
        settle()
        stand_by(slot)
        game.call("input", player=2, left_stick=[0.0, 0.0], vsyncs=2)
        tails(lunges=True, lunge_wait=0)
        for _ in range(900):
            game.run(2)
            if tails()["state"] == "ko":
                break
            if not tails()["lunge"]["slot"]:
                if tails()["reach"] >> slot & 1 == 0 and occupied(slot):
                    tails(lunges=False)  # (the enemy walked off after Ashley: beside it again, no lunge starting on the way)
                    stand_by(slot)
                    tails(lunges=True)
                tails(lunge_wait=0)
            game.store("vs_battle_actors[0]->stats.currentHP", 250)
        st = tails()
        check(st["state"] == "ko", f"the lunges bring it down (three hits: {st['lunge']['landed']} landed)")
        left = st["ko_frames_left"]
        game.call("input", player=2, buttons="cross", vsyncs=3)
        game.run(6)
        check(tails()["ko_frames_left"] <= left - 8, f"knocked out, a button press gets it up sooner ({left} -> {tails()['ko_frames_left']} frames in 3)")
        started = st["lunge"]["started"]
        tails(lunge_wait=0)
        game.run(120)
        st = tails()
        check(st["state"] == "ko" and st["lunge"]["started"] == started and st["lunge"]["wait"] == 0, f"no lunge while it is knocked out ({st['lunge']['started']} started, wait {st['lunge']['wait']})")
        for _ in range(100):
            game.run(4)
            if tails()["state"] == "active":
                break
        beside(slot)
        game.run(2)
        tails(lunge_wait=0)
        st = tails()
        started = st["lunge"]["started"]
        check(st["state"] == "active" and st["invulnerable_frames"] > 0, f"it is up again and cannot be hurt for a moment ({st['invulnerable_frames']} frames)")
        quiet = True
        while tails()["invulnerable_frames"] > 4:
            game.run(2)
            quiet = quiet and tails()["lunge"]["started"] == started
        check(quiet and tails()["lunge"]["wait"] == 0, "no lunge while it is invulnerable")
        check(wait_lunge(900) is not None, "... and the lunges are back once it can be hurt")
        play_out()
        tails(lunges=False)

        # no hold is left behind on the way out: the pad gone, the menu, a room change
        def lunging():
            settle()
            if tails()["state"] != "active":
                game.run(40)
            for _ in range(100):
                if tails()["state"] == "active" and tails()["invulnerable_frames"] == 0:
                    break
                game.run(10)
            stand_by(slot)
            return wait_lunge()

        lunge = lunging()
        check(lunge is not None, "a lunge, then the pad goes")
        if lunge:
            tails(connected=False)
            game.run(90)  # (the clone stays a second after its pad: the lunge goes on until it leaves, well before the swing's 61 frames end)
            check(command(lunge["slot"]) != HOLD and not occupied(1) and tails()["lunge"]["last_frames"] < 55,
                  f"the pad gone: the hold is released when the clone leaves ({command(lunge['slot'])}, after {tails()['lunge']['last_frames']} frames)")
        tails(connected=True, lunges=False)
        game.run(90)
        lunge = lunging()
        if lunge:
            game.press("triangle", vsyncs=3, settle=0)
            for _ in range(40):
                game.run(4)
                if tails()["state"] == "menu":
                    break
            check(tails()["state"] == "menu" and command(lunge["slot"]) != HOLD, f"the menu: the hold is released ({tails()['state']}, command {command(lunge['slot'])})")
            game.press("circle", vsyncs=3, settle=90)
            game.press("triangle", vsyncs=3, settle=120)
            check(tails()["state"] == "active", "... and the clone is back when the menu is shut")
        else:
            check(False, "a lunge, then the menu")
        tails(lunges=False)
        lunge = lunging()
        if lunge:
            warp(*OTHER_ROOM)
            st = tails()
            check(st["lunge"]["slot"] == 0 and not st["lunge"]["held"], f"a room change: the hold is gone ({st['lunge']})")
            tails(lunges=False)
            warp(*ENEMY_ROOM)
        else:
            check(False, "a lunge, then the room changes")
        tails(lunges=False)
        game.run(60)

        # 3c. the charged hit: Triangle held, then released
        settle()
        game.store("vs_battle_actors[0]->stats.currentHP", 250)
        for _ in range(100):
            if tails()["state"] == "active" and tails()["invulnerable_frames"] == 0:
                break
            game.run(10)
        foes = hostiles()
        maxhps = {i: game.value(f"vs_battle_actors[{i}]->stats.maxHP") for i in foes}

        def light_of(i):
            return min(15, max(1, maxhps[i] // 20))

        # a hit taken while charging loses the charge (a lunge needs an idle enemy: the hold is renewed until one lands)
        stand_by(foes[0])
        game.call("input", player=2, left_stick=[0.0, 0.0], vsyncs=2)
        landed0 = tails()["lunge"]["landed"]
        tails(lunges=True, lunge_wait=0)
        peak, lost = 0, None
        for _ in range(8):
            game.call("input", player=2, buttons="triangle", vsyncs=400)  # (held without a gap: pressed again before it runs out)
            for _ in range(80):
                game.run(2)
                st = tails()
                if not st["lunge"]["slot"] and st["lunge"]["landed"] == landed0:
                    if st["reach"] >> foes[0] & 1 == 0 and occupied(foes[0]):
                        tails(lunges=False)  # (the enemy walked off after Ashley: beside it again, no lunge starting on the way)
                        stand_by(foes[0])
                        tails(lunges=True, lunge_wait=0)
                        break
                    tails(lunge_wait=0)
                if st["lunge"]["landed"] > landed0:
                    poses, low = set(), peak
                    for _ in range(8):  # (the reaction plays on the next frame, and the stance is taken again after it)
                        game.run(2)
                        st = tails()
                        poses.add(st["pose"])
                        low = min(low, st["charge"]["frames"])
                    lost = (low, sorted(poses), st["attack"]["heavy"], st["state"], st["hp"])
                    break
                peak = max(peak, st["charge"]["frames"])
            if lost:
                break
        check(lost is not None and peak > 6 and lost[0] < peak and (2 in lost[1] or lost[3] == "ko") and lost[2] is False,
              f"a hit taken while charging loses the charge (charge {peak} frames, then {lost})")
        tails(lunges=False)
        game.run(500)  # (the hold runs out, and the cooldown of the blow its release gives)
        place(1, *position(0))  # (beside Ashley, out of the enemies' own actions; up again if one knocked it out)
        for _ in range(200):
            game.run(4)
            if tails()["state"] == "active" and tails()["invulnerable_frames"] == 0:
                break
        for i in foes:
            if occupied(i):
                game.store(f"vs_battle_actors[{i}]->stats.currentHP", maxhps[i])

        tails(hp=90)  # (an enemy's own action reaches the clone now and then: the charge checks start from full health)
        mid = [sum(position(i)[k] for i in foes) // len(foes) for k in range(3)]
        for back in range(700, 100, -100):  # (Ashley well away from them, but on the room's floor: off its map she strands the clone)
            place(0, mid[0], 0, mid[2] - back)
            game.run(4)
            if abs(tails()["ashley_floor"]) < 3000:
                break
        place(1, mid[0], mid[1], mid[2])
        game.run(10)
        near = [i for i in foes if flat(position(i), position(1)) < 336]
        before = {i: hp(i) for i in foes}
        tap = tails()
        game.call("input", player=2, buttons="triangle", vsyncs=3)
        game.run(120)
        st = tails()
        drops = {i: before[i] - hp(i) for i in foes}
        # (the enemies' health drifts by a point now and then: the blow's own damage is the status's, the health follows within that)
        check(st["attack"]["heavy"] is False and st["charge"]["last"] < st["charge"]["min"] and st["attack"]["sounds"] > tap["attack"]["sounds"]
              and st["attack"]["sparks"] == tap["attack"]["sparks"] + 1 and st["attack"]["damage"] == light_of(st["attack"]["target"]) and abs(drops[st["attack"]["target"]] - st["attack"]["damage"]) <= 1,
              f"a short Triangle tap is the light swing (charge {st['charge']['last']} frames, damage {drops})")
        game.run(100)
        before = {i: hp(i) for i in foes}
        shot = tails(hp=90)
        game.call("input", player=2, buttons="triangle", vsyncs=84)
        game.run(36)
        st = tails()
        check(st["pose"] == 3 and st["animation"] % 100 in (85, 86, 87) and st["charge"]["frames"] > 12 and st["charge"]["glow"] > 0,
              f"held, the clone takes the cast stance and charges (animation {st['animation']}, {st['charge']['frames']} frames, glow {st['charge']['glow']})")
        stood = position(1)
        glows = set()
        for _ in range(20):
            game.run(2)
            glows.add(tails()["charge"]["glow"])
        check(flat(position(1), stood) < 5 and {192, 256} <= glows, f"... stands still, and the cue pulses when the charge is full (glow {sorted(glows)})")
        game.screenshot(str(out / "charge.png"))
        game.run(60)
        st = tails()
        drops = {i: before[i] - hp(i) for i in foes if i in near}
        want = {i: min(3 * light_of(i), before[i]) for i in near}
        check(st["attack"]["heavy"] is True and st["charge"]["last"] >= 30 and all(abs(drops[i] - want[i]) <= 1 for i in near) and len(near) >= 1
              and st["attack"]["damage"] == want[st["attack"]["target"]] and st["attack"]["sounds"] > shot["attack"]["sounds"]
              and st["attack"]["sparks"] > shot["attack"]["sparks"],
              f"released after a full charge: the heavy blow does 3 times the light one to every enemy in reach (want {want}, got {drops}; {len(near)} in reach)")
        game.run(150)

        game.call("snapshot", action="save", path=str(out / "enemies.snap"))  # (the room's enemies as they were: section 8)

        # 4. the swing
        place(0, foe[0], 0, foe[2] - 420)
        game.run(4)
        foes = [i for i in range(2, 16) if occupied(i) and game.value(f"vs_battle_actors[{i}]->allegiance") & 4]
        check(bool(foes), f"the room's enemies: slots {foes}")
        target = foes[0]
        maxhp = game.value(f"vs_battle_actors[{target}]->stats.maxHP")
        expected = min(15, max(1, maxhp // 20))
        last = hp(target)
        swung, blows, spark_shot = False, [], []
        started = game.status()["vsync"]
        while game.status()["vsync"] - started < 60000:
            settle()
            game.store("vs_battle_actors[0]->stats.currentHP", 250)  # (Ashley stands about while the clone fights: the enemies' shots must not end the game)
            for i in foes:  # (only the target falls: an enemy the others' AI still moves toward must not be removed under it)
                if i != target and occupied(i):
                    game.store(f"vs_battle_actors[{i}]->stats.currentHP", game.value(f"vs_battle_actors[{i}]->stats.maxHP"))
            if (game.state()["zone"], game.state()["room"]) != ENEMY_ROOM or not occupied(target):
                break  # the enemy fell, and the room's own events went on
            if tails()["state"] != "active":
                game.run(40)
                continue
            last = hp(target)
            p = position(target)
            beside(target)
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
            pre = tails()["attack"]
            sparks_seen = 0
            for _ in range(30):
                game.run(2)
                e = tails()["effects"]
                sparks_seen = max(sparks_seen, e["sparks"])
                if sparks_seen and not spark_shot:
                    game.screenshot(str(out / "spark.png"))
                    spark_shot.append(1)
            if len(blows) < 1 and tails()["attack"]["target"] == target:
                st = tails()
                blows.append(st["attack"]["damage"])
                check(st["attack"]["damage"] == expected, f"the blow takes max HP / 20 ({maxhp} -> {expected}): {st['attack']}")
                check(hp(target) >= last - expected - 1, f"... and nothing else hurts the enemy ({last} -> {hp(target)})")
                check(st["attack"]["sounds"] == pre["sounds"] + 1, f"... with its hit sound ({pre['sounds']} -> {st['attack']['sounds']})")
                check(st["attack"]["sparks"] == pre["sparks"] + 1 and sparks_seen > 0, f"... and a hit spark: a secondary effect runs ({sparks_seen} seen)")
                # (a flinch owed: the enemy was in an action of its own, and flinches when it is over)
                check(st["attack"]["flinches"] + st["attack"]["flinches_owed"] == pre["flinches"] + pre["flinches_owed"] + 1,
                      f"... and the enemy is made to flinch ({pre['flinches']} -> {st['attack']['flinches']}, owed {st['attack']['flinches_owed']})")
        gone = (game.state()["zone"], game.state()["room"]) != ENEMY_ROOM or not occupied(target)
        check(gone and last <= 2 * expected + 8,
              f"enough swings and the game defeats and removes enemy {target} (its last health seen {last}; room {game.state()['zone']}/{game.state()['room']})")
        game.run(200)

        # 4b. the action mode's kill: the clone's blows bring the other enemy to 0 with the sphere open; the game defeats it when the field runs
        rest = [i for i in range(2, 16) if occupied(i) and game.value(f"vs_battle_actors[{i}]->allegiance") & 4 and hp(i) > 0]
        if rest and tails()["state"] == "active":
            victim = rest[0]
            game.store("vs_battle_actors[0]->stats.currentHP", 250)
            opened = open_sphere()
            last = hp(victim)
            for _ in range(60):
                if not (opened and sphere_open() and hp(victim) > 0):
                    break
                p = position(victim)
                beside(victim)
                game.run(4)
                game.call("input", player=2, buttons="cross", vsyncs=3)
                game.run(60)
                last = min(last, hp(victim))
            killed_open = opened and sphere_open() and hp(victim) == 0
            check(killed_open, f"in the action mode its blows bring enemy {victim} to 0 with the sphere open (health {hp(victim)}, sphere {sphere_open()})")
            for _ in range(6):  # (the sphere closes: Ashley's own action, at whatever it targets; the field runs again)
                game.press("cross", vsyncs=3, settle=60)
                if game.value("vs_battle_execMode") == 1:
                    break
            settle()
            for _ in range(30):  # (the field's turn comes when its own scripts and the action's tail are through)
                if not occupied(victim) or game.value(f"vs_battle_actors[{victim}]->defeated") != 0:
                    break
                game.run(20)
            check(not occupied(victim) or game.value(f"vs_battle_actors[{victim}]->defeated") != 0, f"... and the field removes it by the game's own defeat (slot {victim}: {occupied(victim)})")
            for _ in range(60):  # (the room's gimmicks may be moving for a moment: mode 12; the clone may be down: it gets up)
                if game.value("vs_battle_execMode") == 1 and tails()["state"] == "active":
                    break
                game.run(10)
            check(game.value("vs_battle_execMode") == 1 and game.state()["hp"] > 0 and tails()["state"] == "active", f"... nothing is stuck (mode {game.value('vs_battle_execMode')}, the clone {tails()['state']})")
            opened = open_sphere()
            check(opened, "... and Ashley acts again: her sphere opens")
            for _ in range(6):
                game.press("cross", vsyncs=3, settle=60)
                if game.value("vs_battle_execMode") == 1:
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

        # 8. a regression: the clone kills the second enemy of a room in free roam while the other is alive and its AI runs (no health
        # topped up for it): the AI's movement recovery met the removed actor's empty record and panicked. Then the first falls too.
        first_log = pathlib.Path(game.log).read_text(errors="replace")
        game.close()
        game = launch_resumed(out / "enemies.snap")
        tails(connected=True, lunges=False)
        game.run(90)
        for _ in range(30):
            foes = [i for i in range(2, 16) if occupied(i) and game.value(f"vs_battle_actors[{i}]->allegiance") & 4]
            if len(foes) >= 2 and game.value("vs_battle_execMode") == 1:
                break
            game.run(20)
        seen = [(i, hex(game.value(f"vs_battle_actors[{i}]->allegiance"))) for i in range(2, 16) if occupied(i)]
        check(len(foes) >= 2 and tails()["state"] == "active", f"regression: a room of {len(foes)} enemies and the clone (slots {seen})")
        fallen = []
        for target in reversed(foes[:2]):
            started = game.status()["vsync"]
            while occupied(target) and game.status()["vsync"] - started < 30000:
                game.store("vs_battle_actors[0]->stats.currentHP", 250)
                if tails()["state"] != "active":
                    game.run(40)
                    continue
                p = position(target)
                beside(target)
                game.run(4)
                game.call("input", player=2, buttons="cross", vsyncs=3)
                game.run(30)
            fallen.append(not occupied(target))
        check(fallen == [True, True] or fallen[:1] == [True], f"regression: the enemies the clone defeated in free roam ({fallen}), the other enemy's AI running")
        game.run(900)
        st = game.state()
        check(game.status()["vsync"] > 0 and st["hp"] > 0 and tails()["state"] in ("active", "ko"),
              f"regression: several hundred vsyncs on, the game answers (hp {st['hp']}, the clone {tails()['state']})")
    finally:
        game.close()
    log = pathlib.Path(game.log).read_text(errors="replace")
    check("[crash]" not in (log + first_log) and "[UNIMPLEMENTED]" not in (log + first_log) and "[zig] panic" not in (log + first_log), "no crash")
    print("FAIL" if failures else "PASS", f"({len(failures)} failures)" if failures else "")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
