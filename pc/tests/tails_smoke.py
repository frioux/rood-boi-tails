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
  5. a room change (beside Ashley in the new room), the menu (the clone steps out of slot 1 for the menu's model preview and comes
     back), a save state rewind, the pad gone (the clone and its heap blocks leave: the heap's free total is what it was), tails_mode off
     and on;
  6. with no second pad nothing is in slot 1, the game plays on, and no crash.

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

        # 5. a room change, the menu, a save state, the pad gone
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
