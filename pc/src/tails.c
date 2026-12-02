/* Tails mode, the game side: a drop-in second player, as Tails in Sonic 2. With a second gamepad connected (and the setting tails_mode on,
 * the default), a second character appears next to Ashley: a clone of her, tinted, that player 2 moves freely in real time. The camera
 * keeps following Ashley. Player 2 swings at the nearest hostile in reach on a button (a light attack: no pause, no targeting sphere; the
 * blow has the weapon's hit sound and the hit spark), charges a heavy blow while Triangle is held, jumps on another, can be hurt and knocked
 * out by the enemies' attacks and by the lunges an idle enemy beside it makes now and then, gets back up after a few seconds, and is brought
 * back beside Ashley when it falls behind or the room changes. It plays on in real time while player 1's targeting sphere is open and while
 * an action runs (battle mode 2: the game then freezes every other actor and runs no movement pass; see playable; the flinch of an enemy it
 * hurts waits for the field). It leaves when the pad does.
 * Compiled with the game headers; its statics are game state (save states, rewind: build_boot.py).
 *
 * The clone is an actor in slot 1, the game's own "ally" slot that nothing fills (a script's NPC may: pc_tails_evict). It is made as Ashley
 * is (vs_actors_createActorWithEquipment, INITBTL's vs_actors_spawnAshleyWithEquipment) with her stats copied, then:
 *   - taken out of the actors' chain (_removeActor): the enemies' AI walkers (which only ever perceive Ashley) never see it. Its AI
 *     state stays, as every slot has one, and is freed with the actor;
 *   - kept out of every targeting collector with allegiance bit 0x8000 (the sphere, the enemies' area attacks);
 *   - left with unk27 == 0x80, so the vitals pass, the defeat and loot code ignore it: its HP, KO and revival are here.
 * The enemy AI cannot target it, so the lunges are made here (see "the enemies' lunges"): the AI of the enemy that swings is held (state 0x40
 * with a command id nothing finishes) and let go on every way out; the swing's blow on the clone is ours.
 * Player 1's pad word and analog state are not touched: player 2's input is read here (the second gamepad, the RPC's `input` with
 * "player": 2) and written as the movement request enemies' commands write (func_800B64CC, kind 1: the movement pass of slots other than
 * 0 consumes only that). A jump is Ashley's (vs_actors_beginActorJumpMovement, the game's wind-up, flight and landing); the game gives an
 * actor other than slot 0 no step to promote a running jump and no wall in the air, so those are done here (jump, air_walls). Hooks (ROOD_PC):
 * battle_exec.zig calls pc_tails_update once a logic frame; commit_action.zig and vs_battle_beginPostActionRecovery.zig leave the clone
 * out of their func_8009E5C4 loops (an action's start would reset its animation: pc_tails_actor); vs_battle_applyActionTargetEffects
 * pc_tails_action_applied (an enemy's action landed); vs_actors_queueScriptedActorSpawn pc_tails_evict; vs_actors_runAnimationEvents
 * pc_tails_mute (the animations of the clone, and of the enemy lunging at it, start no action effects: they would apply Ashley's last action
 * again); room_warp.c pc_tails_room_loaded;
 * actor_prepare.c pc_tails_tint; occlusion.c pc_tails_actor (Ashley's kind of subject, not an enemy's); dev_rpc.c the `tails` method
 * (pc_tails_status). The menus build their model preview in slot 1: while one is up the clone steps aside (stash). Its heap block is checked
 * against the game's free list each frame (freed): a game over makes the heap anew. */
#include "game_pointer.h"
#include "psx_types.h"
#include "common.h"
#include "../../pc/src/game/BATTLE/BATTLE.PRG/146C.h"
#include "../../pc/src/game/BATTLE/BATTLE.PRG/2842C.h"
#include "../../pc/src/game/BATTLE/BATTLE.PRG/30DB0.h"
#include "../../pc/src/game/BATTLE/BATTLE.PRG/3A1A0.h"
#include "../../pc/src/game/BATTLE/BATTLE.PRG/58578.h"
#include "../../pc/src/game/BATTLE/BATTLE.PRG/5BF94.h"
#include "../../pc/src/game/SLUS_010.40/main.h"

/* The record's first member is still named by its offset in the headers (pc/names): reached here by offsetof (as studio.c does). */
#define BODY(a) ((vs_actors_ModelInstance*)((char*)(a) + __builtin_offsetof(D_800F4538_t, unk0)))
/* ... as are the actor's allegiance (a one-hot mask: 1 Ashley, 2 ally, 4 hostile, 8 not hostile; bit 0x8000 keeps it from targeting) and its stats record; named once here (the
 * PS1-ties lint counts each use). */
#define ALLEGIANCE(a) ((a)->unk1C)
#define STATS(a) ((a)->unk3C)

extern float sqrtf(float), powf(float, float);
extern long lrintf(float);
extern void* memcpy(void*, const void*, unsigned long);
extern void* memset(void*, int, unsigned long);
extern int snprintf(char*, unsigned long, const char*, ...);

/* project_settings.cpp */
extern int pc_tails_mode; /* the setting tails_mode: the second player appears when a second pad is connected */
extern int pc_analog_dead_zone, pc_analog_pace, pc_analog_curve, pc_analog_min_speed;

/* The second pad: the gamepad (boot_gamepad.c; absent: none), then the RPC's (dev_rpc.c). The input recording's state (input_record.c). */
extern int pc_controller2_connected(void) __attribute__((weak));
extern unsigned pc_controller2_buttons(void) __attribute__((weak));
extern int pc_controller2_left_stick(float out[2]) __attribute__((weak));
extern int pc_rpc_pad2_connected(void) __attribute__((weak));
extern unsigned pc_rpc_buttons_p2(void) __attribute__((weak));
extern int pc_rpc_left_stick_p2(float out[2]) __attribute__((weak));
extern int pc_input_record_state(const char** file, unsigned* end) __attribute__((weak));

extern vs_main_HeapHeader heapA; /* the game heap's free list (main.c) */
extern u_int D_800F196C; /* the battle's mode: 1 free, 2 while an action runs, 3 an event */
extern char vs_event_playbackPhase; /* an event script is running */
extern short vs_event_roomChangeState; /* a script room change is pending */
extern unsigned char* vs_battle_actionState;
extern int D_800F1968; /* nonzero: the game holds the room's movement pass (a reward pause) */
int _removeActor(vs_battle_actor* actor);
int _removeActorAtIndex(u_int index, int arg1);
int ratan2(int, int);
int rsin(int);
int rcos(int);
int vs_actors_anchorPoint(int actor, int part, SVECTOR* out, int mode);
int vs_field_sampleActorSupportHeight(SVECTOR* position, int dx, int dz, int kind);
int vs_actors_isActorActionAnimationBusy(int);
void vs_battle_queueActorStatChangeNumber(int actor, int limb, int value, int flags);
void func_800B64CC(int id, int angle, int speed, int facing); /* battle_motion.c: the movement request, kind 1 */
void func_8009EA14(int actor, SVECTOR* source); /* a hit's reaction animation */
void func_800E4C64(int actor); /* the target's AI waits 30 of its frames before its next cooldown-gated action and remembers its best target again */
void* vs_actors_findActorAnimationHeader(void* actor, int animation, unsigned short** frames);
extern vs_effects_EffectInstance* vs_effects_secondaryInstances; /* the running secondary effects (a list) */
int func_80093B68(int actor, int limb, int value, int flags); /* the damage number */

