from flask import Flask, request, jsonify
import time, random, threading, math

app = Flask(__name__)
lock = threading.Lock()

# ============================
#  King of the Hill - SERVER (REV)
#  + Knockback / push
#  + Sprint toleransı (anti-teleport limiti yükseltildi)
# ============================

# ---- World config (CLIENT ile aynı olmalı) ----
GRID_MIN = -20
GRID_MAX = 19
CELL = 2
WALL_CHANCE = 0.10

HILL_RADIUS = 5.0
POINTS_PER_SEC = 1.0
MIN_PLAYERS_TO_START = 2
MAX_PLAYERS = 4

GAME_DURATION = 60
INACTIVITY_TIMEOUT = 30

# Sprint için tolerans (client speed 14 -> sprint 22)
MAX_SPEED_UNITS_PER_SEC = 45.0

# Knockback
MIN_SEP = 1.25        # oyuncuların minimum ayrılığı (XZ)
PUSH_FACTOR = 0.55    # itme şiddeti (0.3-0.8 arası güzel)

rooms = {}  # code -> room dict

def now():
    return time.time()

def dist3(a, b):
    return math.sqrt((a[0]-b[0])**2 + (a[1]-b[1])**2 + (a[2]-b[2])**2)

def dist_xz(a, b):
    return math.sqrt((a[0]-b[0])**2 + (a[2]-b[2])**2)

def spawn_for_pid(pid: str):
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
            place = boundary or (rng.random() < WALL_CHANCE and abs(x) > 5)
            if place:
                blocked.add((x, z))
    return blocked

def generate_hills(hill_seed: int, blocked_cells: set):
    rng = random.Random(hill_seed)
    hill_count = rng.randint(1, 3)

    free_cells = []
    for x in range(GRID_MIN + 1, GRID_MAX):
        for z in range(GRID_MIN + 1, GRID_MAX):
            if (x, z) not in blocked_cells:
                free_cells.append((x, z))

    rng.shuffle(free_cells)
    chosen = free_cells[:hill_count]

    hills = []
    for gx, gz in chosen:
        hills.append((gx * CELL, 0.0, gz * CELL))
    return hills

def make_room():
    map_seed = random.randint(1, 10**9)
    hill_seed = random.randint(1, 10**9)
    blocked = generate_blocked_cells(map_seed)
    hills = generate_hills(hill_seed, blocked)

    return {
        "map_seed": map_seed,
        "hill_seed": hill_seed,
        "blocked": blocked,
        "hills": hills,
        "players": {},
        "state": "WAITING",
        "start_ts": None,
        "last_score_ts": None,
        "winner": None,
        "hill_status": [],
    }

def assign_pid(room):
    for i in range(1, MAX_PLAYERS + 1):
        pid = f"p{i}"
        if pid not in room["players"]:
            return pid
    return None

def cleanup_inactive(room):
    t = now()
    dead = []
    for pid, p in room["players"].items():
        if t - p["last_seen"] > INACTIVITY_TIMEOUT:
            dead.append(pid)
    for pid in dead:
        del room["players"][pid]

def start_if_ready(room):
    if room["state"] != "PLAYING" and len(room["players"]) >= MIN_PLAYERS_TO_START:
        room["state"] = "PLAYING"
        room["start_ts"] = now()
        room["last_score_ts"] = room["start_ts"]
        room["winner"] = None

def time_left(room):
    if room["state"] != "PLAYING" or room["start_ts"] is None:
        return GAME_DURATION
    left = GAME_DURATION - int(now() - room["start_ts"])
    return max(0, left)

def pick_winner(room):
    best = None
    for p in room["players"].values():
        s = p.get("score", 0.0)
        if best is None or s > best[0]:
            best = (s, p.get("username", "UNKNOWN"))
    return best[1] if best else "UNKNOWN"

