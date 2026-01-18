from ursina import *
from ursina.prefabs.first_person_controller import FirstPersonController
import requests, threading, time, random
from panda3d.core import WindowProperties

# ============================
#  King of the Hill - CLIENT (REV)
#  + Shift sprint
#  + Mini-map (top-right)
# ============================

app = Ursina(borderless=False)
window.size = window.fullscreen_size * 0.75

props = WindowProperties()
props.set_fixed_size(True)
base.win.request_properties(props)

SERVER_URL = "http://127.0.0.1:5000"
# PythonAnywhere:
# SERVER_URL = "https://<senin_app>.pythonanywhere.com"

session = requests.Session()

# ---- World config (SERVER ile aynı) ----
GRID_MIN = -20
GRID_MAX = 19
CELL = 2
WALL_CHANCE = 0.10

DEFAULT_HILL_RADIUS = 5.0

# movement
WALK_SPEED = 14
SPRINT_SPEED = 22

# world bounds for minimap
WORLD_MIN_X = GRID_MIN * CELL
WORLD_MAX_X = GRID_MAX * CELL
WORLD_MIN_Z = GRID_MIN * CELL
WORLD_MAX_Z = GRID_MAX * CELL

# ---- State ----
username = f"Guest{random.randint(100,999)}"
current_room = ""
my_pid = ""

map_seed = None
hill_seed = None
hill_radius = DEFAULT_HILL_RADIUS
spawn_pos = Vec3(0,2,0)

player = None
walls = []
blocked_cells = set()
other_players = {}  # pid -> Entity
hills = []          # ring entities

game_state = "LOBBY"
net_data = None

# ---- UI ----
bg = Entity(parent=camera.ui, model='quad', scale=(2,2), color=color.black, z=1)
title_txt = Text(text="KING OF THE HILL", origin=(0,0), scale=3, y=0.35, color=color.yellow, enabled=True)
status_txt = Text(text="Join a room to start", origin=(0,0), y=0.25, scale=1.5, enabled=True)

timer_txt = Text(text="", position=(0, 0.45), origin=(0,0), scale=2, enabled=False)
scoreboard_txt = Text(text="", position=(-0.87, 0.4), origin=(-0.5,0), scale=1.25, enabled=False)
hill_txt = Text(text="", position=(0.55, 0.35), origin=(0,0), scale=1.1, enabled=False)
debug_txt = Text(text="", position=(0.55, -0.45), scale=1.0, color=color.lime, enabled=False)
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

# ---- MINI MAP UI ----
minimap_panel = Entity(
    parent=camera.ui,
    model='quad',
    color=color.rgba(0,0,0,140),
    scale=(0.33, 0.33),
    position=(0.72, 0.24),
    z=-0.2,
    enabled=False
)
minimap_border = Entity(
    parent=camera.ui,
    model='quad',
    color=color.rgba(255,255,255,60),
    scale=(0.335, 0.335),
    position=(0.72, 0.24),
    z=-0.21,
    enabled=False
)
minimap_label = Text(text="MAP", parent=camera.ui, position=(0.60, 0.40), scale=1.0, color=color.white, enabled=False)

minimap_player_dots = {}   # pid -> Entity (ui)
minimap_hill_dots = []     # index aligned with hills

def mm_world_to_ui(wx, wz):
    # normalize 0..1
    nx = (wx - WORLD_MIN_X) / (WORLD_MAX_X - WORLD_MIN_X)
    nz = (wz - WORLD_MIN_Z) / (WORLD_MAX_Z - WORLD_MIN_Z)

    # center -0.5..0.5
    ux = (nx - 0.5) * minimap_panel.scale_x
    uy = (nz - 0.5) * minimap_panel.scale_y

    return Vec3(minimap_panel.x + ux, minimap_panel.y + uy, minimap_panel.z - 0.01)

def mm_clear():
    for d in minimap_player_dots.values():
        destroy(d)
    minimap_player_dots.clear()

    for h in minimap_hill_dots:
        destroy(h)
    minimap_hill_dots.clear()

def mm_build_hills():
    # hills list already created in world; create their UI dots
    mm_clear()
    for ring in hills:
        dot = Entity(parent=camera.ui, model='circle', scale=0.020, color=color.rgba(200,200,200,220), enabled=True)
        minimap_hill_dots.append(dot)

