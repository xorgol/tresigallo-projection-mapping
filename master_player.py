import os
import sys
import glob
import time
import re
import json
import socket
import struct
import subprocess
import threading
import webbrowser
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

# ==========================================
# CONFIGURATION
# ==========================================
BIDULE_IP = "127.0.0.1"

# Added 'duration' parameter for each video (in seconds, or "M:SS" string)
GROUPS = {
    "1": {"name": "Duomo",     "pattern": "duomo",     "port": 8000, "address": "/File_Player_duomo/Play", "duration": "2:06"},
    "2": {"name": "Chitarra",  "pattern": "chitarra",  "port": 8000, "address": "/File_Player_chitarra/Play", "duration": "3:27"},
    "3": {"name": "Moto",      "pattern": "moto",      "port": 8000, "address": "/File_Player_moto_malignano/Play", "duration": "2:50"},
    "4": {"name": "Campanini", "pattern": "campanini", "port": 8000, "address": "/Audio_File_Player_campanini/Play", "duration": "2:40"},
    "5": {"name": "Dialetto",  "pattern": "dialetto",  "port": 8000, "address": "/Audio_File_Player_dialetto/Play", "duration": "1:17"},
    "6": {"name": "Quadri",    "pattern": "quadri",    "port": 8000, "address": "/Audio_File_Player_quadri/Play", "duration": "2:48"},
    "7": {"name": "Schermi",    "pattern": "schermi",    "port": 8000, "address": "/Audio_File_Player_schermi/Play", "duration": "0:09"},
    "8": {"name": "Chitarra_Floor",  "pattern": "floor",  "port": 8000, "address": "/File_Player_chitarra/Play", "duration": "3:27"},
    "9": {"name": "Carol of the Bells", "pattern": "carol_of_the_bells", "port": 8000, "address": "/Audio_File_Player_carol_of_the_bells/Play", "duration": "3:37"},
    "10": {"name": "Hodie", "pattern": "hodie", "port": 8000, "address": "/Audio_File_Player_hodie/Play", "duration": "3:45"},
    "11": {"name": "Mamaliye", "pattern": "mamaliye", "port": 8000, "address": "/Audio_File_Player_mamaliye/Play", "duration": "3:10"},
    "12": {"name": "Migliori Anni", "pattern": "migliori_anni", "port": 8000, "address": "/Audio_File_Player_migliori_anni/Play", "duration": "5:20"},
    "13": {"name": "Nella Culla", "pattern": "nella_culla", "port": 8000, "address": "/Audio_File_Player_nella_culla/Play", "duration": "2:58"},
    "14": {"name": "Stand By Me", "pattern": "stand_by_me", "port": 8000, "address": "/Audio_File_Player_stand_by_me/Play", "duration": "3:21"},
    "15": {"name": "Corde Vocali - Jump 25", "pattern": "jump_25", "port": 8000, "address": "/Audio_File_Player_jump_25/Play", "duration": "4:31"},
    "16": {"name": "Corde Vocali - Jump 26", "pattern": "jump_26", "port": 8000, "address": "/Audio_File_Player_jump_26/Play", "duration": "2:49"},
    "17": {"name": "Corde Vocali - Stereo 05", "pattern": "stereo05", "port": 8000, "address": "/Audio_File_Player_stereo05/Play", "duration": "2:17"},
    "18": {"name": "Corde Vocali - Stereo 13", "pattern": "stereo13", "port": 8000, "address": "/Audio_File_Player_stereo13/Play", "duration": "3:27"},
    "19": {"name": "Corde Vocali - Stereo 19", "pattern": "stereo19", "port": 8000, "address": "/Audio_File_Player_stereo19/Play", "duration": "2:30"}
}

