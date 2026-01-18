from flask import Flask, request, jsonify
from flask_cors import CORS
import time, random, threading

app = Flask(__name__)
CORS(app)  # Geliştirme için tüm originlere izin verir. Prod'da kısıtlayın.

rooms = {}
lock = threading.Lock()

GAME_DURATION = 60          # saniye
INACTIVITY_TIMEOUT = 12     # saniye (düşme/afk algısı)
CLEAN_INTERVAL = 3          # saniye (oda temizleme döngüsü)

def now():
    return time.time()

def make_room(seed=None):
    return {
        "seed": seed if seed is not None else random.randint(1, 10**9),
        "players": {},          # pid -> {"username","x","y","z","last_seen"}
        "roles": {},            # pid -> "tagger"/"runner"
        "state": "WAITING",     # WAITING/PLAYING/GAME_OVER
        "start_ts": None,
        "winner": None,
    }

def other_pid(pid):
    return "p2" if pid == "p1" else "p1"

def ensure_roles(room):
    # 2 oyuncu varsa roller belirle
    if len(room["players"]) == 2 and not room["roles"]:
        if random.random() < 0.5:
            room["roles"] = {"p1": "tagger", "p2": "runner"}
        else:
            room["roles"] = {"p1": "runner", "p2": "tagger"}

def time_left(room):
    if room["state"] != "PLAYING" or room["start_ts"] is None:
        return GAME_DURATION
    left = GAME_DURATION - int(now() - room["start_ts"])
    return max(0, left)

def mark_game_over(room, winner_name):
    room["state"] = "GAME_OVER"
    room["winner"] = winner_name

def cleanup_loop():
    while True:
        time.sleep(CLEAN_INTERVAL)
        with lock:
            dead_rooms = []
            for code, room in list(rooms.items()):
                # inaktif oyuncuları kaldır
                inactive = []
                for pid, p in list(room["players"].items()):
                    if now() - p["last_seen"] > INACTIVITY_TIMEOUT:
                        inactive.append(pid)

                for pid in inactive:
                    room["players"].pop(pid, None)
                    room["roles"].pop(pid, None)

                # oyun oynanıyorken biri düştüyse kazananı belirle
                if room["state"] == "PLAYING":
                    if len(room["players"]) == 1:
                        remaining_pid = next(iter(room["players"].keys()))
                        mark_game_over(room, room["players"][remaining_pid]["username"])
                    elif len(room["players"]) == 0:
                        room["state"] = "WAITING"
                        room["roles"] = {}
                        room["start_ts"] = None
                        room["winner"] = None

                # oda tamamen boşsa sil
                if len(room["players"]) == 0 and room["state"] != "PLAYING":
                    dead_rooms.append(code)

            for code in dead_rooms:
                rooms.pop(code, None)

# Temizleyiciyi başlat
threading.Thread(target=cleanup_loop, daemon=True).start()

@app.get("/health")
def health():
    return jsonify({"status": "ok"})

@app.post("/join_room")
def join_room():
    data = request.get_json(force=True) or {}
    username = str(data.get("username", "Guest")).strip() or "Guest"
    code = str(data.get("room_code", "")).strip()
    if not code:
        return jsonify({"status": "error", "message": "room_code required"}), 400

    with lock:
        room = rooms.get(code)
        if room is None:
            room = make_room()
            rooms[code] = room

        # oda dolu mu?
        if "p1" in room["players"] and "p2" in room["players"]:
            return jsonify({"status": "error", "message": "room full"}), 200

        pid = "p1" if "p1" not in room["players"] else "p2"
        room["players"][pid] = {
            "username": username,
            "x": 0.0, "y": 2.0, "z": 0.0,
            "last_seen": now(),
        }

        # 2. oyuncu geldiyse oyunu başlat
        if len(room["players"]) == 2:
            room["roles"] = {}  # yeni eşleşmede roller sıfırlansın
            ensure_roles(room)
            room["state"] = "PLAYING"
            room["start_ts"] = now()
            room["winner"] = None
            status = "start"
        else:
            room["state"] = "WAITING"
            room["start_ts"] = None
            room["winner"] = None
            status = "wait"

        return jsonify({"status": status, "pid": pid, "seed": room["seed"]})

@app.post("/update")
def update():
    data = request.get_json(force=True) or {}
    code = str(data.get("code", "")).strip()
    pid = data.get("pid")
    if not code or pid not in ("p1", "p2"):
        return jsonify({"status": "error"}), 400

    with lock:
        room = rooms.get(code)
        if room is None or pid not in room["players"]:
            return jsonify({"status": "KICKED"}), 200

        me = room["players"][pid]
        # pozisyon güncelle
        try:
            me["x"] = float(data.get("x", me["x"]))
            me["y"] = float(data.get("y", me["y"]))
            me["z"] = float(data.get("z", me["z"]))
        except Exception:
            pass
        me["last_seen"] = now()

        oppid = other_pid(pid)
        opp = room["players"].get(oppid)

        # karşı oyuncu yoksa bekle
        if opp is None:
            return jsonify({
                "status": "WAITING",
                "time": GAME_DURATION,
                "role": "runner",
                "opp_role": "runner",
                "opp_x": 0, "opp_y": 0, "opp_z": 0
            })

        # roller
        ensure_roles(room)

        # tagged sinyali (istemci yakaladım / yakalandım dedi)
        if room["state"] == "PLAYING" and bool(data.get("tagged", False)):
            my_role = room["roles"].get(pid, "runner")
            if my_role == "tagger":
                mark_game_over(room, me["username"])
            else:
                # runner "yakalandım" derse tagger kazanır
                mark_game_over(room, opp["username"])

        # süre bitti mi?
        if room["state"] == "PLAYING" and time_left(room) <= 0:
            runner_pid = "p1" if room["roles"].get("p1") == "runner" else "p2"
            mark_game_over(room, room["players"][runner_pid]["username"])

        status = room["state"]
        my_role = room["roles"].get(pid, "runner")
        opp_role = room["roles"].get(oppid, "runner")

        resp = {
            "status": status,
            "time": time_left(room),
            "role": my_role,
            "opp_role": opp_role,
            "opp_x": opp["x"],
            "opp_y": opp["y"],
            "opp_z": opp["z"],
        }
        if status == "GAME_OVER":
            resp["winner"] = room["winner"]

        return jsonify(resp)

if __name__ == "__main__":
    # Lokal: http://127.0.0.1:5000
    app.run(host="0.0.0.0", port=5000, debug=True)
