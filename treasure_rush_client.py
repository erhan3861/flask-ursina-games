from ursina import *
from ursina.prefabs.first_person_controller import FirstPersonController
import requests, threading, time, random
from panda3d.core import WindowProperties

# ============================
#  Treasure Rush - CLIENT (REV3)
#  Fix: spawn serverdan gelir (anti-teleport uyumlu)
# ============================

app = Ursina(borderless=False)
window.size = window.fullscreen_size * 0.75

props = WindowProperties()
props.set_fixed_size(True)
base.win.request_properties(props)

# SERVER_URL = "http://127.0.0.1:5000"
# PythonAnywhere için:
SERVER_URL = "https://onlinepythondersim.pythonanywhere.com/"

session = requests.Session()

# ---- HARİTA AYARLARI (SERVER ile AYNI OLMALI) ----
GRID_MIN = -20
GRID_MAX = 19
CELL = 2
WALL_CHANCE = 0.10
COIN_COUNT = 40

PICKUP_RADIUS = 2.0
NEAR_GLOW_RADIUS = 6.0

# ---- Global state ----
username = f"Guest{random.randint(100,999)}"
current_room = ""
my_pid = ""
map_seed = None
coin_seed = None
spawn_pos = Vec3(0,2,0)

player = None
other_players = {}
walls = []
coins = {}
blocked_cells = set()

game_state = "LOBBY"

pickup_candidate_id = None
pickup_candidate_dist = None
last_sent_pickup_ts = 0.0
PICKUP_SEND_COOLDOWN = 0.12

server_collected = []
last_server_picked = -1

# ---- UI ----
bg = Entity(parent=camera.ui, model='quad', scale=(2,2), color=color.black, z=1)
title_txt = Text(text="TREASURE RUSH", origin=(0,0), scale=3, y=0.35, color=color.yellow, enabled=True)
status_txt = Text(text="Join a room to start", origin=(0,0), y=0.25, scale=1.5, enabled=True)

timer_txt = Text(text="", position=(0, 0.45), origin=(0,0), scale=2, enabled=False)
scoreboard_txt = Text(text="", position=(-0.87, 0.4), origin=(-0.5,0), scale=1.25, enabled=False)
debug_txt = Text(text="", position=(0.52, -0.45), scale=1.15, color=color.lime, enabled=False)
win_txt = Text(text="", origin=(0,0), scale=3, color=color.azure, enabled=False)

login_panel = WindowPanel(
    title="Login",
    content=(
        InputField(name="user", placeholder="Username (optional)"),
        Button(text="Play as Guest", color=color.azure, on_click=lambda: play_guest()),
    ),
    popup=False, enabled=True
)

lobby_panel = WindowPanel(
    title="Lobby",
    content=(
        InputField(name="code", placeholder="Room Code (e.g. 111)"),
        Button(text="Join Room", color=color.orange, on_click=lambda: join_room()),
        Text(text="Waiting...", enabled=False),
    ),
    popup=False, enabled=False
)

ground = Entity(model="plane", scale=(120,1,120), texture="grass", collider="box", enabled=False)
Sky(color=color.rgb(120,140,170))

def play_guest():
    global username
    entered = login_panel.content[0].text.strip()
    username = entered if entered else f"Guest{random.randint(100,999)}"
    login_panel.enabled = False
    lobby_panel.enabled = True
    status_txt.text = f"Hello {username}! Enter room code."
    status_txt.enabled = True

def reset_world():
    global player
    if player:
        destroy(player)
        player = None

    for w in walls:
        destroy(w)
    walls.clear()
    blocked_cells.clear()

    for c in coins.values():
        destroy(c)
    coins.clear()

    for e in other_players.values():
        destroy(e)
    other_players.clear()

    ground.enabled = False
    timer_txt.enabled = False
    scoreboard_txt.enabled = False
    debug_txt.enabled = False
    win_txt.enabled = False