def get_screen_order():
    if len(sys.argv) > 4:
        order = [int(x) for x in sys.argv[1:5]]
        print(f"Using screen order from command line: {order}")
        return order
        
    try:
        dp_path = "/opt/homebrew/bin/displayplacer"
        out = subprocess.check_output([dp_path, "list"], text=True)
        
        # Hardware Persistent UUIDs corresponding to projectors in physical order (1 to 4):
        # Proj 1 (Pos 0)
        # Proj 2 (Pos 1)
        # Proj 3 (Pos 2)
        # Proj 4 (Pos 3)
        TARGET_UUIDS = [
            "210B3308-8B9C-4DEC-9A4C-A059EA5C9081",
            "6C253A64-6F43-4DAB-96E0-EE49B9192DE6",
            "2AB162DC-DE4B-40DF-BDC0-15CE1AD917E0",
            "132BAF8F-BB24-4944-861A-227FF84D3187"
        ]
        
        uuid_to_displayid = {}
        blocks = out.split("Persistent screen id:")[1:]
        for block in blocks:
            uuid = block.split('\n')[0].strip()
            ctx_match = re.search(r"Contextual screen id:\s*(\d+)", block)
            if ctx_match:
                uuid_to_displayid[uuid] = int(ctx_match.group(1))

        # Ask AppKit for the true NSScreen index mapping for each DisplayID
        swift_cmd = ['swift', '-e', r'import AppKit; for (i, s) in NSScreen.screens.enumerated() { if let d = s.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? CGDirectDisplayID { print("\(d):\(i)") } }']
        swift_out = subprocess.check_output(swift_cmd, text=True)
        
        displayid_to_mpv = {}
        for line in swift_out.strip().split('\n'):
            parts = line.strip().split(':')
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                displayid_to_mpv[int(parts[0])] = int(parts[1])

        uuid_to_mpv = {}
        for u, did in uuid_to_displayid.items():
            if did in displayid_to_mpv:
                uuid_to_mpv[u] = displayid_to_mpv[did]
                
        # 1. Primary: map directly by UUIDs
        if all(u in uuid_to_mpv for u in TARGET_UUIDS):
            order = [uuid_to_mpv[u] for u in TARGET_UUIDS]
            print(f"Auto-detected screen order from UUIDs: {order}")
            return order

        print("Falling back to default screen order [3, 1, 4, 2].")
        return [3, 1, 4, 2]
        
    except Exception as e:
        print(f"Failed to auto-detect screen order from displayplacer: {e}")
        return [3, 1, 4, 2]

SCREENS = get_screen_order()
SOCKET_PREFIX = "/tmp/mpv_master_socket_"
processes = []

playback_token = 0
current_playing_id = None
current_playing_elapsed = 0
current_playing_duration = 0
is_paused = False
active_playlist = []

# ==========================================
# OSC SENDER
# ==========================================
def pack_osc_string(s):
    s_bytes = s.encode('ascii')
    return s_bytes + (b'\0' * (4 - (len(s_bytes) % 4)))

def send_osc(ip, port, address, val):
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        msg = pack_osc_string(address) + pack_osc_string(',i') + struct.pack('>i', val)
        sock.sendto(msg, (ip, port))
        sock.close()
    except Exception:
        pass

def send_osc_float(ip, port, address, val):
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        msg = pack_osc_string(address) + pack_osc_string(',f') + struct.pack('>f', float(val))
        sock.sendto(msg, (ip, port))
        sock.close()
    except Exception:
        pass

# ==========================================
# MPV CONTROLLER
# ==========================================
def start_mpv_instances():
    for i in range(4):
        sock = f"{SOCKET_PREFIX}{i}"
        if os.path.exists(sock):
            try: os.remove(sock)
            except: pass
            
        cmd = [
            "mpv", "--idle=yes", "--force-window=yes",
            "--fullscreen", "--no-native-fs", "--no-border",
            f"--screen={SCREENS[i]}", f"--fs-screen={SCREENS[i]}",
            "--no-audio", "--keep-open", f"--input-ipc-server={sock}"
        ]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            processes.append(p)
        except Exception:
            print("ERROR: mpv is not installed or not in PATH!")
            sys.exit(1)