/* ---- tuning ---- */
#define TAILS_FPS 30 /* a field frame lasts two vsyncs */
#define TAILS_MAX_HP 90
#define TAILS_HITS_TO_KO 3 /* each hit an enemy's action lands in reach takes max HP / this */
#define TAILS_KO_FRAMES (5 * TAILS_FPS)
#define TAILS_INVULNERABLE_FRAMES (2 * TAILS_FPS)
#define TAILS_ATTACK_COOLDOWN (3 * TAILS_FPS / 2)
#define TAILS_HIT_DELAY 8 /* the swing's frame the blow lands on */
#define TAILS_DAMAGE_DIVISOR 20 /* the blow: the target's max HP / this ... */
#define TAILS_DAMAGE_MIN 1
#define TAILS_DAMAGE_MAX 15 /* ... between these */
#define TAILS_REACH 224 /* the swing's reach, units (128 to a tile), plus the target's collision radius */
#define TAILS_WARP_DISTANCE (6 * 128) /* farther from Ashley than this: brought back beside her */
#define TAILS_WARP_HEIGHT 384 /* ... or this far above or below */
#define TAILS_AIRBORNE_FRAMES (3 * TAILS_FPS) /* falling or stuck in the air this long: brought back (a jump takes about 0.7 s, a long fall more) */
#define TAILS_GONE_FRAMES TAILS_FPS /* the pad has been gone this long: it leaves */
#define TAILS_RETRY_FRAMES TAILS_FPS /* after a spawn the game refused */
#define TAILS_STASH_FRAMES (2 * TAILS_FPS) /* the menu is shut but slot 1 is not free yet: waited for this long */
#define TAILS_HIT_GAP TAILS_FPS /* hits landed outside the action mode: not twice within this */
#define TAILS_STICK_DEAD 0.2f
#define TAILS_ATTACK_BUTTON ((1u << 5) | (1u << 6)) /* Circle or Cross */
#define TAILS_WALK_BUTTON (1u << 1) /* R2: walk */
#define TAILS_JUMP_BUTTON (1u << 7) /* Square */
#define TAILS_CHARGE_BUTTON (1u << 4) /* Triangle: hold to charge a heavy blow */
#define TAILS_CHARGE_MIN (2 * TAILS_FPS / 5) /* released sooner than this, a light swing */
#define TAILS_CHARGE_FULL TAILS_FPS /* the charge cue is whole, and pulses */
#define TAILS_HEAVY_COOLDOWN (5 * TAILS_FPS / 2)
#define TAILS_HEAVY_FACTOR 3 /* the heavy blow: this times the light one's damage (and cap), 1.5 times its reach */
#define TAILS_LUNGE_WAIT_MIN (4 * TAILS_FPS) /* between an enemy's lunges at the helper: a random 4 to 8 seconds */
#define TAILS_LUNGE_WAIT_SPAN (4 * TAILS_FPS)
#define TAILS_LUNGE_HIT 32 /* the lunge's frame the blow lands on: the hit frame of the enemies' melee swing (animation op 2, seen at frame 32 of 61) */
#define TAILS_LUNGE_FRAMES (5 * TAILS_FPS) /* a swing that never ends */
#define TAILS_LUNGE_HOLD 0x7F /* the command id (actor->unk9) of the AI's hold: state 0x40 with it is a command nothing finishes (see lunge_begin) */
#define TAILS_SPARK_EFFECT 1 /* the secondary effect a basic attack's hit makes */
#define TAILS_JUMP_SLACK 8 /* a floor this much above its feet, or less, is not a wall for a jump */
/* The tint: the room's light on Ashley's model, times this (per channel, 128 = unchanged): a cool blue. */
#define TAILS_TINT_R 96
#define TAILS_TINT_G 136
#define TAILS_TINT_B 255

static int lunges_on = 1; /* RPC `tails {lunges}`: the enemies' lunges at the helper (a test's switch: off, a section has nothing but the game's own attacks) */

enum { ABSENT, ACTIVE, KO };
enum { POSE_NONE, POSE_SWING, POSE_HURT, POSE_CHARGE };

/* The state, in this unit's statics so that a save state or a rewind brings it back with the actors it names. */
static struct {
    unsigned frame;
    void* actor; /* slot 1's actor when this made it (0: none) */
    void* ashley; /* Ashley's then: a different one is a new game, the actor is gone */
    int state;
    int hidden; /* an event has it out of sight */
    int stashed; /* a menu is up: its model preview is built in slot 1 (see stash) */
    int stash_wait;
    void* stash_rec;
    void* stash_wep[2];
    int gone; /* frames since the pad was last connected */
    int hp;
    int ko_left, invulnerable, cooldown;
    int pose, pose_age; /* a swing or a hit's reaction plays: nothing else moves it */
    int swing_left, swing_target; /* frames to the blow, the slot it was aimed at (-1: the air) */
    int react, react_x, react_y, react_z; /* a hit's reaction waits for the swing in progress, if any */
    int airborne;
    int retry;
    int episode, hit_episode; /* the action modes seen, the one that last hurt it */
    unsigned hit_frame; /* ... and when (0: never) */
    int in_action;
    unsigned buttons; /* last frame's, for the press */
    int last_target, last_damage, last_target_hp;
    int charge, last_charge; /* the frames Triangle has been held in the stance; the last released one's */
    int heavy, last_heavy; /* the swing in progress is a heavy blow; the last blow landed was */
    int trail; /* the swing may have a weapon trail open (a swing cut short must close it: end_trail) */
    unsigned rng; /* the lunges' random numbers (xorshift32: in the state, so a rewind plays the same) */
    int lunge_wait; /* frames until an enemy may lunge at it */
    int lunge_slot; /* the enemy lunging (0: none), the actor it is, its frames, whether the blow has been tried */
    void* lunge_actor;
    int lunge_age;
    int lunges, landed, last_lunge_frames; /* started, and landed, since the clone was made */
    int hit_sounds, sparks, flinches; /* what the clone's blows did, for the report */
    void* owed[16]; /* the enemies whose flinch waits for the field (the actor it was owed to) */
} S = { .gone = TAILS_GONE_FRAMES, .last_target = -1 }; /* no pad until one is seen: nothing here changes without one */

/* ---- the game's records ---- */

static D_800F4538_t* rec(int slot)
{
    D_800F4538_t* a = vs_actors_actorRecords[slot];
    return pc_game_pointer_ok(a, sizeof *a) ? a : NULL;
}
static vs_battle_actor* act(int slot)
{
    vs_battle_actor* a = vs_battle_actors[slot];
    return pc_game_pointer_ok(a, sizeof *a) ? a : NULL;
}
static vs_battle_actor2* stats_of(vs_battle_actor* a)
{
    return a && pc_game_pointer_ok(STATS(a), sizeof *STATS(a)) ? STATS(a) : NULL;
}
/* The helper's record, only while slot 1 holds what this made. */
static D_800F4538_t* mine(void)
{
    return S.actor && act(1) == S.actor ? rec(1) : NULL;
}

/* A lunge's hold on its enemy's AI, let go: only if the enemy is still the actor that was held and the hold is still there (state 0x40 with
 * our command id). Safe in every state (a room's actors are new ones), and the one way a hold ends. */
static void lunge_release(void)
{
    vs_battle_actor* a = S.lunge_slot ? act(S.lunge_slot) : NULL;
    if (a && a == S.lunge_actor && a->unk8 == 0x40 && a->unk9 == TAILS_LUNGE_HOLD)
        a->unk8 = a->unk9 = 0;
    S.lunge_slot = 0;
    S.lunge_actor = NULL;
}
/* The weapon trail of a swing cut short is faded (func_8006C4A4 fades every trail: the animation's own op 15 never comes). */
static void end_trail(void)
{
    if (S.trail)
        func_8006C4A4(1, 0);
    S.trail = 0;
}
static void lunge_end(int fade); /* (below) */
static unsigned rnd(void)
{
    unsigned x = S.rng ? S.rng : 0x9E3779B9u;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    return S.rng = x;
}
static int lunge_wait(void) { return TAILS_LUNGE_WAIT_MIN + (int)(rnd() % (unsigned)(TAILS_LUNGE_WAIT_SPAN + 1)); }

/* Whether the game's heap lists `p` as free: the game freed the block behind this unit's back (a game over starts the game again from its last
 * save: the heap is made anew, the actors are made again, and slot 1 with the same address as before can still read as the clone's). */
static int freed(const void* p)
{
    vs_main_HeapHeader* h = heapA.next;
    int guard;
    for (guard = 0; h && h != &heapA && guard < 0x1000; ++guard) {
        if (!pc_game_pointer_ok(h, sizeof *h))
            return 1; /* a list that cannot be read is not one to trust */
        if ((const char*)p >= (const char*)h && (const char*)p < (const char*)h + (unsigned long)h->blockSz * VS_HEAP_UNIT)
            return 1;
        h = h->next;
    }
    return 0;
}