def score_step(room):
    if room["state"] != "PLAYING":
        return

    t = now()
    if room["last_score_ts"] is None:
        room["last_score_ts"] = t
        return

    dt = t - room["last_score_ts"]
    if dt <= 0:
        return

    status_list = []
    for idx, hpos in enumerate(room["hills"]):
        inside = []
        for pid, p in room["players"].items():
            me = (p["x"], p["y"], p["z"])
            if dist_xz(me, hpos) <= HILL_RADIUS:
                inside.append(pid)

        if len(inside) == 1:
            owner = inside[0]
            room["players"][owner]["score"] += dt * POINTS_PER_SEC
            status_list.append({"i": idx, "owner": owner, "contested": False, "inside": inside})
        elif len(inside) > 1:
            status_list.append({"i": idx, "owner": None, "contested": True, "inside": inside})
        else:
            status_list.append({"i": idx, "owner": None, "contested": False, "inside": inside})

    room["hill_status"] = status_list
    room["last_score_ts"] = t

def resolve_knockback(room):
    """
    Server-authoritative itiş: oyuncular çok yaklaştıysa birbirini iter.
    Anti-teleport bozulmasın diye last_pos güncellenir.
    """
    pids = list(room["players"].keys())
    if len(pids) < 2:
        return

    # birkaç iterasyon küçük düzeltme
    for _ in range(2):
        for i in range(len(pids)):
            for j in range(i + 1, len(pids)):
                a = room["players"][pids[i]]
                b = room["players"][pids[j]]

                dx = b["x"] - a["x"]
                dz = b["z"] - a["z"]
                d = math.sqrt(dx*dx + dz*dz)

                if d < 1e-6:
                    # üst üste: küçük rastgele yön
                    ang = random.random() * math.tau
                    dx, dz = math.cos(ang), math.sin(ang)
                    d = 1.0

                if d < MIN_SEP:
                    nx, nz = dx / d, dz / d
                    overlap = (MIN_SEP - d)
                    push = overlap * 0.5 * PUSH_FACTOR

                    a["x"] -= nx * push
                    a["z"] -= nz * push
                    b["x"] += nx * push
                    b["z"] += nz * push

    # last_pos'u server düzeltmesine eşitle (anti-teleport uyumu)
    t = now()
    for pid in pids:
        p = room["players"][pid]
        p["last_pos"] = (p["x"], p["y"], p["z"])
        p["last_pos_ts"] = t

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
            "score": 0.0,
            "last_seen": now(),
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
            "hill_seed": room["hill_seed"],
            "hill_radius": HILL_RADIUS,
            "spawn": {"x": sx, "y": sy, "z": sz},
            "duration": GAME_DURATION,
            "max_players": MAX_PLAYERS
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

        # --- pozisyon güncelle + anti-teleport ---
        x = float(data.get("x", p["x"]))
        y = float(data.get("y", p["y"]))
        z = float(data.get("z", p["z"]))

        t = now()
        dt = max(0.001, t - p["last_pos_ts"])
        old_pos = p["last_pos"]
        new_pos = (x, y, z)

        speed = dist3(old_pos, new_pos) / dt
        if speed > MAX_SPEED_UNITS_PER_SEC:
            x, y, z = old_pos
            new_pos = old_pos

        p["x"], p["y"], p["z"] = x, y, z
        p["last_seen"] = t
        p["last_pos"] = new_pos
        p["last_pos_ts"] = t

        # --- start/stop ---
        if len(room["players"]) < MIN_PLAYERS_TO_START:
            if room["state"] == "PLAYING":
                room["state"] = "WAITING"
                room["start_ts"] = None
                room["last_score_ts"] = None
        else:
            if room["state"] != "PLAYING" and room["state"] != "GAME_OVER":
                start_if_ready(room)

        # --- knockback ---
        resolve_knockback(room)

        # --- scoring ---
        score_step(room)

        # süre bitti mi?
        if room["state"] == "PLAYING" and time_left(room) <= 0:
            room["state"] = "GAME_OVER"
            room["winner"] = pick_winner(room)

        # response
        players_payload = {}
        for opid, op in room["players"].items():
            players_payload[opid] = {
                "username": op["username"],
                "x": op["x"], "y": op["y"], "z": op["z"],
                "score": int(op["score"]),
            }

        resp = {
            "status": room["state"],
            "time": time_left(room),
            "players": players_payload,
            "hill_status": room.get("hill_status", []),
        }

        if room["state"] == "GAME_OVER":
            resp["winner"] = room["winner"] or pick_winner(room)

        return jsonify(resp)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