def mm_update(players_dict, hill_status):
    # players dots
    for pid, info in players_dict.items():
        if pid not in minimap_player_dots:
            minimap_player_dots[pid] = Entity(parent=camera.ui, model='circle', scale=0.016, enabled=True)

        dot = minimap_player_dots[pid]
        dot.color = color.lime if pid == my_pid else color.azure
        dot.position = mm_world_to_ui(info.get("x",0.0), info.get("z",0.0))

    # remove gone
    gone = [pid for pid in list(minimap_player_dots.keys()) if pid not in players_dict]
    for pid in gone:
        destroy(minimap_player_dots[pid])
        del minimap_player_dots[pid]

    # hills dots (position + color)
    for i, ring in enumerate(hills):
        if i >= len(minimap_hill_dots):
            continue
        minimap_hill_dots[i].position = mm_world_to_ui(ring.x, ring.z)

    # recolor hills based on server status
    for st in hill_status:
        i = st.get("i", 0)
        if i < 0 or i >= len(minimap_hill_dots):
            continue
        owner = st.get("owner")
        contested = st.get("contested", False)

        if contested:
            minimap_hill_dots[i].color = color.yellow
        else:
            if owner is None:
                minimap_hill_dots[i].color = color.white
            else:
                minimap_hill_dots[i].color = color.lime if owner == my_pid else color.red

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

    for e in other_players.values():
        destroy(e)
    other_players.clear()

    for h in hills:
        destroy(h)
    hills.clear()

    mm_clear()

    ground.enabled = False
    timer_txt.enabled = False
    scoreboard_txt.enabled = False
    hill_txt.enabled = False
    debug_txt.enabled = False
    win_txt.enabled = False

    minimap_panel.enabled = False
    minimap_border.enabled = False
    minimap_label.enabled = False

def reset_to_lobby(message="Waiting..."):
    global current_room, my_pid, map_seed, hill_seed, net_data, game_state
    current_room = ""
    my_pid = ""
    map_seed = None
    hill_seed = None
    net_data = None
    game_state = "LOBBY"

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
    global current_room, my_pid, map_seed, hill_seed, hill_radius, spawn_pos, game_state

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
        hill_seed = data["hill_seed"]
        hill_radius = float(data.get("hill_radius", DEFAULT_HILL_RADIUS))

        sp = data.get("spawn", {"x":0,"y":2,"z":0})
        spawn_pos = Vec3(float(sp["x"]), float(sp["y"]), float(sp["z"]))

        start_world(map_seed, hill_seed, spawn_pos)

        game_state = "PLAYING" if data.get("status") == "start" else "WAITING"
        threading.Thread(target=network_loop, daemon=True).start()

    except Exception as e:
        lobby_panel.content[2].text = "Server Error"
        print("JOIN ERROR:", e)

def start_world(m_seed, h_seed, sp):
    global player
    lobby_panel.enabled = False
    bg.enabled = False
    title_txt.enabled = False
    status_txt.enabled = True

    ground.enabled = True
    generate_walls(m_seed)
    generate_hills(h_seed)

    if player:
        destroy(player)
    player = FirstPersonController(y=2, speed=WALK_SPEED)
    player.position = sp
    mouse.locked = True

    timer_txt.enabled = True
    scoreboard_txt.enabled = True
    hill_txt.enabled = True
    debug_txt.enabled = True
    win_txt.enabled = False

    minimap_panel.enabled = True
    minimap_border.enabled = True
    minimap_label.enabled = True
    mm_build_hills()

def generate_walls(seed):
    rng = random.Random(seed)

    for w in walls:
        destroy(w)
    walls.clear()
    blocked_cells.clear()

    for x in range(GRID_MIN, GRID_MAX + 1):
        for z in range(GRID_MIN, GRID_MAX + 1):
            boundary = (x == GRID_MIN or x == GRID_MAX or z == GRID_MIN or z == GRID_MAX)
            place = boundary or (rng.random() < WALL_CHANCE and abs(x) > 5)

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