/* The game stands in free-roam: Ashley walks, no transition, no event. */
static int free_roam(void)
{
    return D_800F196C == 1 && vs_battle_screenTransitionStep == 0 && vs_event_playbackPhase == 0 && vs_event_roomChangeState == 0
        && !vs_main_stateFlags.gameOver;
}
/* The clone plays: free-roam, the targeting sphere open or an action running (mode 2: the game freezes every other actor and runs no
 * movement pass, so it is run for the clone here; the swing and walk below need nothing else), Ashley drawing or sheathing her weapon (10)
 * and the room's gimmicks moving (12: the game's follow camera runs the movement pass in both, as in 1). Not the modes that hand the
 * camera to an interaction (8 a trap, 9 a chest and its contents, 11 an object) or to a menu or first-person view (4 to 7, 3 an event). */
static int playable(void)
{
    int m = (int)D_800F196C;
    return (m == 1 || m == 2 || m == 10 || m == 12) && D_800F1968 == 0 && vs_battle_screenTransitionStep == 0 && vs_event_playbackPhase == 0
        && vs_event_roomChangeState == 0 && !vs_main_stateFlags.gameOver;
}
static int in_event(void) { return D_800F196C == 3 || vs_event_playbackPhase != 0; }

/* ---- the second pad ---- */

static int pad_connected(void)
{
    const char* file;
    unsigned end;
    if (&pc_input_record_state && pc_input_record_state(&file, &end) == 2) /* a replay: player 2 is not in it */
        return 0;
    return (&pc_controller2_connected && pc_controller2_connected()) || (&pc_rpc_pad2_connected && pc_rpc_pad2_connected());
}
static unsigned pad_buttons(void)
{
    return (&pc_controller2_buttons ? pc_controller2_buttons() : 0) | (&pc_rpc_buttons_p2 ? pc_rpc_buttons_p2() : 0);
}
static void pad_stick(float s[2])
{
    float rpc[2];
    s[0] = s[1] = 0;
    if (&pc_controller2_left_stick && pc_controller2_left_stick(s) == 0)
        s[0] = s[1] = 0;
    if (&pc_rpc_left_stick_p2 && pc_rpc_left_stick_p2(rpc)) {
        s[0] += rpc[0];
        s[1] += rpc[1];
    }
}

/* ---- placing it ---- */

static int tile_of(int v) { return v >> 7; }

/* The floor under tile (tx, tz)'s centre is there and near `height` (the game's own probe: -3000 no floor, 3000 solid). */
static int walkable(int tx, int tz, int height)
{
    SVECTOR p;
    int floor, d;
    if (tx < 0 || tz < 0 || tx > 255 || tz > 255)
        return 0;
    memset(&p, 0, sizeof p);
    p.vx = (short)(tx * 128 + 64);
    p.vz = (short)(tz * 128 + 64);
    floor = vs_field_sampleActorSupportHeight(&p, 0, 0, 1);
    if (floor <= -3000 || floor >= 3000)
        return 0;
    d = floor - height;
    return d >= -96 && d <= 96;
}

/* Beside Ashley: a walkable tile next to hers (the ring of eight, then two out), her own if none is. */
static void place_beside_ashley(void)
{
    static const signed char ring[16][2] = { { 1, 0 }, { 1, 1 }, { 0, 1 }, { -1, 1 }, { -1, 0 }, { -1, -1 }, { 0, -1 }, { 1, -1 },
        { 2, 0 }, { 0, 2 }, { -2, 0 }, { 0, -2 }, { 2, 2 }, { -2, 2 }, { -2, -2 }, { 2, -2 } };
    D_800F4538_t* me = mine();
    D_800F4538_t* her = rec(0);
    vs_field_ActorPlacement pl;
    int tx, tz, first, i, k, height;
    if (!me || !her)
        return;
    tx = tile_of(BODY(her)->position.vx);
    tz = tile_of(BODY(her)->position.vz);
    height = BODY(her)->position.vy;
    first = (((BODY(her)->facing + 0x200) >> 10) & 3) * 2 + 2; /* start on her right-hand side and go round */
    for (k = 0; k < 16; k++) {
        i = k < 8 ? (first + k) & 7 : k;
        if (walkable(tx + ring[i][0], tz + ring[i][1], height)) {
            tx += ring[i][0], tz += ring[i][1];
            break;
        }
    }
    memset(&pl, 0, sizeof pl);
    pl.unk0_0 = (char)tx;
    pl.unk0_8 = 0;
    pl.unk0_16 = (char)tz;
    pl.unk0_24 = (u_int)(BODY(her)->facing >> 4) & 0xFF;
    vs_actors_placeActorInRoom(1, &pl, 0, 0);
    BODY(me)->unkA_0 = 0;
    BODY(me)->unk11 = 0;
    BODY(me)->unk34.vx = BODY(me)->unk34.vy = BODY(me)->unk34.vz = 0;
    S.airborne = 0;
    S.pose = POSE_NONE;
    S.swing_left = 0;
    S.charge = 0;
    end_trail();
}

/* ---- the clone ---- */

/* In sight or out of it. In sight: drawn and animating, its weapon drawn (the display flags the game gives a shown actor). */
static void show(int on)
{
    D_800F4538_t* me = mine();
    if (!me)
        return;
    if (on && S.hidden) {
        vs_actors_setActorDisplayFlags(1, 1 | 2 | 4 | (BODY(me)->unk9_7 ? 0x40 : 0) | 0x800 | 0x1000);
        S.hidden = 0;
    }
    BODY(me)->skip = on ? 0 : 1;
    if (!on) {
        S.hidden = 1;
        S.charge = 0;
        lunge_end(1);
        end_trail();
    }
}

static void forget(void)
{
    int gone = S.gone;
    lunge_release();
    end_trail();
    unsigned frame = S.frame;
    memset(&S, 0, sizeof S);
    S.gone = gone;
    S.frame = frame;
    S.last_target = -1;
}

/* The clone's memory is gone (freed): the slots that still point at it are emptied, as a game without it has them. */
static void drop(void)
{
    if (!S.stashed && vs_battle_actors[1] == S.actor) {
        vs_battle_actors[1] = NULL;
        vs_actors_actorRecords[1] = NULL;
        vs_battle_wepModels[2] = vs_battle_wepModels[3] = NULL;
    }
    forget();
}

/* Out of the game as a room's actor leaves it (_removeActorAtIndex: its model unless shared, its AI state, its heap block; nothing of the
 * room's enemy memory or loot for an actor of unk27 0x80). */
static void despawn(void)
{
    if (S.actor && act(1) == S.actor) {
        int i, j;
        /* The loader gives a weapon the block of vertices of another with the same model (an enemy's, when the clone's was first), and
         * vs_content_releaseWeaponModel frees a slot below 4's block whether or not another holds it. The release skips a model whose actor
         * id is 0: the clone's, when an enemy holds its block, is let go without the free (the enemy's own release frees the block, as
         * nothing then shares it). */
        for (i = 2; i <= 3; ++i) {
            vs_battle_wepModels_t* w = vs_battle_wepModels[i];
            if (!pc_game_pointer_ok(w, sizeof *w))
                continue;
            for (j = 0; j < 20; ++j)
                if ((j < 2 || j > 3) && pc_game_pointer_ok(vs_battle_wepModels[j], sizeof *w) && vs_battle_wepModels[j]->offsets == w->offsets) {
                    w->actorId = 0;
                    break;
                }
        }
        _removeActorAtIndex(1, 0);
    }
    lunge_end(1);
    forget();
}

/* The gear Ashley carries into a room (INITBTL's vs_actors_spawnAshleyWithEquipment). */
static void equipment(int* blade, int* blade_material, int* shield, int* shield_material)
{
    int i;
    *blade = *blade_material = *shield = *shield_material = 0;
    for (i = 0; i < 8; ++i)
        if (vs_main_inventory.weapons[i].isEquipped != 0 && vs_main_inventory.weapons[i].blade != 0) {
            *blade = vs_main_inventory.blades[vs_main_inventory.weapons[i].blade - 1].wepId;
            *blade_material = vs_main_inventory.blades[vs_main_inventory.weapons[i].blade - 1].material;
        }
    for (i = 0; i < 8; ++i)
        if (vs_main_inventory.shields[i].isEquipped != 0) {
            *shield = vs_main_inventory.shields[i].base.wepId;
            *shield_material = vs_main_inventory.shields[i].base.material;
        }
}