def reset_to_lobby(message="Waiting..."):
    global current_room, my_pid, map_seed, coin_seed, game_state
    global pickup_candidate_id, pickup_candidate_dist, server_collected, last_server_picked

    current_room = ""
    my_pid = ""
    map_seed = None
    coin_seed = None
    game_state = "LOBBY"

    pickup_candidate_id = None
    pickup_candidate_dist = None
    server_collected = []
    last_server_picked = -1

    mouse.locked = False
    bg.enabled = True
    title_txt.enabled = True
    status_txt.enabled = True
    status_txt.text = message

    login_panel.enabled = False
    lobby_panel.enabled = True
    lobby_panel.content[2].text = "Waiting..."
    lobby_panel.content[2].enabled = False

    reset_world()

def join_room():
    global current_room, my_pid, map_seed, coin_seed, game_state, spawn_pos

    code = lobby_panel.content[0].text.strip()
    if not code:
        return

    lobby_panel.content[2].text = "Connecting..."
    lobby_panel.content[2].enabled = True

    try:
        r = session.post(
            f"{SERVER_URL}/join_room",
            json={"username": username, "room_code": code},
            timeout=5
        )
        data = r.json()

        if data.get("status") == "error":
            lobby_panel.content[2].text = "Error or Full"
            return

        current_room = code
        my_pid = data["pid"]
        map_seed = data["map_seed"]
        coin_seed = data["coin_seed"]

        sp = data.get("spawn", {"x":0,"y":2,"z":0})
        spawn_pos = Vec3(float(sp["x"]), float(sp["y"]), float(sp["z"]))

        start_game_world(map_seed, coin_seed, spawn_pos)

        game_state = "PLAYING" if data.get("status") == "start" else "WAITING"
        threading.Thread(target=network_loop, daemon=True).start()

    except Exception as e:
        lobby_panel.content[2].text = "Server Error"
        print("JOIN ERROR:", e)

def start_game_world(m_seed, c_seed, sp):
    global player
    lobby_panel.enabled = False
    bg.enabled = False
    title_txt.enabled = False
    status_txt.enabled = True

    ground.enabled = True
    generate_walls(m_seed)
    generate_coins(c_seed)

    if player:
        destroy(player)
    player = FirstPersonController(y=2, speed=14)
    mouse.locked = True

    # REV3: spawn serverdan gelir
    player.position = sp

    timer_txt.enabled = True
    scoreboard_txt.enabled = True
    debug_txt.enabled = True
    win_txt.enabled = False

def world_from_cell(gx, gz, y=1.2):
    return Vec3(gx * CELL, y, gz * CELL)

def generate_walls(seed):
    global blocked_cells
    rng = random.Random(seed)

    for w in walls:
        destroy(w)
    walls.clear()
    blocked_cells.clear()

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
                blocked_cells.add((x, z))
                walls.append(
                    Entity(
                        model="cube",
                        position=(x * CELL, 2, z * CELL),
                        scale=(CELL, 6, CELL),
                        texture="brick",
                        collider="box",
                    )
                )

def generate_coins(seed):
    rng = random.Random(seed)

    for c in coins.values():
        destroy(c)
    coins.clear()

    free_cells = []
    for x in range(GRID_MIN + 1, GRID_MAX):
        for z in range(GRID_MIN + 1, GRID_MAX):
            if (x, z) not in blocked_cells:
                free_cells.append((x, z))

    rng.shuffle(free_cells)
    chosen = free_cells[:COIN_COUNT]

    for cid, (gx, gz) in enumerate(chosen):
        pos = world_from_cell(gx, gz, y=1.2)
        coin = Entity(model="sphere", color=color.orange, scale=0.6, position=pos)
        coin.collider = "sphere"
        coins[cid] = coin

def apply_server_collected(collected_list):
    for cid in collected_list:
        if cid in coins and coins[cid].enabled:
            coins[cid].enabled = False

def render_scoreboard(players_dict):
    lines = ["SCOREBOARD"]
    arr = []
    for pid, info in players_dict.items():
        arr.append((info.get("score", 0), pid, info.get("username", pid)))
    arr.sort(reverse=True, key=lambda t: t[0])

    for score, pid, name in arr:
        me_mark = " (YOU)" if pid == my_pid else ""
        lines.append(f"{name}{me_mark}: {score}")
    scoreboard_txt.text = "\n".join(lines)