def generate_hills(seed):
    rng = random.Random(seed)
    hill_count = rng.randint(1, 3)

    free_cells = []
    for x in range(GRID_MIN + 1, GRID_MAX):
        for z in range(GRID_MIN + 1, GRID_MAX):
            if (x, z) not in blocked_cells:
                free_cells.append((x, z))

    rng.shuffle(free_cells)
    chosen = free_cells[:hill_count]

    for h in hills:
        destroy(h)
    hills.clear()

    for (gx, gz) in chosen:
        x = gx * CELL
        z = gz * CELL

        ring = Entity(
            model=Cylinder(64, height=0.1, thickness=0.2),
            position=(x, 0.05, z),
            scale=(hill_radius * 2, 0.1, hill_radius * 2),
            color=color.rgba(200, 200, 200, 140),
            texture="shore",
            collider=None
        )
        Entity(
            parent=ring,
            model=Cylinder(64, height=6, thickness=0.25),
            position=(0, 3, 0),
            scale=(0.25, 6, 0.25),
            color=color.rgba(220, 220, 220, 140),
            texture="brick",
            collider=None
        )
        hills.append(ring)

def render_scoreboard(players_dict):
    arr = []
    for pid, info in players_dict.items():
        arr.append((info.get("score", 0), pid, info.get("username", pid)))
    arr.sort(reverse=True, key=lambda t: t[0])

    lines = ["SCOREBOARD"]
    for score, pid, name in arr:
        me_mark = " (YOU)" if pid == my_pid else ""
        lines.append(f"{name}{me_mark}: {score}")
    scoreboard_txt.text = "\n".join(lines)

def ensure_other_players(players_dict):
    for pid, info in players_dict.items():
        if pid == my_pid:
            continue
        if pid not in other_players:
            other_players[pid] = Entity(model="cube", color=color.azure, scale=(1,2,1), y=1, enabled=True)

    gone = [pid for pid in list(other_players.keys()) if pid not in players_dict]
    for pid in gone:
        destroy(other_players[pid])
        del other_players[pid]

def apply_hill_status(hill_status):
    lines = ["HILLS"]
    for st in hill_status:
        i = st.get("i", 0)
        owner = st.get("owner")
        contested = st.get("contested", False)
        inside = st.get("inside", [])

        if i < 0 or i >= len(hills):
            continue

        ring = hills[i]

        if contested:
            ring.color = color.rgba(255, 215, 0, 140)
            lines.append(f"H{i+1}: CONTESTED ({len(inside)})")
        else:
            if owner is None:
                ring.color = color.rgba(200, 200, 200, 140)
                lines.append(f"H{i+1}: NEUTRAL")
            else:
                if owner == my_pid:
                    ring.color = color.rgba(120, 255, 160, 160)
                    lines.append(f"H{i+1}: YOU")
                else:
                    ring.color = color.rgba(255, 120, 140, 160)
                    lines.append(f"H{i+1}: {owner}")

    hill_txt.text = "\n".join(lines)

def update():
    # Shift sprint
    if player:
        player.speed = SPRINT_SPEED if held_keys['shift'] else WALK_SPEED

    # network snapshot uygula
    global net_data, game_state
    if not net_data:
        return

    data = net_data
    st = data.get("status", "WAITING")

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

    timer_txt.text = f"TIME: {data.get('time', 0)}"

    players_dict = data.get("players", {})
    render_scoreboard(players_dict)
    ensure_other_players(players_dict)

    # diğer oyuncuların pozisyonları
    for pid, info in players_dict.items():
        if pid == my_pid:
            continue
        e = other_players.get(pid)
        if e:
            e.x = lerp(e.x, info.get("x", e.x), 0.5)
            e.y = lerp(e.y, info.get("y", e.y), 0.5)
            e.z = lerp(e.z, info.get("z", e.z), 0.5)

    hill_status = data.get("hill_status", [])
    apply_hill_status(hill_status)

    # minimap update
    if minimap_panel.enabled:
        mm_update(players_dict, hill_status)

    debug_txt.text = f"Players: {len(players_dict)} | Hills: {len(hills)} | Sprint: {'ON' if held_keys['shift'] else 'OFF'}"

def input(key):
    if key == "escape" and player:
        mouse.locked = not mouse.locked

def network_loop():
    global net_data
    while current_room:
        try:
            if not player:
                time.sleep(0.1)
                continue

            payload = {
                "code": current_room,
                "pid": my_pid,
                "x": float(player.x),
                "y": float(player.y),
                "z": float(player.z),
            }

            r = session.post(f"{SERVER_URL}/update", json=payload, timeout=4)
            net_data = r.json()

            if net_data.get("status") == "KICKED":
                invoke(reset_to_lobby, message="Kicked / room expired.")
                break

        except Exception as e:
            print("NET LOOP ERROR:", e)

        time.sleep(0.07)

app.run()