/* The clone, in slot 1, beside Ashley; 0 when the game would not (the slot is taken, the heap is full: tried again later). */
static int spawn(void)
{
    vs_battle_objectData_flags flags;
    vs_battle_actor *a, *her = act(0);
    vs_battle_actor2 *st, *hers = stats_of(her);
    D_800F4538_t* me;
    int blade, blade_material, shield, shield_material, i;
    if (!her || !hers || !rec(0) || act(1) || rec(1))
        return 0;
    equipment(&blade, &blade_material, &shield, &shield_material);
    memset(&flags, 0, sizeof flags);
    flags.unk0_0 = 4;
    flags.unk0_16 = 2;
    flags.unk0_8 = 0;
    flags.unk0_24 = 128;
    a = vs_actors_createActorWithEquipment(1, 0, blade, blade_material, shield, shield_material, &flags, 0);
    if (!a)
        return 0;
    me = rec(1);
    st = stats_of(a);
    if (act(1) != a || !me || !st) { /* not what the game should have made: not kept */
        if (act(1) == a)
            _removeActorAtIndex(1, 0);
        return 0;
    }
    /* Ashley's stats and bearing: the same fighter, with a pool of its own and no statuses. */
    memcpy(st, hers, sizeof *st);
    st->actorId = 1;
    st->maxHP = st->currentHP = TAILS_MAX_HP;
    st->statuses = 0;
    for (i = 0; i < 8; ++i)
        st->statusTimers[i] = 0;
    a->unk18 = her->unk18;
    a->subType = her->subType;
    a->unk24 = her->unk24;
    a->equippedWeaponCategory = her->equippedWeaponCategory;
    a->unk26 = her->unk26;
    a->unk2A = her->unk2A;
    a->unk2B = her->unk2B;
    a->weaponDrawn = 1;
    _removeActor(a); /* out of the chain the enemies' AI walks (every actor of allegiance 2 is linked in) */
    ALLEGIANCE(a) |= 0x8000; /* out of every targeting collector */
    vs_actors_setActorWeaponDrawn(1, 1, 2); /* the sword in hand, as Ashley's in a fight (no draw animation) */
    S.actor = a;
    S.ashley = her;
    S.state = ACTIVE;
    S.hidden = 1;
    S.hp = TAILS_MAX_HP;
    S.last_target = -1;
    S.lunge_wait = lunge_wait();
    show(1);
    place_beside_ashley();
    return 1;
}

/* ---- the colour ---- */

/* How white the charge cue is, of 256: whiter with the charge (up to three quarters), and a pulse between that and white when it is whole. */
static int charge_glow(void)
{
    int glow = (S.charge > TAILS_CHARGE_FULL ? TAILS_CHARGE_FULL : S.charge) * 192 / TAILS_CHARGE_FULL;
    if (S.charge >= TAILS_CHARGE_FULL)
        glow = (S.frame >> 1 & 1) ? 256 : 192;
    return glow;
}

/* actor_prepare.c: after the room's light is on the model's tint (128 neutral): the clone's own colour on it. */
void pc_tails_tint(int slot, unsigned char* rgb)
{
    static const int mul[3] = { TAILS_TINT_R, TAILS_TINT_G, TAILS_TINT_B };
    int i;
    int glow = charge_glow();
    if (slot != 1 || !mine())
        return;
    for (i = 0; i < 3; i++) {
        int v = rgb[i] * mul[i] / 128;
        v = v > 255 ? 255 : v;
        rgb[i] = (unsigned char)(v + (255 - v) * glow / 256);
    }
}

/* ---- keeping it what it is ---- */

/* What the game's own passes undo: the unlinking (_insertActor, vs_actors_setActorDetached), the allegiance flag
 * (vs_actors_setActorLogicEnabled, run at the end of every room load). */
static void keep_apart(void)
{
    vs_battle_actor* a = act(1);
    int i, linked = 0;
    for (i = 0; i < 16; ++i)
        if (i != 1 && act(i) && act(i)->next == a)
            linked = 1;
    if (linked)
        _removeActor(a);
    ALLEGIANCE(a) |= 0x8000;
}

static void begin_ko(void)
{
    D_800F4538_t* me = mine();
    S.state = KO;
    S.ko_left = TAILS_KO_FRAMES;
    S.invulnerable = 0;
    S.swing_left = 0;
    S.react = 0;
    S.pose = POSE_NONE;
    S.charge = 0;
    lunge_end(1);
    end_trail();
    vs_actors_beginActorDeath(1, NULL, 1);
    vs_actors_setActorAnimationLocked(1, 1);
    BODY(me)->skip = 0;
}

static void revive(void)
{
    D_800F4538_t* me = mine();
    vs_battle_actor2* st;
    vs_actors_setActorAnimationLocked(1, 0);
    BODY(me)->unk9_0 = 0;
    BODY(me)->unkA_0 = 0;
    vs_actors_restoreActorVitals(1);
    st = stats_of(act(1));
    if (st)
        st->maxHP = st->currentHP = TAILS_MAX_HP;
    vs_actors_playActorAnimation(1, 1, 0, 0);
    S.hp = TAILS_MAX_HP;
    S.state = ACTIVE;
    S.ko_left = 0;
    S.invulnerable = TAILS_INVULNERABLE_FRAMES;
    S.lunge_wait = lunge_wait();
    place_beside_ashley();
}

/* ---- being hurt ---- */

/* The hit sound of `attacker`'s weapon (the game's table, vs_battle_playWeaponHitSounds: by the weapon category, bank 0x7E) at the centre of
 * the actor in `slot`. */
static void hit_sound(int attacker, int slot)
{
    static const unsigned char table[11][2] = { { 0, 0 }, { 0x47, 0x48 }, { 0x49, 0x4A }, { 0x4B, 0x4C }, { 0x50, 0x51 }, { 0x52, 0x53 },
        { 0x4D, 0 }, { 0x4E, 0x4F }, { 0x54, 0x55 }, { 0x69, 0x6A }, { 0x5B, 0x5C } };
    vs_battle_actor* a = act(attacker);
    SVECTOR at;
    int k;
    if (!a || a->equippedWeaponCategory < 1 || a->equippedWeaponCategory > 10)
        return;
    memset(&at, 0, sizeof at); /* (pad too: the sound's projection loads the whole word) */
    if (vs_actors_anchorPoint(slot, 255, &at, 0) != 0)
        return;
    at.pad = 0;
    for (k = 0; k < 2; k++)
        if (table[a->equippedWeaponCategory][k])
            vs_main_panSfx(0x7E, table[a->equippedWeaponCategory][k], &at);
    ++S.hit_sounds;
}

/* One hit on the helper from the enemy in slot `attacker` (at `from`): its health, the number, the reaction (after a swing in progress) and the
 * weapon's sound. */
static void hurt(int attacker, D_800F4538_t* from)
{
    int dmg = TAILS_MAX_HP / TAILS_HITS_TO_KO;
    vs_battle_actor2* st;
    S.hp = S.hp > dmg ? S.hp - dmg : 0;
    st = stats_of(act(1));
    if (st)
        st->currentHP = (short)S.hp;
    func_80093B68(1, -1, (int)((unsigned)dmg | 0x80000000u), 0); /* (vs_battle_queueActorStatChangeNumber skips an unk27 0x80 actor) */
    S.react = 1;
    S.react_x = BODY(from)->position.vx;
    S.react_y = BODY(from)->position.vy;
    S.react_z = BODY(from)->position.vz;
    hit_sound(attacker, 1);
}

/* Already hurt by this action (its action mode), or by one a moment ago when there is no action mode to tell them by. */
static int hit_already(void)
{
    if (!S.hit_frame)
        return 0;
    if (D_800F196C == 2)
        return S.episode == S.hit_episode;
    return S.frame - S.hit_frame < TAILS_HIT_GAP;
}

/* vs_battle_applyActionTargetEffects: an action's effects landed on somebody. If its user is hostile and the helper stands in the
 * volume the action reached (the game's own test, as for the action's targets), the helper takes one hit of the action. */
