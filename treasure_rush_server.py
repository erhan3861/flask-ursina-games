from flask import Flask, request, jsonify
import time, random, threading, math

app = Flask(__name__)
lock = threading.Lock()

# ============================
#  Treasure Rush - SERVER (REV3)
#  Fix: Spawn server-side + anti-teleport ilk anda bozmuyor
# ============================

# ---- HARİTA AYARLARI (CLIENT ile AYNI OLMALI) ----
GRID_MIN = -20
GRID_MAX = 19
CELL = 2
WALL_CHANCE = 0.10
COIN_COUNT = 40

GAME_DURATION = 60
INACTIVITY_TIMEOUT = 30
MAX_PLAYERS = 4

PICKUP_RADIUS = 2.0
MAX_SPEED_UNITS_PER_SEC = 30.0  # anti-teleport

rooms = {}  # code -> room dict

def now():
    return time.time()

def dist3(a, b):
    return math.sqrt((a[0]-b[0])**2 + (a[1]-b[1])**2 + (a[2]-b[2])**2)

def dist_xz(a, b):
    return math.sqrt((a[0]-b[0])**2 + (a[2]-b[2])**2)

def spawn_for_pid(pid: str):
    # Client ile aynı spawn düzeni
    m = {
        "p1": (-10.0, 2.0, -10.0),
        "p2": ( 10.0, 2.0,  10.0),
        "p3": (-10.0, 2.0,  10.0),
        "p4": ( 10.0, 2.0, -10.0),
    }
    return m.get(pid, (0.0, 2.0, 0.0))

def generate_blocked_cells(map_seed: int):
    rng = random.Random(map_seed)
    blocked = set()
    for x in range(GRID_MIN, GRID_MAX + 1):
        for z in range(GRID_MIN, GRID_MAX + 1):
            boundary = (x == GRID_MIN or x == GRID_MAX or z == GRID_MIN or z == GRID_MAX)

            place = False
            if boundary:
                place = True
            else:
                if rng.random() < WALL_CHANCE and abs(x) > 5:
                    place = True

            if place:
                blocked.add((x, z))
    return blocked

def generate_coin_positions(coin_seed: int, blocked_cells: set):
    rng = random.Random(coin_seed)
    free_cells = []
    for x in range(GRID_MIN + 1, GRID_MAX):
        for z in range(GRID_MIN + 1, GRID_MAX):
            if (x, z) not in blocked_cells:
                free_cells.append((x, z))

    rng.shuffle(free_cells)
    chosen = free_cells[:COIN_COUNT]

    coins = {}
    for cid, (gx, gz) in enumerate(chosen):
        coins[cid] = (gx * CELL, 1.2, gz * CELL)
    return coins

def make_room():
    map_seed = random.randint(1, 10**9)
    coin_seed = random.randint(1, 10**9)
    blocked = generate_blocked_cells(map_seed)
    coin_positions = generate_coin_positions(coin_seed, blocked)

    return {
        "map_seed": map_seed,
        "coin_seed": coin_seed,
        "blocked": blocked,
        "coin_positions": coin_positions,  # cid -> (x,y,z)
        "collected": set(),
        "players": {},  # pid -> info
        "state": "WAITING",
        "start_ts": None,
        "winner": None,
    }

def assign_pid(room):
    for i in range(1, MAX_PLAYERS + 1):
        pid = f"p{i}"
        if pid not in room["players"]:
            return pid
    return None

def start_if_ready(room):
    if room["state"] != "PLAYING" and len(room["players"]) >= 2:
        room["state"] = "PLAYING"
        room["start_ts"] = now()
        room["winner"] = None

def time_left(room):
    if room["state"] != "PLAYING" or room["start_ts"] is None:
        return GAME_DURATION
    left = GAME_DURATION - int(now() - room["start_ts"])
    return max(0, left)

def pick_winner_by_score(room):
    best = None
    for p in room["players"].values():
        s = p.get("score", 0)
        if best is None or s > best[0]:
            best = (s, p.get("username", "UNKNOWN"))
    return best[1] if best else "UNKNOWN"

def cleanup_inactive(room):
    dead = []
    t = now()
    for pid, p in room["players"].items():
        if t - p["last_seen"] > INACTIVITY_TIMEOUT:
            dead.append(pid)
    for pid in dead:
        del room["players"][pid]