def ensure_other_player_entities(players_dict):
    for pid, info in players_dict.items():
        if pid == my_pid:
            continue
        if pid not in other_players:
            other_players[pid] = Entity(model="cube", color=color.azure, scale=(1, 2, 1), y=1, enabled=True)

    gone = [pid for pid in list(other_players.keys()) if pid not in players_dict]
    for pid in gone:
        destroy(other_players[pid])
        del other_players[pid]

def update_coin_glow_and_candidate():
    global pickup_candidate_id, pickup_candidate_dist

    if not player:
        pickup_candidate_id = None
        pickup_candidate_dist = None
        return

    nearest_id = None
    nearest_d = 10**9

    for cid, coin in coins.items():
        if not coin.enabled:
            continue

        dx = player.x - coin.x
        dz = player.z - coin.z
        d = (dx*dx + dz*dz) ** 0.5

        if d < nearest_d:
            nearest_d = d
            nearest_id = cid

        coin.color = color.yellow if d < NEAR_GLOW_RADIUS else color.orange
        coin.rotation_y += time.dt * 80

    pickup_candidate_id = None
    pickup_candidate_dist = None
    if nearest_id is not None:
        pickup_candidate_dist = nearest_d
        if nearest_d < PICKUP_RADIUS:
            pickup_candidate_id = nearest_id

def update():
    update_coin_glow_and_candidate()

    left_by_server = COIN_COUNT - len(server_collected) if server_collected is not None else 0
    near_info = ""
    if pickup_candidate_dist is not None:
        near_info = f" | NearD: {pickup_candidate_dist:.2f}"
        if pickup_candidate_id is not None:
            near_info += f" | Candidate: {pickup_candidate_id}"

    debug_txt.text = f"Coins left: {left_by_server} | Picked(last): {last_server_picked}{near_info}"

def input(key):
    if key == "escape" and player:
        mouse.locked = not mouse.locked

def network_loop():
    global game_state, server_collected, last_server_picked, last_sent_pickup_ts

    while current_room:
        try:
            if not player:
                time.sleep(0.1)
                continue

            action = None
            action_data = None

            if game_state == "PLAYING" and pickup_candidate_id is not None:
                if time.time() - last_sent_pickup_ts > PICKUP_SEND_COOLDOWN:
                    action = "pickup"
                    action_data = {"coin_id": int(pickup_candidate_id)}
                    last_sent_pickup_ts = time.time()

            payload = {
                "code": current_room,
                "pid": my_pid,
                "x": float(player.x),
                "y": float(player.y),
                "z": float(player.z),
                "action": action,
                "action_data": action_data,
            }

            r = session.post(f"{SERVER_URL}/update", json=payload, timeout=4)
            data = r.json()

            st = data.get("status", "WAITING")

            if st == "KICKED":
                invoke(reset_to_lobby, message="You were kicked or room expired.")
                break

            if st == "WAITING":
                game_state = "WAITING"
                status_txt.text = "Waiting for players..."
                status_txt.enabled = True
            elif st == "PLAYING":
                game_state = "PLAYING"
                status_txt.enabled = False
            elif st == "GAME_OVER":
                game_state = "GAME_OVER"
                status_txt.enabled = False
                winner = data.get("winner", "UNKNOWN")
                win_txt.text = f"{winner} WINS!"
                win_txt.enabled = True
                invoke(reset_to_lobby, message="Game over. Back to lobby.", delay=4)
                break

            timer_txt.text = f"TIME: {data.get('time', 0)}"

            players_dict = data.get("players", {})
            render_scoreboard(players_dict)
            ensure_other_player_entities(players_dict)

            # diğer oyuncu pozisyonları (sadece görsel)
            for pid, info in players_dict.items():
                if pid == my_pid:
                    continue
                e = other_players.get(pid)
                if e:
                    e.x = lerp(e.x, info.get("x", e.x), 0.5)
                    e.y = lerp(e.y, info.get("y", e.y), 0.5)
                    e.z = lerp(e.z, info.get("z", e.z), 0.5)

            server_collected = data.get("collected", [])
            apply_server_collected(server_collected)
            last_server_picked = data.get("picked", -1)

        except Exception as e:
            print("NET LOOP ERROR:", e)

        time.sleep(0.07)

app.run()