void pc_tails_action_applied(int attacker)
{
    D_800F4538_t* me = mine();
    vs_battle_actor* user;
    D_800F4538_t* from;
    SVECTOR point;
    int inside;
    if (!me || S.state != ACTIVE || S.hidden || S.invulnerable > 0 || attacker < 2 || attacker > 15)
        return;
    user = act(attacker);
    from = rec(attacker);
    if (!user || !from || !(ALLEGIANCE(user) & 4) || !pc_game_pointer_ok(vs_battle_actionState, 0x2C10) || hit_already())
        return;
    memset(&point, 0, sizeof point);
    if (vs_actors_anchorPoint(1, 255, &point, 0) != 0)
        return;
    if (vs_battle_actionState[0x29A0] != 0) { /* the volume the action collected its targets in (vs_battle_collectDirectActionTargets) */
        inside = vs_battle_isPointInTargetVolume((func_800C1564_t*)(vs_battle_actionState + 0x29A0), (unsigned short*)&point);
    } else { /* an action with no volume of its own: two tiles from its user */
        int dx = BODY(from)->position.vx - BODY(me)->position.vx, dz = BODY(from)->position.vz - BODY(me)->position.vz;
        inside = dx * dx + dz * dz <= 2 * 128 * 2 * 128;
    }
    if (!inside)
        return;
    S.hit_episode = S.episode;
    S.hit_frame = S.frame;
    hurt(attacker, from);
}

/* ---- moving it ---- */

/* The heading player 2 asks for, as Ashley's (vs_actors_updateAshleyMovementInput): the stick at any angle with a pace by its travel, else
 * the D-pad's eight directions; camera-relative. 0 when nothing is held, else 1 with the angle and *run, the share of the run speed (4096
 * the run itself, 0 the walk R2 gives). */
static int heading(unsigned pad, int* angle, int* run)
{
    float s[2], travel, dead = (float)pc_analog_dead_zone / 100.0f;
    int x = 0, z = 0;
    pad_stick(s);
    travel = sqrtf(s[0] * s[0] + s[1] * s[1]);
    if (dead < TAILS_STICK_DEAD)
        dead = TAILS_STICK_DEAD;
    *run = 4096;
    if (travel > dead) {
        float k = 4096.0f / (travel > 1 ? travel : 1);
        x = (int)lrintf(-s[0] * k);
        z = (int)lrintf(s[1] * k);
        if (pc_analog_pace) {
            float t = travel >= 1 ? 1.0f : (travel - dead) / (1 - dead);
            float low = (float)(pc_analog_min_speed < 0 ? 0 : pc_analog_min_speed > 50 ? 50 : pc_analog_min_speed) / 100.0f;
            float curve = (float)(pc_analog_curve < 25 ? 25 : pc_analog_curve > 400 ? 400 : pc_analog_curve) / 100.0f;
            int f = (int)lrintf((low + (1 - low) * powf(t, curve)) * 4096.0f);
            *run = f < 1 ? 1 : f > 4096 ? 4096 : f;
        }
    }
    if (!(x | z)) {
        if (pad & (1u << 12)) z -= 16;
        if (pad & (1u << 14)) z += 16;
        if (pad & (1u << 13)) x -= 16;
        if (pad & (1u << 15)) x += 16;
    }
    if (!(x | z))
        return 0;
    if (pad & TAILS_WALK_BUTTON)
        *run = 0;
    *angle = (ratan2(x, z) + vs_battle_cameraCurrentSpherical.values.yaw + 2048) & 0xFFF;
    return 1;
}

/* The heading and speed player 2 asks for (the walk's or the run's), or 0 when nothing is held. */
static int pace(unsigned pad, int* angle, int* speed)
{
    vs_battle_actor2* st = stats_of(act(1));
    int run = 4096;
    if (!st || !heading(pad, angle, &run))
        return 0;
    *speed = run == 0 ? st->unk31 * 4096 : (int)((long long)st->unk33 * 4096 * run / 4096);
    if (*speed < 1)
        *speed = 1;
    return 1;
}

/* The movement request of this frame (the pass that follows consumes it, moves the clone with the game's collision and plays its stride).
 * Nothing held is a request of no speed: it stops the stride too. */
static void walk(D_800F4538_t* me, unsigned pad)
{
    int angle = BODY(me)->facing & 0xFFF, speed = 0;
    pace(pad, &angle, &speed);
    func_800B64CC(1, angle, speed, angle);
}

/* ---- jumping ---- */

/* The jump, as Ashley's (vs_actors_beginActorJumpMovement; the game's wind-up, flight and landing in vs_actors_updateActorJumpAndFall, which
 * its movement pass runs for any actor in the air). Standing: the game's wind-up. Running: the game promotes the request to the flight for slot 0
 * only (vs_actors_moveActorWithCollision), so that is done here: the step of a frame, as that function computes it, in the velocity the
 * flight applies, the jump's animation, the wind-up (which takes off at once for a running jump), and the heading it faces. */
static void jump(D_800F4538_t* me, unsigned pad)
{
    int angle = BODY(me)->facing & 0xFFF, speed = 0, a;
    pace(pad, &angle, &speed);
    vs_actors_beginActorJumpMovement(1, angle, speed);
    me->unk181A = 0; /* takes off, not a platform's jump */
    BODY(me)->unk34.vx = BODY(me)->unk34.vz = 0;
    if (BODY(me)->unkA_0 != 1)
        return; /* the standing jump (or the game refused: nothing started) */
    if (speed / 4096 >= me->unk5B9 && !(me->unk5B0_0 & 4))
        speed = me->unk5BA << 12; /* the cap vs_actors_moveActorWithCollision puts on a running jump */
    a = 0xC00 - angle;
    BODY(me)->unk34.vx = (short)((long long)rcos(a) * speed / 0x1000000);
    BODY(me)->unk34.vz = (short)((long long)rsin(a) * speed / 0x1000000);
    BODY(me)->facing = (short)angle;
    vs_actors_playActorAnimation(1, 0x30, 0, 4);
    BODY(me)->unkA_0 = 2;
}

/* Whether a step of (dx, dz) from the clone's position is open to it in the air: a floor there, and not above its feet (a wall's side). */
static int air_open(int dx, int dz, int feet)
{
    SVECTOR p = BODY(mine())->position;
    int floor = vs_field_sampleActorSupportHeight(&p, dx, dz, 1);
    return floor > -3000 && floor < 3000 && floor >= feet - TAILS_JUMP_SLACK;
}

/* The game moves an actor other than Ashley through the air with no wall (vs_actors_updateActorJumpAndFall only lands it): a step that would
 * enter a solid, leave the floor or go into the side of a block is dropped, an axis at a time, so it slides along. */
static void air_walls(D_800F4538_t* me)
{
    SVECTOR* v = &BODY(me)->unk34;
    int feet = BODY(me)->position.vy + v->vy;
    if ((v->vx | v->vz) == 0 || air_open(v->vx, v->vz, feet))
        return;
    if (v->vx && !air_open(v->vx, 0, feet))
        v->vx = 0;
    if (v->vz && !air_open(0, v->vz, feet))
        v->vz = 0;
    if ((v->vx | v->vz) && !air_open(v->vx, v->vz, feet))
        v->vx = v->vz = 0;
}

/* The game's movement pass moves the clone this frame (the follow camera runs it in modes 1, 10 and 12, skipping a hidden actor: the blink
 * is one). Otherwise it is run here, once. */
static void advance(D_800F4538_t* me)
{
    int m = (int)D_800F196C;
    if (BODY(me)->unkA_0 == 3)
        air_walls(me);
    if (!((m == 1 || m == 10 || m == 12) && !BODY(me)->skip))
        vs_actors_updateActorMovement(1);
}

/* ---- fighting ---- */

/* The nearest hostile within `reach` (units, plus its collision radius), or -1. */
static int nearest_hostile(D_800F4538_t* me, int reach0)
{
    int i, best = -1;
    long long best_d = 0;
    for (i = 2; i < 16; ++i) {
        vs_battle_actor* a = act(i);
        D_800F4538_t* r = rec(i);
        vs_battle_actor2* st = stats_of(a);
        long long dx, dz, d, reach;
        if (!a || !r || !st || !(ALLEGIANCE(a) & 4) || (ALLEGIANCE(a) & 0x8000) || a->defeated || st->currentHP <= 0 || BODY(r)->unk9_0 != 0)
            continue;
        dx = BODY(r)->position.vx - BODY(me)->position.vx;
        dz = BODY(r)->position.vz - BODY(me)->position.vz;
        d = dx * dx + dz * dz;
        reach = reach0 + r->collisionRadius;
        if (d > reach * reach || BODY(r)->position.vy - BODY(me)->position.vy > 256 || BODY(me)->position.vy - BODY(r)->position.vy > 256)
            continue;
        if (best < 0 || d < best_d)
            best = i, best_d = d;
    }
    return best;
}

