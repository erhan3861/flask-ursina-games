# server.py
from flask import Flask, request, jsonify
import time, random, threading

app = Flask(__name__)

rooms = {}
lock = threading.Lock()

GAME_DURATION = 60          # saniye
INACTIVITY_TIMEOUT = 12     # saniye (kick / düşme algısı)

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

@app.post("/join_room")
def join_room():
    data = request.get_json(force=True) or {}
    username = data.get("username", "Guest")
    code = str(data.get("room_code", "")).strip()
    if not code:
        return jsonify({"status": "error"}), 400

    with lock:
        room = rooms.get(code)
        if room is None:
            room = make_room()
            rooms[code] = room

        # oda dolu mu?
        if "p1" in room["players"] and "p2" in room["players"]:
            return jsonify({"status": "error"}), 200

        pid = "p1" if "p1" not in room["players"] else "p2"
        room["players"][pid] = {
            "username": username,
            "x": 0.0, "y": 2.0, "z": 0.0,
            "last_seen": now(),
        }

        # 2. oyuncu geldiyse oyunu başlat
        if len(room["players"]) == 2:
            ensure_roles(room)
            room["state"] = "PLAYING"
            room["start_ts"] = now()
            status = "start"
        else:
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
        me["x"] = float(data.get("x", me["x"]))
        me["y"] = float(data.get("y", me["y"]))
        me["z"] = float(data.get("z", me["z"]))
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

        # inaktiflik kontrolü (karşı taraf düştüyse sen kazan)
        if now() - opp["last_seen"] > INACTIVITY_TIMEOUT and room["state"] == "PLAYING":
            mark_game_over(room, me["username"])

        # oyun rol ve süre
        ensure_roles(room)

        # tagged sinyali geldiyse (istemci yakaladım / yakalandım dedi)
        if room["state"] == "PLAYING" and bool(data.get("tagged", False)):
            my_role = room["roles"].get(pid, "runner")
            if my_role == "tagger":
                mark_game_over(room, me["username"])
            else:
                # runner "yakalandım" demişse tagger kazanır
                winner = opp["username"]
                mark_game_over(room, winner)

        # süre bitti mi?
        if room["state"] == "PLAYING" and time_left(room) <= 0:
            # süre biterse runner kazansın (tagger yakalayamadı)
            # runner kim?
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

        # kicked: istemcinin "KICKED" beklemesi için senaryoyu basit tutalım:
        # Eğer oda/oyuncu yoksa zaten üstte KICKED dönüyoruz.
        return jsonify(resp)

if __name__ == "__main__":
    # Lokal test: http://127.0.0.1:5000
    app.run(host="0.0.0.0", port=5000, debug=True)