def send_mpv(sock_path, cmd):
    try:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(sock_path)
        client.sendall((json.dumps({"command": cmd}) + "\n").encode())
        client.close()
    except:
        pass

def get_files_for_group(pattern):
    suffixes = ["1e2", "3e4", "5e6", "7e8"]
    files = [None, None, None, None]
    
    for f in os.listdir('.'):
        fl = f.lower()
        if pattern.lower() in fl and f.endswith(".mp4"):
            for i, s in enumerate(suffixes):
                if s in fl:
                    files[i] = f
    return files

# ==========================================
# PLAYBACK TIMING LOGIC
# ==========================================
def parse_duration(dur_str):
    if not dur_str: return 0
    dur_str = str(dur_str)
    if ":" in dur_str:
        m, s = dur_str.split(":")
        return int(m) * 60 + int(s)
    return int(dur_str)

def play_group_internal(group_id):
    info = GROUPS[group_id]
    files = get_files_for_group(info["pattern"])
    
    if None in files:
        missing = [i+1 for i, x in enumerate(files) if x is None]
        return False, f"Missing videos for {info['name']}. (Missing screens: {missing})"
        
    for g in GROUPS.values():
        send_osc(BIDULE_IP, g["port"], g["address"], 0)
        
    for i in range(4):
        send_mpv(f"{SOCKET_PREFIX}{i}", ["loadfile", files[i]])
        send_mpv(f"{SOCKET_PREFIX}{i}", ["set_property", "pause", True])
        
    time.sleep(0.3)
    
    for i in range(4):
        send_mpv(f"{SOCKET_PREFIX}{i}", ["set_property", "pause", False])
        
    # Ensure Bidule starts from the beginning (since /Play 0 only pauses)
    base_name = info["address"].rsplit("/", 1)[0]
    seek_address = base_name + "/audiofile_seek"
    send_osc(BIDULE_IP, info["port"], seek_address, 0)
    
    # Play
    send_osc(BIDULE_IP, info["port"], info["address"], 1)
    return True, f"PLAYING: {info['name']}"

def run_playback_thread(group_ids, token):
    global current_playing_id, current_playing_elapsed, current_playing_duration
    for i, gid in enumerate(group_ids):
        if playback_token != token: return
        
        info = GROUPS[gid]
        success, msg = play_group_internal(gid)
        if not success:
            print(msg)
            continue
            
        dur = parse_duration(info.get("duration", "0:00"))
        current_playing_id = gid
        current_playing_duration = dur if dur > 0 else 0
        current_playing_elapsed = 0
        
        if dur > 0:
            while current_playing_elapsed < dur:
                if playback_token != token: return
                time.sleep(0.2)
                if not is_paused:
                    current_playing_elapsed += 0.2
        else:
            # If no duration is set and it's a playlist, default to 60s
            if len(group_ids) > 1:
                dur = 60
                current_playing_duration = dur
                while current_playing_elapsed < dur:
                    if playback_token != token: return
                    time.sleep(0.2)
                    if not is_paused:
                        current_playing_elapsed += 0.2
            else:
                # Single playback, play forever until stopped
                while playback_token == token:
                    time.sleep(0.2)
                    if not is_paused:
                        current_playing_elapsed += 0.2

    # Playlist finished
    if playback_token == token:
        stop_playback()

def start_playback_sequence(group_ids):
    global playback_token, is_paused, active_playlist
    playback_token += 1
    is_paused = False
    active_playlist = list(group_ids)
    
    if not group_ids:
        return "ERROR: No groups selected"
        
    t = threading.Thread(target=run_playback_thread, args=(group_ids, playback_token), daemon=True)
    t.start()
    
    if len(group_ids) == 1:
        return f"PLAYING: {GROUPS[group_ids[0]]['name']} (Duration: {GROUPS[group_ids[0]].get('duration', 'Infinite')})"
    return f"PLAYING SEQUENCE: {len(group_ids)} videos..."