/* The point a blow or a stance faces: the target, else forward a tile (the game's step: x by rcos, z by rsin of 0xC00 less the heading). */
static SVECTOR aim_at(D_800F4538_t* me, int target)
{
    SVECTOR aim;
    if (target >= 0) {
        aim = BODY(rec(target))->position;
    } else {
        int angle = 0xC00 - (BODY(me)->facing & 0xFFF);
        aim = BODY(me)->position;
        aim.vx += (short)(rcos(angle) * 128 >> 12);
        aim.vz += (short)(rsin(angle) * 128 >> 12);
    }
    return aim;
}

/* Whether the animation exists for the actor's model (with its weapon drawn or not, as vs_actors_playActorAnimation takes it). */
static int has_animation(D_800F4538_t* r, int animation)
{
    unsigned short* frames = NULL;
    return vs_actors_findActorAnimationHeader(r, animation + (BODY(r)->unk9_7 ? 100 : 0), &frames) && frames;
}

/* The hit spark: the secondary effect a basic attack's hit makes (func_8006C4C4's request: the actor as source and as target; the effects
 * system keeps its own copy and camera). */
static void spark(int slot)
{
    func_800CF0E8_t rq;
    memset(&rq, 0, sizeof rq);
    rq.effectId = TAILS_SPARK_EFFECT;
    rq.unk2 = 1;
    rq.unk4 = 4;
    rq.unk8.u8[0] = (char)slot;
    rq.unk10 = 4;
    rq.unk14.u8[0] = (char)slot;
    rq.unk16.u8[0] = (char)0xFD;
    vs_effects_beginSecondaryEffects(&rq, 0);
    ++S.sparks;
}

static void swing(D_800F4538_t* me, int heavy)
{
    int target = nearest_hostile(me, heavy ? TAILS_REACH * 3 / 2 : TAILS_REACH);
    SVECTOR aim = aim_at(me, target);
    vs_battle_playMeleeAttackAnimation(1, &aim, 0);
    S.pose = POSE_SWING;
    S.pose_age = 0;
    S.swing_left = TAILS_HIT_DELAY;
    S.swing_target = target;
    S.heavy = heavy;
    S.trail = 1;
    S.cooldown = heavy ? TAILS_HEAVY_COOLDOWN : TAILS_ATTACK_COOLDOWN;
}

/* The stance a charge holds (the game's cast wind-up, else its guard), turned to the nearest hostile or forward. */
static void begin_charge(D_800F4538_t* me)
{
    SVECTOR aim = aim_at(me, nearest_hostile(me, TAILS_REACH * 3 / 2));
    if (has_animation(me, 0x55) || has_animation(me, 0x57))
        func_8009E2E0(1, &aim, 0);
    else
        func_8009DDF4(1, &aim);
    S.pose = POSE_CHARGE;
    S.pose_age = 0;
    S.charge = 0;
}

/* One blow lands on `t` (looked at again: it may have fallen or walked off). */
static void hit(D_800F4538_t* me, int t, int heavy)
{
    int dmg;
    vs_battle_actor* a;
    D_800F4538_t* r;
    vs_battle_actor2* st;
    long long dx, dz, reach;
    if (t < 2 || t > 15 || !(a = act(t)) || !(r = rec(t)) || !(st = stats_of(a)) || !(ALLEGIANCE(a) & 4) || (ALLEGIANCE(a) & 0x8000) || a->defeated
        || st->currentHP <= 0 || BODY(r)->unk9_0 != 0)
        return;
    dx = BODY(r)->position.vx - BODY(me)->position.vx;
    dz = BODY(r)->position.vz - BODY(me)->position.vz;
    reach = (heavy ? TAILS_REACH * 9 / 4 : TAILS_REACH * 3 / 2) + r->collisionRadius;
    if (dx * dx + dz * dz > reach * reach)
        return;
    dmg = st->maxHP / TAILS_DAMAGE_DIVISOR;
    dmg = dmg < TAILS_DAMAGE_MIN ? TAILS_DAMAGE_MIN : dmg > TAILS_DAMAGE_MAX ? TAILS_DAMAGE_MAX : dmg;
    if (heavy)
        dmg *= TAILS_HEAVY_FACTOR;
    if (dmg > st->currentHP)
        dmg = st->currentHP;
    st->currentHP = (short)(st->currentHP - dmg);
    S.last_target = t;
    S.last_damage = dmg;
    S.last_target_hp = st->currentHP;
    S.last_heavy = heavy;
    vs_battle_queueActorStatChangeNumber(t, -1, (int)((unsigned)dmg | 0x80000000u), 0);
    hit_sound(1, t);
    spark(t);
    /* In the action mode the blow's damage and number apply, and the enemy may fall (its defeat is the vitals pass's, when the field runs
     * again). Its hit reaction and notice wait for the field: the reaction would cut an action's animation short (on the action's user, the
     * hit frame would never come). */
    if (D_800F196C == 2) {
        S.owed[t] = a;
        return;
    }
    func_8009EA14(t, &BODY(me)->position);
    func_800E4C64(t); /* (its AI waits a moment before its next cooldown-gated action: a small stagger) */
    ++S.flinches;
}

/* The blow lands: the nearest enemy the swing was aimed at, a heavy one on every enemy in reach. */
static void strike(D_800F4538_t* me)
{
    if (S.heavy) {
        int t;
        for (t = 2; t < 16; ++t)
            hit(me, t, 1);
    } else {
        hit(me, S.swing_target, 0);
    }
}

/* The flinches the action mode held back, played on the first frame of the field after it. */
static void flush_flinches(D_800F4538_t* me)
{
    int t;
    for (t = 2; t < 16; ++t) {
        void* owed = S.owed[t];
        vs_battle_actor* a;
        D_800F4538_t* r;
        vs_battle_actor2* st;
        if (!owed)
            continue;
        S.owed[t] = NULL;
        if (!(a = act(t)) || a != owed || !(r = rec(t)) || !(st = stats_of(a)) || a->defeated || st->currentHP <= 0 || BODY(r)->unk9_0 != 0)
            continue;
        func_8009EA14(t, &BODY(me)->position);
        func_800E4C64(t);
        ++S.flinches;
    }
}

/* ---- the enemies' lunges ---- */

/* The enemy AI cannot target the helper (it is out of the chain, has no state of its own, and a real action would run the defeat code on it),
 * so now and then an idle hostile standing by it swings at it in real time: no battle action, no pause. The AI is held for the swing (state
 * 0x40, a command nothing finishes: vs_battle_aiUpdatePerceivingActor skips an actor with it, vs_actors_executeQueuedActorCommands leaves an
 * unknown command alone), and let go by lunge_release on every way out. The blow lands on a frame of the swing, if the helper is still in reach
 * and on the ground: walking or jumping away avoids it. */

static int lunge_in_reach(D_800F4538_t* me, D_800F4538_t* r)
{
    long long dx = BODY(r)->position.vx - BODY(me)->position.vx, dz = BODY(r)->position.vz - BODY(me)->position.vz;
    long long reach = TAILS_REACH + r->collisionRadius;
    int dy = BODY(r)->position.vy - BODY(me)->position.vy;
    return dx * dx + dz * dz <= reach * reach && dy <= 256 && dy >= -256;
}

/* Whether the actor plays one of the melee swings (vs_battle_playMeleeAttackAnimation's: 0x48 to 0x4A by the pitch, 0x4E). */
static int is_swing(D_800F4538_t* r)
{
    int a = r ? r->animationId % 100 : 0;
    return a == 0x48 || a == 0x49 || a == 0x4A || a == 0x4E;
}

/* An enemy that may lunge: idle, close, its model with the swings, nothing running on it. 0: none. */
static int lunge_pick(D_800F4538_t* me)
{
    int i, n = 0, pick[16];
    for (i = 2; i < 16; ++i) {
        vs_battle_actor* a = act(i);
        D_800F4538_t* r = rec(i);
        vs_battle_actor2* st = stats_of(a);
        if (!a || !r || !st || !(ALLEGIANCE(a) & 4) || (ALLEGIANCE(a) & 0x8000) || a->defeated || st->currentHP <= 0 || BODY(r)->unk9_0 != 0
            || BODY(r)->skip || a->unk8 != 0 || r->animationId % 100 != 1 || vs_actors_isActorActionAnimationBusy(i) != 0
            || (vs_actors_actorStateFlags(i) & (0x1000000 | 0x2000 | 0x4000 | 0x10 | 0x8 | 0x80000)) || !lunge_in_reach(me, r) || !has_animation(r, 0x48)
            || !has_animation(r, 0x49) || !has_animation(r, 0x4A))
            continue;
        pick[n++] = i;
    }
    return n ? pick[rnd() % (unsigned)n] : 0;
}