@app.post("/join_room")
def join_room():
    data = request.get_json(force=True) or {}
    username = str(data.get("username", "Guest")).strip()[:24]
    code = str(data.get("room_code", "")).strip()

    if not code:
        return jsonify({"status": "error"}), 400

    with lock:
        room = rooms.get(code)
        if room is None:
            room = make_room()
            rooms[code] = room
        else:
            cleanup_inactive(room)

        if len(room["players"]) >= MAX_PLAYERS:
            return jsonify({"status": "error"}), 200

        pid = assign_pid(room)
        if pid is None:
            return jsonify({"status": "error"}), 200

        sx, sy, sz = spawn_for_pid(pid)

        room["players"][pid] = {
            "username": username,
            "x": sx, "y": sy, "z": sz,
            "score": 0,
            "last_seen": now(),
            # REV3: last_pos = spawn (anti-teleport ilk tick'te bozmasın)
            "last_pos": (sx, sy, sz),
            "last_pos_ts": now(),
        }

        prev_state = room["state"]
        start_if_ready(room)
        status = "start" if (prev_state != "PLAYING" and room["state"] == "PLAYING") else "wait"

        return jsonify({
            "status": status,
            "pid": pid,
            "map_seed": room["map_seed"],
            "coin_seed": room["coin_seed"],
            "spawn": {"x": sx, "y": sy, "z": sz},
            "max_players": MAX_PLAYERS,
            "duration": GAME_DURATION
        })

@app.post("/update")
def update():
    data = request.get_json(force=True) or {}
    code = str(data.get("code", "")).strip()
    pid = data.get("pid")

    if not code or not pid:
        return jsonify({"status": "error"}), 400

    with lock:
        room = rooms.get(code)
        if room is None:
            return jsonify({"status": "KICKED"}), 200

        cleanup_inactive(room)

        if pid not in room["players"]:
            return jsonify({"status": "KICKED"}), 200

        p = room["players"][pid]

        # ---- Pozisyon + anti-teleport ----
        x = float(data.get("x", p["x"]))
        y = float(data.get("y", p["y"]))
        z = float(data.get("z", p["z"]))

        t = now()
        dt = max(0.001, t - p["last_pos_ts"])
        old_pos = p["last_pos"]
        new_pos = (x, y, z)

        speed = dist3(old_pos, new_pos) / dt
        if speed > MAX_SPEED_UNITS_PER_SEC:
            # çok hızlı => geri çek
            x, y, z = old_pos
            new_pos = old_pos

        p["x"], p["y"], p["z"] = x, y, z
        p["last_seen"] = t
        p["last_pos"] = new_pos
        p["last_pos_ts"] = t

        # ---- Oyun durumu ----
        if len(room["players"]) < 2:
            if room["state"] == "PLAYING":
                room["state"] = "WAITING"
                room["start_ts"] = None
        else:
            if room["state"] != "PLAYING":
                start_if_ready(room)

        # ---- Action (pickup) ----
        action = data.get("action")
        action_data = data.get("action_data") or {}
        picked_coin = None

        if room["state"] == "PLAYING" and action == "pickup":
            me_pos = (p["x"], p["y"], p["z"])

            def try_pick(cid: int):
                nonlocal picked_coin
                if cid in room["coin_positions"] and cid not in room["collected"]:
                    cpos = room["coin_positions"][cid]
                    if dist_xz(me_pos, cpos) <= PICKUP_RADIUS:
                        room["collected"].add(cid)
                        p["score"] += 1
                        picked_coin = cid
                        return True
                return False

            coin_id = None
            try:
                coin_id = int(action_data.get("coin_id"))
            except:
                coin_id = None

            ok = False
            if coin_id is not None:
                ok = try_pick(coin_id)

            # fallback: yarıçap içindeki en yakın coin
            if not ok:
                best = None
                best_d = 10**9
                for cid, cpos in room["coin_positions"].items():
                    if cid in room["collected"]:
                        continue
                    d = dist_xz(me_pos, cpos)
                    if d <= PICKUP_RADIUS and d < best_d:
                        best_d = d
                        best = cid
                if best is not None:
                    try_pick(best)

        # süre biterse game over
        if room["state"] == "PLAYING" and time_left(room) <= 0:
            room["state"] = "GAME_OVER"
            room["winner"] = pick_winner_by_score(room)

        # ---- Response ----
        players_payload = {}
        for opid, op in room["players"].items():
            players_payload[opid] = {
                "username": op["username"],
                "x": op["x"], "y": op["y"], "z": op["z"],
                "score": op["score"],
            }

        resp = {
            "status": room["state"],
            "time": time_left(room),
            "players": players_payload,
            "collected": sorted(list(room["collected"])),
            "picked": picked_coin if picked_coin is not None else -1,
        }

        if room["state"] == "GAME_OVER":
            if not room["winner"]:
                room["winner"] = pick_winner_by_score(room)
            resp["winner"] = room["winner"]

        return jsonify(resp)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)