def toggle_pause():
    global is_paused, current_playing_id
    if current_playing_id is None:
        return "ERROR: No video playing"
    
    is_paused = not is_paused
    
    # Pause/Unpause MPV
    for i in range(4):
        send_mpv(f"{SOCKET_PREFIX}{i}", ["set_property", "pause", is_paused])
        
    info = GROUPS[current_playing_id]
    
    # Tell Bidule to pause/play (sending 0 to /Play acts as a pause natively)
    send_osc(BIDULE_IP, info["port"], info["address"], 0 if is_paused else 1)
    
    return "PAUSED" if is_paused else "RESUMED"

def restart_video():
    global current_playing_elapsed, is_paused, current_playing_id
    if current_playing_id is None:
        return "ERROR: No video playing"
        
    # Send MPV to start, maintaining current pause state
    for i in range(4):
        send_mpv(f"{SOCKET_PREFIX}{i}", ["seek", 0, "absolute"])
        send_mpv(f"{SOCKET_PREFIX}{i}", ["set_property", "pause", is_paused])
        
    info = GROUPS[current_playing_id]
    
    # Restart Bidule audio using audiofile_seek
    base_name = info["address"].rsplit("/", 1)[0]
    seek_address = base_name + "/audiofile_seek"
        
    send_osc(BIDULE_IP, info["port"], seek_address, 0)
    
    # Maintain Bidule's play/pause state
    send_osc(BIDULE_IP, info["port"], info["address"], 0 if is_paused else 1)
    
    current_playing_elapsed = 0
    return "RESTARTED"

def stop_playback():
    global playback_token, current_playing_id, current_playing_elapsed, current_playing_duration, is_paused, active_playlist
    playback_token += 1 # Cancels any running thread
    current_playing_id = None
    current_playing_elapsed = 0
    current_playing_duration = 0
    is_paused = False
    active_playlist = []
    
    for i in range(4):
        send_mpv(f"{SOCKET_PREFIX}{i}", ["stop"])
    for info in GROUPS.values():
        send_osc(BIDULE_IP, info["port"], info["address"], 0)
    return "Stopped (Projectors are Black)"