static void lunge_begin(D_800F4538_t* me, int slot)
{
    vs_battle_actor* a = act(slot);
    SVECTOR aim;
    memset(&aim, 0, sizeof aim);
    if (vs_actors_anchorPoint(1, 255, &aim, 0) != 0)
        aim = BODY(me)->position;
    a->unk8 = 0x40;
    a->unk9 = TAILS_LUNGE_HOLD;
    S.lunge_slot = slot;
    S.lunge_actor = a;
    S.lunge_age = 0;
    vs_battle_playMeleeAttackAnimation(slot, &aim, 0);
    rec(slot)->queuedAnimation = 0; /* (an animation a walk's stop queued would replace the swing a frame on) */
    if (!is_swing(rec(slot))) { /* the game would not play it (the actor's animation is locked): no lunge */
        lunge_release();
        return;
    }
    ++S.lunges;
    S.lunge_wait = lunge_wait();
}

/* The lunge ends: the hold is let go, a cut swing's trail is faded (`fade`), and the enemy, if it still plays the swing, is put back in its pose
 * as at an action's end (a flinch it was given in the meantime is left to play). */
static void lunge_end(int fade)
{
    int slot = S.lunge_slot, swinging;
    vs_battle_actor* a = slot ? act(slot) : NULL;
    D_800F4538_t* r = a == S.lunge_actor ? rec(slot) : NULL;
    if (!slot)
        return;
    swinging = r && BODY(r)->unk9_0 == 0 && is_swing(r);
    S.last_lunge_frames = S.lunge_age;
    lunge_release();
    if (fade)
        func_8006C4A4(1, 0);
    if (swinging && a->defeated == 0)
        func_8009E5C4(slot);
}

static void lunge_step(D_800F4538_t* me)
{
    vs_battle_actor* a = act(S.lunge_slot);
    D_800F4538_t* r = rec(S.lunge_slot);
    vs_battle_actor2* st = stats_of(a);
    int animation;
    if (!a || a != S.lunge_actor || !r || !st || a->defeated || st->currentHP <= 0 || BODY(r)->unk9_0 != 0 || a->unk8 != 0x40 || a->unk9 != TAILS_LUNGE_HOLD) {
        lunge_end(1);
        return;
    }
    animation = r->animationId % 100;
    if (!is_swing(r)) { /* the swing is over (its script goes back to the stance) or something else plays: a flinch */
        lunge_end(animation != 1 && animation != 13);
        return;
    }
    ++S.lunge_age;
    if (S.lunge_age == TAILS_LUNGE_HIT && S.state == ACTIVE && !S.hidden && S.invulnerable == 0 && BODY(me)->unkA_0 == 0 && lunge_in_reach(me, r)) {
        hurt(S.lunge_slot, r);
        ++S.landed;
    }
    if (S.lunge_age > TAILS_LUNGE_FRAMES)
        lunge_end(1);
}

/* ---- the frame ---- */

/* The menus (the status screen, the equipment, the bestiary, the modern menu's Ashley tab) build their model preview in slot 1
 * (vs_menu_frameworkLoadActorPreview: the object slot, the record vs_actors_actorRecords[1] and the weapon models 2 and 3), and free it when
 * they are done. While a menu is up the helper steps aside, its blocks left where they are, and comes back when the menu is shut. */
static int menu_open(void) { return (vs_battle_menuState.currentMenu & 0x3F) != 0x3F; }

static void stash(void)
{
    lunge_end(1);
    end_trail();
    S.stash_rec = vs_actors_actorRecords[1];
    S.stash_wep[0] = vs_battle_wepModels[2];
    S.stash_wep[1] = vs_battle_wepModels[3];
    vs_actors_actorRecords[1] = NULL;
    vs_battle_actors[1] = NULL;
    vs_battle_wepModels[2] = vs_battle_wepModels[3] = NULL;
    S.stashed = 1;
    S.stash_wait = 0;
}

/* The menu is shut and slot 1 is free again: the helper is back. If the menu left something there, the helper is given up (its blocks stay
 * in the heap until the room's, as a menu's leak would). */
static void unstash(void)
{
    if (vs_battle_actors[1] || vs_actors_actorRecords[1] || vs_battle_wepModels[2] || vs_battle_wepModels[3]) {
        if (++S.stash_wait > TAILS_STASH_FRAMES)
            forget();
        return;
    }
    vs_battle_actors[1] = S.actor;
    vs_actors_actorRecords[1] = S.stash_rec;
    vs_battle_wepModels[2] = S.stash_wep[0];
    vs_battle_wepModels[3] = S.stash_wep[1];
    S.stashed = 0;
}

/* Whether `slot` is the second player's clone (occlusion.c: it fades behind walls as Ashley does, and is never an enemy). */
int pc_tails_actor(int slot)
{
    return slot == 1 && mine() != NULL;
}

/* Whether the animations of `slot` start none of their action effects (vs_actors_runAnimationEvents: they apply the action state's, which are
 * Ashley's last action's): the clone, and the enemy lunging at it. */
int pc_tails_mute(int slot)
{
    return pc_tails_actor(slot) || (slot > 1 && slot == S.lunge_slot && act(slot) == S.lunge_actor);
}

/* dev_rpc.c: RPC `tails {lunges, lunge_wait}`: the lunges on or off (negative: as they are), the frames to the next one (negative: as they are). */
void pc_tails_set_lunges(int on, int wait)
{
    if (on >= 0)
        lunges_on = on;
    if (wait >= 0)
        S.lunge_wait = wait;
}

/* An event script that spawns into slot 1 (vs_actors_queueScriptedActorSpawn does nothing in a slot that is taken): the helper steps out;
 * it comes back when the slot is free and the field is. */
void pc_tails_evict(void)
{
    if (S.actor && act(1) == S.actor)
        despawn();
}

/* vs_field_finishRoomLoad, after Ashley is put at the room's entrance: beside her, on her feet, with its health. */
void pc_tails_room_loaded(void)
{
    D_800F4538_t* me = mine();
    if (!me)
        return;
    lunge_release();
    if (S.state == KO) {
        revive();
    } else {
        S.hp = TAILS_MAX_HP;
        S.react = 0;
        place_beside_ashley();
    }
}

void pc_tails_update(void)
{
    D_800F4538_t *me, *her;
    unsigned pad, pressed;
    if (pad_connected())
        S.gone = 0;
    else if (S.gone < TAILS_GONE_FRAMES)
        ++S.gone;
    if (!S.actor && (!pc_tails_mode || S.gone >= TAILS_GONE_FRAMES))
        return; /* no second pad, or the setting off: this changes nothing */
    ++S.frame;
    if (S.actor && freed(S.actor))
        drop();
    /* What the record says the game holds: Ashley a different one (a new game, a load: the actors are rebuilt) or the slot another's. */
    if (S.actor && (act(0) != S.ashley || !rec(0) || (!S.stashed && (act(1) != S.actor || !rec(1)))))
        forget();
    if (!act(0) || !rec(0) || act(0) != vs_battle_characterState) {
        forget();
        return;
    }
    if (S.stashed) {
        if (!menu_open())
            unstash();
        return;
    }
    if (S.actor && menu_open()) {
        stash();
        return;
    }
    if (!pc_tails_mode || S.gone >= TAILS_GONE_FRAMES) {
        if (S.actor)
            despawn();
        return;
    }
    if (D_800F196C != 2)
        S.in_action = 0;
    else if (!S.in_action)
        S.in_action = 1, ++S.episode;
    if (!S.actor) {
        if (act(1) || rec(1)) /* somebody else's (a script's NPC): wait for the slot */
            return;
        if (S.retry > 0) {
            --S.retry;
            return;
        }
        if (!free_roam())
            return;
        if (!spawn())
            S.retry = TAILS_RETRY_FRAMES;
        return;
    }
    me = mine();
    her = rec(0);
    if (!me || !her) {
        forget();
        return;
    }
    keep_apart();
    /* A lunge goes on only in the field with the helper on its feet. */
    if (S.lunge_slot && (D_800F196C != 1 || !free_roam() || S.hidden || S.state != ACTIVE || !lunges_on))
        lunge_end(1);
    /* Out of sight in a cutscene; back, beside Ashley, when the field is. */
    if (in_event()) {
        if (!S.hidden)
            show(0);
        return;
    }
    if (S.hidden) {
        if (!free_roam())
            return;
        show(1);
        if (S.state == KO)
            revive();
        else
            place_beside_ashley();
    }
    if (!playable())
        return; /* the game holds it: a menu, a transition, an event's camera */
    BODY(me)->freeze = 1; /* (the animate bit: the targeting sphere and an action's start clear it on everyone but the actor) */
    pad = pad_buttons();
    pressed = pad & ~S.buttons;
    S.buttons = pad;
    BODY(me)->skip = (S.invulnerable > 0 && (S.frame & 4)) ? 1 : 0; /* blinks while it cannot be hurt */
    if (S.invulnerable > 0)
        --S.invulnerable;
    if (S.cooldown > 0)
        --S.cooldown;
    if (S.state == ACTIVE && S.hp <= 0) {
        begin_ko();
        return;
    }
    if (S.state == KO) {
        if (--S.ko_left <= 0)
            revive();
        advance(me);
        return;
    }
    /* A hit's reaction (it waits out a swing in progress). */
    if (S.react && S.pose != POSE_SWING) {
        SVECTOR from;
        memset(&from, 0, sizeof from);
        from.vx = (short)S.react_x, from.vy = (short)S.react_y, from.vz = (short)S.react_z;
        S.react = S.swing_left = S.charge = 0;
        end_trail();
        func_8009EA14(1, &from);
        S.pose = POSE_HURT;
        S.pose_age = 0;
    }
    if (S.swing_left > 0 && --S.swing_left == 0)
        strike(me);
    if (D_800F196C == 1)
        flush_flinches(me);
    if (S.lunge_wait > 0)
        --S.lunge_wait;
    if (S.lunge_slot) {
        lunge_step(me);
    } else if (lunges_on && S.lunge_wait == 0 && D_800F196C == 1 && free_roam() && !S.hidden && S.invulnerable == 0 && S.react == 0
        && BODY(me)->unkA_0 == 0 && S.hp > 0) {
        int slot = lunge_pick(me);
        if (slot)
            lunge_begin(me, slot);
    }
    if (S.pose == POSE_CHARGE) { /* the stance holds its last frame (not a pose the animation's end clears) */
        ++S.pose_age;
        if (pad & TAILS_CHARGE_BUTTON) {
            ++S.charge;
        } else { /* released: a light swing for a short charge, else the heavy one */
            int heavy = S.charge >= TAILS_CHARGE_MIN;
            S.last_charge = S.charge;
            S.charge = 0;
            swing(me, heavy);
        }
    } else if (S.pose != POSE_NONE) { /* the pose that plays holds it still; then back to its stance */
        ++S.pose_age;
        if (S.pose_age > 2 && vs_actors_isActorActionAnimationBusy(1) != 1) {
            S.pose = POSE_NONE;
            S.trail = 0; /* (the swing's own end closed it) */
            vs_actors_playActorAnimation(1, 1, 0, 10);
        } else if (S.pose_age > 4 * TAILS_FPS) { /* an animation that never ends */
            S.pose = POSE_NONE;
            end_trail();
            vs_actors_playActorAnimation(1, 1, 0, 0);
        }
    } else if (BODY(me)->unkA_0 != 0) {
        /* in the air or landing: the game's flight, which takes no request */
    } else if ((pressed & TAILS_ATTACK_BUTTON) && S.cooldown == 0) {
        swing(me, 0);
    } else if ((pad & TAILS_CHARGE_BUTTON) && S.cooldown == 0) {
        begin_charge(me);
    } else if ((pressed & TAILS_JUMP_BUTTON) && BODY(me)->unkA_3 == 0) {
        jump(me, pad);
    } else {
        walk(me, pad);
    }
    advance(me);
    /* Falling behind: far, or stuck in the air, or not on Ashley's floor. */
    {
        int dx = BODY(me)->position.vx - BODY(her)->position.vx, dz = BODY(me)->position.vz - BODY(her)->position.vz;
        int dy = BODY(me)->position.vy - BODY(her)->position.vy;
        if (BODY(me)->unkA_0 != 0)
            ++S.airborne;
        else
            S.airborne = 0;
        if (dx * dx + dz * dz > TAILS_WARP_DISTANCE * TAILS_WARP_DISTANCE || dy > TAILS_WARP_HEIGHT || dy < -TAILS_WARP_HEIGHT
            || S.airborne > TAILS_AIRBORNE_FRAMES)
            place_beside_ashley();
    }
}

/* ---- the report (dev_rpc.c: the RPC `tails`) ---- */

/* The running secondary effects: all of them, the hit spark's and the weapon trail's (effects 1 and 54). */
static void effects_running(int* all, int* sparks, int* trails)
{
    vs_effects_EffectInstance* e = vs_effects_secondaryInstances;
    int guard;
    *all = *sparks = *trails = 0;
    for (guard = 0; e && guard < 512 && pc_game_pointer_ok(e, sizeof *e); ++guard, e = e->next) {
        ++*all;
        if (e->context.effectId == TAILS_SPARK_EFFECT)
            ++*sparks;
        if (e->context.effectId == 54)
            ++*trails;
    }
}

void pc_tails_status(char* out, unsigned size)
{
    D_800F4538_t* me = mine();
    static const char* const names[] = { "absent", "active", "ko" };
    const char* state = S.stashed ? "menu" : !me ? "absent" : S.hidden ? "hidden" : names[S.state];
    vs_battle_actor* held = S.lunge_slot ? act(S.lunge_slot) : NULL;
    int all, sparks, trails, owed = 0, t;
    for (t = 2; t < 16; ++t)
        owed += S.owed[t] != NULL;
    effects_running(&all, &sparks, &trails);
    snprintf(out, size,
        "{\"enabled\":%s,\"connected\":%s,\"spawned\":%s,\"slot\":%d,\"hp\":%d,\"max_hp\":%d,\"state\":\"%s\","
        "\"position\":[%d,%d,%d],\"tile\":[%d,%d],\"facing\":%d,\"animation\":%d,\"ko_frames_left\":%d,\"invulnerable_frames\":%d,"
        "\"airborne\":%d,\"jump_state\":%d,\"vy\":%d,\"pose\":%d,\"foreign_slot1\":%s,\"attack\":{\"target\":%d,\"damage\":%d,\"target_hp\":%d,"
        "\"heavy\":%s,\"cooldown\":%d,\"sounds\":%d,\"sparks\":%d,\"flinches\":%d,\"flinches_owed\":%d},"
        "\"charge\":{\"frames\":%d,\"glow\":%d,\"last\":%d,\"min\":%d,\"full\":%d},"
        "\"lunge\":{\"enabled\":%s,\"slot\":%d,\"held\":%s,\"frames\":%d,\"last_frames\":%d,\"started\":%d,\"landed\":%d,\"wait\":%d},"
        "\"effects\":{\"running\":%d,\"sparks\":%d,\"trails\":%d}}",
        pc_tails_mode ? "true" : "false", pad_connected() ? "true" : "false", me ? "true" : "false", me ? 1 : -1, me ? S.hp : 0,
        TAILS_MAX_HP, state, me ? BODY(me)->position.vx : 0, me ? BODY(me)->position.vy : 0, me ? BODY(me)->position.vz : 0,
        me ? BODY(me)->currentTileX : 0, me ? BODY(me)->currentTileZ : 0, me ? BODY(me)->facing : 0, me ? me->animationId : 0,
        S.state == KO ? S.ko_left : 0, S.invulnerable, S.airborne, me ? BODY(me)->unkA_0 : 0, me ? BODY(me)->unk34.vy : 0, S.pose,
        !me && vs_battle_actors[1] ? "true" : "false", S.last_target, S.last_damage, S.last_target_hp, S.last_heavy ? "true" : "false", S.cooldown,
        S.hit_sounds, S.sparks, S.flinches, owed, S.charge, charge_glow(), S.last_charge, TAILS_CHARGE_MIN, TAILS_CHARGE_FULL, lunges_on ? "true" : "false",
        S.lunge_slot, held && held == S.lunge_actor && held->unk8 == 0x40 && held->unk9 == TAILS_LUNGE_HOLD ? "true" : "false", S.lunge_age,
        S.last_lunge_frames, S.lunges, S.landed, S.lunge_wait, all, sparks, trails);
}