# ==========================================
# WEB GUI SERVER
# ==========================================
def build_html():
    def get_item_html(gid, info):
        dur = info.get('duration', 'Infinite')
        return f"""
        <div class="item" id="g{gid}" data-id="{gid}">
            <div class="only-playlist" style="display: flex; flex-direction: column; gap: 5px; margin-right: 15px;">
                <button class="arr-btn" onclick="moveUp(this.closest('.item'))">▲</button>
                <button class="arr-btn" onclick="moveDown(this.closest('.item'))">▼</button>
            </div>
            
            <div style="flex: 1; text-align: left; padding-right: 15px;">
                <div class="item-title">▶ {info['name']}</div>
                <div class="item-dur">Duration: {dur}</div>
                <div class="progress-bg" id="prog-bg-{gid}">
                    <div class="progress-fill" id="prog-fill-{gid}"></div>
                    <div class="progress-text" id="prog-text-{gid}">0:00 / 0:00</div>
                </div>
            </div>
            
            <div style="display: flex; flex-direction: column; gap: 5px; min-width: 100px;">
                <button class="mini-play only-available" onclick="moveToPlaylist(this.closest('.item'))" style="background: #28a745;">➕ ADD</button>
                <button class="mini-play only-playlist" onclick="moveToAvailable(this.closest('.item'))" style="background: #dc3545;">❌ REMOVE</button>
                <button class="mini-play" onclick="playSingle('{gid}')">▶ PLAY NOW</button>
            </div>
        </div>
        """

    available_html = ""
    playlist_html = ""
    
    # Render items that are currently in the active playlist
    for gid in active_playlist:
        if gid in GROUPS:
            playlist_html += get_item_html(gid, GROUPS[gid])
            
    # Render the rest in the available pool
    for gid, info in GROUPS.items():
        if gid not in active_playlist:
            available_html += get_item_html(gid, info)
            
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
<title>Agora Master Controller</title>
<style>
    body {{ font-family: -apple-system, sans-serif; background: #121212; color: #fff; margin: 0; padding: 20px; text-align: center; }}
    h1 {{ font-weight: 300; letter-spacing: 2px; font-size: 1.5em; }}
    #status {{ color: #aaa; margin-bottom: 20px; font-size: 1.2em; height: 30px; }}
    .container {{ display: flex; gap: 20px; max-width: 1000px; margin: 0 auto; text-align: left; flex-direction: column; }}
    @media (min-width: 768px) {{
        .container {{ flex-direction: row; }}
        h1 {{ font-size: 2em; }}
    }}
    .col {{ flex: 1; background: #1e1e1e; padding: 15px; border-radius: 10px; border: 1px solid #333; }}
    h3 {{ margin-top: 0; color: #00d2ff; border-bottom: 1px solid #333; padding-bottom: 10px; }}
    .item {{ background: #2a2a2a; border: 1px solid #444; padding: 15px; margin-bottom: 10px; border-radius: 8px; display: flex; justify-content: space-between; align-items: center; user-select: none; transition: transform 0.2s; }}
    .item-title {{ font-size: 1.2em; font-weight: bold; pointer-events: none; }}
    .item-dur {{ color: #888; font-size: 0.9em; pointer-events: none; }}
    
    #available .only-playlist {{ display: none !important; }}
    #playlist .only-available {{ display: none !important; }}
    .arr-btn {{ background: #444; color: white; border: none; padding: 5px 12px; cursor: pointer; border-radius: 4px; font-size: 1.2em; }}
    .arr-btn:hover {{ background: #555; }}
    
    .progress-bg {{ background: #111; height: 12px; border-radius: 6px; margin-top: 8px; position: relative; overflow: hidden; display: none; }}
    .progress-fill {{ background: #00d2ff; height: 100%; width: 0%; transition: width 0.2s linear; }}
    .progress-text {{ position: absolute; right: 5px; top: -1px; font-size: 0.75em; color: #fff; font-family: monospace; }}
    
    .dropzone {{ min-height: 400px; }}
    .btn-play-all {{ background: #00d2ff; color: #000; padding: 15px; width: 100%; border: none; border-radius: 8px; font-size: 1.2em; font-weight: bold; cursor: pointer; margin-top: 20px; }}
    .btn-play-all:hover {{ background: #33dcff; }}
    .btn-stop {{ background: #d93838; color: #fff; padding: 15px; width: 100%; border: none; border-radius: 8px; font-size: 1.2em; font-weight: bold; cursor: pointer; margin-top: 20px; }}
    .btn-stop:hover {{ background: #ff4c4c; }}
    .mini-play {{ background: #444; color: #fff; border: none; padding: 8px 12px; border-radius: 5px; cursor: pointer; }}
    .mini-play:hover {{ background: #555; }}
    .btn-ctrl {{ padding: 15px; border: none; border-radius: 8px; font-size: 1.1em; font-weight: bold; cursor: pointer; }}
    .btn-ctrl:hover {{ filter: brightness(1.2); }}
</style>
</head>
<body>
    <h1>AGORA MASTER CONTROLLER</h1>
    <div id="status">Ready (Projectors are Black)</div>
    
    <div class="container">
        <div class="col">
            <h3>Available Videos</h3>
            <div id="available" class="dropzone">
                {available_html}
            </div>
        </div>
        
        <div class="col">
            <h3>Playlist (Drag here to arrange)</h3>
            <div id="playlist" class="dropzone">
                {playlist_html}
            </div>
            
            <div style="display: flex; gap: 10px; margin-top: 20px;">
                <button class="btn-ctrl" onclick="togglePause()" style="flex: 1; background: #e09f3e; color: #fff;">❚❚ PAUSE / PLAY</button>
                <button class="btn-ctrl" onclick="restartVideo()" style="flex: 1; background: #33a8ff; color: #fff;">↺ RESTART VIDEO</button>
            </div>
            
            <button class="btn-play-all" onclick="playPlaylist()" style="margin-top: 10px;">▶ START SEQUENCE</button>
            <button class="btn-stop" onclick="stopAll()">■ STOP ALL</button>
        </div>
    </div>

<script>
    function syncToServer() {{
        let ids = [...document.getElementById('playlist').querySelectorAll('.item')].map(item => item.dataset.id).join(',');
        fetch('/update_playlist?ids=' + ids);
    }}

    function moveUp(el) {{
        if (el.previousElementSibling) {{
            el.parentNode.insertBefore(el, el.previousElementSibling);
            syncToServer();
        }}
    }}
    function moveDown(el) {{
        if (el.nextElementSibling) {{
            el.parentNode.insertBefore(el.nextElementSibling, el);
            syncToServer();
        }}
    }}
    function moveToPlaylist(el) {{
        document.getElementById('playlist').appendChild(el);
        syncToServer();
    }}
    function moveToAvailable(el) {{
        document.getElementById('available').appendChild(el);
        syncToServer();
    }}

    function updateStatus(text) {{
        document.getElementById('status').innerText = text;
        document.getElementById('status').style.color = text.startsWith("ERROR") ? "#ff4c4c" : "#00d2ff";
    }}

    function playSingle(id) {{
        document.getElementById('status').innerText = "Loading...";
        fetch('/play?ids=' + id).then(r=>r.text()).then(updateStatus);
    }}

    function playPlaylist() {{
        const items = document.querySelectorAll('#playlist .item');
        const ids = Array.from(items).map(i => i.getAttribute('data-id')).join(',');
        if (!ids) {{ alert('Playlist is empty! Drag items from the left side.'); return; }}
        
        document.getElementById('status').innerText = "Starting Playlist...";
        fetch('/play?ids=' + ids).then(r=>r.text()).then(updateStatus);
    }}

    function stopAll() {{
        document.getElementById('status').innerText = "Stopping...";
        fetch('/stop').then(r=>r.text()).then(text => {{
            document.getElementById('status').innerText = text;
            document.getElementById('status').style.color = "#aaaaaa";
        }});
    }}
    
    function togglePause() {{
        fetch('/toggle_pause').then(r=>r.text()).then(updateStatus);
    }}
    
    function restartVideo() {{
        fetch('/restart').then(r=>r.text()).then(updateStatus);
    }}

    function formatTime(sec) {{
        sec = Math.floor(sec);
        let m = Math.floor(sec / 60);
        let s = sec % 60;
        return m + ":" + (s < 10 ? '0' : '') + s;
    }}

    setInterval(() => {{
        fetch('/status').then(r=>r.json()).then(data => {{
            // 1. Sync DOM if playlist changed on another device
            if (data && data.playlist) {{
                let currentDomIds = [...document.getElementById('playlist').querySelectorAll('.item')].map(item => item.dataset.id);
                if (JSON.stringify(currentDomIds) !== JSON.stringify(data.playlist)) {{
                    let playlistContainer = document.getElementById('playlist');
                    let availableContainer = document.getElementById('available');
                    
                    data.playlist.forEach(id => {{
                        let el = document.getElementById('g' + id);
                        if (el) playlistContainer.appendChild(el);
                    }});
                    
                    document.querySelectorAll('.item').forEach(el => {{
                        if (!data.playlist.includes(el.dataset.id)) {{
                            availableContainer.appendChild(el);
                        }}
                    }});
                }}
            }}
            
            // 2. Update progress bars
            document.querySelectorAll('.progress-bg').forEach(el => el.style.display = 'none');
            
            if (data && data.id) {{
                let bg = document.getElementById('prog-bg-' + data.id);
                let fill = document.getElementById('prog-fill-' + data.id);
                let txt = document.getElementById('prog-text-' + data.id);
                
                if (bg && fill && txt) {{
                    bg.style.display = 'block';
                    let pct = 0;
                    if (data.duration > 0) {{
                        pct = (data.elapsed / data.duration) * 100;
                    }}
                    fill.style.width = Math.min(pct, 100) + '%';
                    
                    let durStr = data.duration > 0 ? formatTime(data.duration) : "∞";
                    txt.innerText = formatTime(data.elapsed) + " / " + durStr;
                }}
            }}
        }}).catch(e => {{}});
    }}, 200);
</script>
</body>
</html>
"""

class PlayerHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        
        if path == "/":
            self.send_response(200)
            self.send_header("Content-type", "text/html")
            self.end_headers()
            self.wfile.write(build_html().encode('utf-8'))
            
        elif path == "/play":
            qs = parse_qs(parsed.query)
            ids_str = qs.get('ids', [''])[0]
            group_ids = [g for g in ids_str.split(',') if g in GROUPS]
            
            status = start_playback_sequence(group_ids)
            
            self.send_response(200)
            self.send_header("Content-type", "text/plain")
            self.end_headers()
            self.wfile.write(status.encode('utf-8'))
            
        elif path == "/update_playlist":
            global active_playlist
            qs = parse_qs(parsed.query)
            ids_str = qs.get('ids', [''])[0]
            if ids_str:
                active_playlist = [g for g in ids_str.split(',') if g in GROUPS]
            else:
                active_playlist = []
            self.send_response(200)
            self.send_header("Content-type", "text/plain")
            self.end_headers()
            self.wfile.write(b"OK")

        elif path == "/status":
            st = {
                "id": current_playing_id,
                "elapsed": current_playing_elapsed,
                "duration": current_playing_duration,
                "playlist": active_playlist
            }
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(st).encode('utf-8'))
            
        elif path == "/toggle_pause":
            status = toggle_pause()
            self.send_response(200)
            self.send_header("Content-type", "text/plain")
            self.end_headers()
            self.wfile.write(status.encode('utf-8'))
            
        elif path == "/restart":
            status = restart_video()
            self.send_response(200)
            self.send_header("Content-type", "text/plain")
            self.end_headers()
            self.wfile.write(status.encode('utf-8'))
            
        elif path == "/stop":
            status = stop_playback()
            self.send_response(200)
            self.send_header("Content-type", "text/plain")
            self.end_headers()
            self.wfile.write(status.encode('utf-8'))
            
        else:
            self.send_response(404)
            self.end_headers()
            
    def log_message(self, format, *args):
        pass # Suppress logging

def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except:
        return "127.0.0.1"

def run_server():
    server = HTTPServer(('0.0.0.0', 8080), PlayerHandler)
    server.serve_forever()

def main():
    print("Initializing Projectors...")
    start_mpv_instances()
    time.sleep(1)
    
    print("Starting local UI server...")
    server_thread = threading.Thread(target=run_server, daemon=True)
    server_thread.start()
    
    local_ip = get_local_ip()
    print("Opening Web UI on this computer...")
    webbrowser.open("http://127.0.0.1:8080")
    
    print("\n========================================================")
    print("📱 TO CONTROL FROM YOUR PHONE, OPEN THIS URL:")
    print(f"   http://{local_ip}:8080")
    print("========================================================\n")
    
    print("Master Controller is running! Do not close this terminal.")
    print("Press Ctrl+C to quit and close the projectors.\n")
    
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nShutting down...")
        
    stop_playback()
    for p in processes:
        p.terminate()

if __name__ == "__main__":
    main()
