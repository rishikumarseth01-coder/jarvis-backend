import os
import sys

os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
    "--disable-gpu --disable-software-rasterizer --disable-gpu-compositing --log-level=3"
)
os.environ["QT_LOGGING_RULES"] = "qt.webenginecontext.debug=false;qt.qpa.window=false"

import time
import json
import base64
import sqlite3
import shutil
import asyncio
import tempfile
import subprocess
import webbrowser
import threading
import math
import re
import urllib.parse
from collections import Counter
from io import BytesIO
from datetime import datetime
import numpy as np
import requests
import psutil
import pyautogui
import pyperclip
import speech_recognition as sr
import pyttsx3
import pygame
from PIL import Image, ImageGrab
from groq import Groq

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

try:
    from ddgs import DDGS
except ImportError:
    from duckduckgo_search import DDGS

import wikipedia

from PyQt6.QtCore import QEvent, QUrl, Qt, QObject, QTimer, QPoint, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QApplication, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QFileDialog
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEngineSettings
from PyQt6.QtWebChannel import QWebChannel

os.chdir(os.path.dirname(os.path.abspath(__file__)))

try:
    pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=512)
except Exception:
    pass

# ---------------- CONFIGURATION ----------------
GROQ_API_KEY = os.getenv("GROQ_API_KEY") or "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"
groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

def get_groq_client() -> Groq:
    if groq_client is None:
        raise RuntimeError("GROQ_API_KEY is not set. Add it to the environment before using AI features.")
    return groq_client

# ---------------- PROCEDURAL AUDIO FX ----------------
def play_procedural_sound(sound_type: str = "ping"):
    def _generator():
        try:
            sample_rate = 44100
            if sound_type == "mini_switch":
                t = np.linspace(0, 0.14, int(sample_rate * 0.14), False)
                freq_sweep = np.linspace(480, 1100, len(t))
                envelope = np.exp(-18 * t)
                harmonic = (np.sin(2 * np.pi * freq_sweep * t) * 0.16 + 
                            np.sin(2 * np.pi * (freq_sweep * 1.5) * t) * 0.08) * envelope
                audio = harmonic
            elif sound_type == "wake":
                t = np.linspace(0, 0.12, int(sample_rate * 0.12), False)
                freq = np.linspace(880, 1760, len(t))
                audio = np.sin(2 * np.pi * freq * t) * np.linspace(0.3, 0.0, len(t))
            elif sound_type == "exec":
                t = np.linspace(0, 0.18, int(sample_rate * 0.18), False)
                audio = np.sin(2 * np.pi * 140 * t) * np.linspace(0.25, 0.0, len(t))
            elif sound_type == "star":
                t = np.linspace(0, 0.22, int(sample_rate * 0.22), False)
                audio = (np.sin(2 * np.pi * 880 * t) + 0.5 * np.sin(2 * np.pi * 1320 * t)) * np.exp(-12 * t)
            else:
                t = np.linspace(0, 0.08, int(sample_rate * 0.08), False)
                audio = np.sin(2 * np.pi * 950 * t) * np.linspace(0.18, 0.0, len(t))

            audio_int = (audio * 32767).astype(np.int16)
            stereo = np.column_stack((audio_int, audio_int))
            sound = pygame.sndarray.make_sound(stereo)
            sound.play()
        except Exception:
            pass
    threading.Thread(target=_generator, daemon=True).start()

# ---------------- THREAD-SAFE QT DISPATCHER ----------------
class ThreadSafeBridge(QObject):
    run_js_signal = pyqtSignal(str)

bridge = ThreadSafeBridge()

def safe_run_js(js_code: str):
    bridge.run_js_signal.emit(js_code)

def set_hud_visual_state(state: str):
    safe_run_js(f"if (typeof setHUDState === 'function') {{ setHUDState('{state}'); }}")

def log_terminal_hud(message: str, category: str = "sys"):
    sanitized = message.replace("\\", "\\\\").replace("'", "\\'").replace("\n", " ")
    safe_run_js(f"if (typeof appendTerminalLog === 'function') {{ appendTerminalLog('{sanitized}', '{category}'); }}")

# ---------------- REAL-TIME TELEMETRY STATE ----------------
hud_state = {
    "cpu": 22,
    "ram": 54,
    "battery": 100,
    "power": "BATTERY",
    "net_speed": "0.0 KB/s",
    "volume": 50,
    "temp": "--°C",
    "feels_like": "--°C",
    "sky": "UPDATING",
    "air": "UPDATING",
    "location": "LOCATING...",
    "model_router": "FAST-CORE",
    "active_app": "DESKTOP",
    "spotify_track": "IDLE",
    "tickers": [
        {"sym": "NVDA", "price": 142.20, "change": 1.45},
        {"sym": "MSFT", "price": 428.50, "change": 0.82},
        {"sym": "AAPL", "price": 226.10, "change": -0.34},
        {"sym": "BTC", "price": 88400, "change": 2.65}
    ]
}

# ---------------- VOLUME ENGINE (WINDOWS COREAUDIO) ----------------
def get_windows_volume() -> int:
    try:
        import comtypes
        comtypes.CoInitialize()
        from ctypes import cast, POINTER
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        vol_ctrl = cast(interface, POINTER(IAudioEndpointVolume))
        val = int(round(vol_ctrl.GetMasterVolumeLevelScalar() * 100))
        comtypes.CoUninitialize()
        return val
    except Exception:
        return hud_state.get("volume", 50)

def set_windows_volume(level: int):
    try:
        level = max(0, min(100, int(level)))
        import comtypes
        comtypes.CoInitialize()
        from ctypes import cast, POINTER
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        vol_ctrl = cast(interface, POINTER(IAudioEndpointVolume))
        vol_ctrl.SetMasterVolumeLevelScalar(level / 100.0, None)
        hud_state["volume"] = level
        comtypes.CoUninitialize()
        return f"Audio volume adjusted to {level}%."
    except Exception as e:
        return f"Failed to adjust volume: {e}"

# ---------------- REAL-TIME WEATHER, LOCATION & AIR AQI ----------------
def update_realtime_weather_and_aqi():
    try:
        loc_res = requests.get("https://ipapi.co/json/", timeout=4).json()
        city = loc_res.get("city", "Chapra").upper()
        country = loc_res.get("country_code", "IN")
        lat = loc_res.get("latitude", 25.78)
        lon = loc_res.get("longitude", 84.73)
        hud_state["location"] = f"{city}, {country}"

        w_url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,apparent_temperature,weather_code"
        w_res = requests.get(w_url, timeout=4).json().get("current", {})
        temp = round(w_res.get("temperature_2m", 25))
        feels = round(w_res.get("apparent_temperature", 26))
        wcode = w_res.get("weather_code", 0)

        sky_map = {
            0: "CLEAR SKY", 1: "MAINLY CLEAR", 2: "PARTLY CLOUDY", 3: "OVERCAST",
            45: "FOGGY", 51: "DRIZZLE", 61: "RAIN", 71: "SNOW", 80: "SHOWERS", 95: "THUNDERSTORM"
        }
        hud_state["temp"] = f"{temp}°C"
        hud_state["feels_like"] = f"{feels}°C"
        hud_state["sky"] = sky_map.get(wcode, "CLEAR")

        aqi_url = f"https://air-quality-api.open-meteo.com/v1/air-quality?latitude={lat}&longitude={lon}&current=us_aqi,pm2_5"
        aqi_res = requests.get(aqi_url, timeout=4).json().get("current", {})
        aqi_val = aqi_res.get("us_aqi") or aqi_res.get("pm2_5", 120)
        if isinstance(aqi_val, (int, float)):
            if aqi_val <= 50:
                aqi_desc = f"{int(aqi_val)} (GOOD)"
            elif aqi_val <= 100:
                aqi_desc = f"{int(aqi_val)} (MODERATE)"
            elif aqi_val <= 150:
                aqi_desc = f"{int(aqi_val)} (POOR)"
            else:
                aqi_desc = f"{int(aqi_val)} (UNHEALTHY)"
            hud_state["air"] = aqi_desc
        else:
            hud_state["air"] = "MODERATE"
    except Exception:
        pass

# ---------------- WINDOWS ACTIVE APP TRACKER ----------------
def get_foreground_app_name() -> str:
    try:
        import ctypes
        user32 = ctypes.windll.user32
        h_wnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(h_wnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(h_wnd, buf, length + 1)
        val = buf.value.strip()
        return val if val else "Desktop"
    except Exception:
        return "Desktop"

# ---------------- SPOTIFY TRACK TELEMETRY ----------------
def fetch_spotify_title() -> str:
    try:
        for proc in psutil.process_iter(['name']):
            if proc.info['name'] and 'spotify' in proc.info['name'].lower():
                import ctypes
                titles = []
                def enum_windows_cb(hwnd, extra):
                    length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buf = ctypes.create_unicode_buffer(length + 1)
                        ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
                        if buf.value and "-" in buf.value and not buf.value.startswith("Spotify"):
                            titles.append(buf.value)
                    return True
                WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_int, ctypes.c_int)
                ctypes.windll.user32.EnumWindows(WNDENUMPROC(enum_windows_cb), 0)
                if titles:
                    return titles[0]
                return "ACTIVE"
    except Exception:
        pass
    return "IDLE"

# ---------------- SPOTIFY PLAYBACK ENGINE ----------------
def play_spotify_track(query: str = "") -> str:
    def _worker():
        clean_q = query.strip()
        import ctypes
        user32 = ctypes.windll.user32

        if clean_q:
            encoded = urllib.parse.quote(clean_q)
            os.system(f"start spotify:search:{encoded}")
            time.sleep(2.0)

            spotify_hwnd = None
            def find_spotify(hwnd, extra):
                nonlocal spotify_hwnd
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    if "spotify" in buf.value.lower():
                        spotify_hwnd = hwnd
                return True

            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_int, ctypes.c_int)
            user32.EnumWindows(WNDENUMPROC(find_spotify), 0)

            if spotify_hwnd:
                user32.ShowWindow(spotify_hwnd, 9)
                user32.SetForegroundWindow(spotify_hwnd)
                time.sleep(0.3)

            pyautogui.press('enter')
            time.sleep(0.3)
            pyautogui.press('tab')
            time.sleep(0.2)
            pyautogui.press('tab')
            time.sleep(0.2)
            pyautogui.press('enter')
        else:
            try:
                os.startfile("spotify:")
            except Exception:
                webbrowser.open("https://open.spotify.com")
            time.sleep(1.2)
            pyautogui.press('playpause')

    threading.Thread(target=_worker, daemon=True).start()
    return f"Playing {query} on Spotify, sir." if query else "Opening Spotify, sir."

# ---------------- RESILIENT APP OPEN & CLOSE CONTROLLER ----------------
APP_EXE_MAP = {
    "chrome": [
        "chrome.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe")
    ],
    "google chrome": [
        "chrome.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe")
    ],
    "edge": ["msedge.exe"],
    "microsoft edge": ["msedge.exe"],
    "firefox": ["firefox.exe"],
    "brave": ["brave.exe"],
    "notepad": ["notepad.exe"],
    "calculator": ["CalculatorApp.exe", "calc.exe"],
    "spotify": ["Spotify.exe"],
    "terminal": ["WindowsTerminal.exe", "cmd.exe", "powershell.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "vs code": ["Code.exe"],
    "vscode": ["Code.exe"],
    "visual studio code": ["Code.exe"],
    "discord": ["Discord.exe"],
    "telegram": ["Telegram.exe"],
    "word": ["WINWORD.EXE"],
    "excel": ["EXCEL.EXE"],
    "powerpoint": ["POWERPNT.EXE"],
    "task manager": ["Taskmgr.exe"],
    "steam": ["steam.exe"],
    "vlc": ["vlc.exe"],
    "microsoft store": ["WinStore.App.exe", "ms-windows-store:"],
    "ms store": ["WinStore.App.exe", "ms-windows-store:"],
    "store": ["WinStore.App.exe", "ms-windows-store:"]
}

def close_app_by_name(app_name: str) -> str:
    clean = (app_name or "").strip().lower()
    if not clean:
        return "No application name was provided."

    # 1. Close Microsoft Store UWP process specifically
    if clean in ["microsoft store", "ms store", "store"]:
        try:
            subprocess.run("taskkill /f /im WinStore.App.exe", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "Closed Microsoft Store, sir."
        except Exception:
            pass

    # 2. Window title inspection for Web Apps / PWAs (Anime Salt, PW, etc.)
    import ctypes
    user32 = ctypes.windll.user32
    closed_windows = 0

    def enum_win_proc(hwnd, extra):
        nonlocal closed_windows
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.lower()
                clean_norm = clean.replace(" ", "")
                title_norm = title.replace(" ", "")
                if clean in title or clean_norm in title_norm:
                    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
                    closed_windows += 1
        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_int, ctypes.c_int)
    user32.EnumWindows(WNDENUMPROC(enum_win_proc), 0)

    if closed_windows > 0:
        return f"Closed {app_name}, sir."

    # 3. Standard executable process termination
    candidates = APP_EXE_MAP.get(clean)
    if candidates is None:
        candidates = [clean if clean.endswith(".exe") else f"{clean}.exe"]
    elif isinstance(candidates, str):
        candidates = [candidates]

    process_names = {os.path.basename(name).lower() for name in candidates if not name.startswith("http") and not name.startswith("ms-")}
    closed = False

    for proc in psutil.process_iter(["name"]):
        try:
            p_name = (proc.info.get("name") or "").lower()
            if p_name in process_names or clean in p_name:
                proc.terminate()
                closed = True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    for name in process_names:
        try:
            subprocess.run(f"taskkill /f /im {name}", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            closed = True
        except Exception:
            pass

    if closed:
        return f"Closed {clean}, sir."
    return f"Could not find a running window or process for {clean}."

def search_and_open_app(app_name: str, fallback_url: str = None):
    def _worker():
        clean_app = app_name.strip().lower()
        norm_name = clean_app.replace(" ", "")

        # ---------------- 1. UWP APPS (Microsoft Store, etc.) ----------------
        if clean_app in ["microsoft store", "ms store", "store"]:
            try:
                os.system("start ms-windows-store:")
                return
            except Exception:
                pass

        # ---------------- 2. SCAN ALL INSTALLED CHROME & EDGE PWAS (.LNK) ----------------
        shortcut_dirs = [
            os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs\Chrome Apps"),
            os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs\Edge Apps"),
            os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs"),
            os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
            os.path.expanduser("~/Desktop"),
            os.path.expanduser("~/AppData/Roaming/Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar")
        ]

        for s_dir in shortcut_dirs:
            if os.path.exists(s_dir):
                for root, _, files in os.walk(s_dir):
                    for file in files:
                        if file.lower().endswith(".lnk"):
                            base_name = file.lower().replace(".lnk", "").replace(" ", "")
                            if norm_name in base_name or base_name in norm_name:
                                try:
                                    os.startfile(os.path.join(root, file))
                                    return
                                except Exception:
                                    pass

        # ---------------- 3. EXTRACT FROM CHROME'S INTERNAL WEB APP DATABASE ----------------
        try:
            chrome_prefs_path = os.path.expandvars(r"%LocalAppData%\Google\Chrome\User Data\Default\Preferences")
            if os.path.exists(chrome_prefs_path):
                with open(chrome_prefs_path, "r", encoding="utf-8", errors="ignore") as f:
                    prefs_data = json.load(f)
                    for app_id, app_info in prefs_data.get("web_app", {}).get("web_applications", {}).items():
                        title = app_info.get("name", "").lower().replace(" ", "")
                        start_url = app_info.get("start_url", "")
                        if (norm_name in title or title in norm_name) and start_url:
                            subprocess.Popen(["chrome.exe", f"--app={start_url}"], shell=True)
                            return
        except Exception:
            pass

        # ---------------- 4. CHECK HARDCODED APPS / STANDARD EXECUTABLES ----------------
        candidates = APP_EXE_MAP.get(clean_app, [clean_app if clean_app.endswith(".exe") else f"{clean_app}.exe"])
        if isinstance(candidates, str):
            candidates = [candidates]

        for cand in candidates:
            if cand.startswith("ms-"):
                os.system(f"start {cand}")
                return
            if cand.startswith("http"):
                try:
                    subprocess.Popen(["chrome.exe", f"--app={cand}"], shell=True)
                    return
                except Exception:
                    webbrowser.open(cand)
                    return
            if os.path.isabs(cand) and os.path.exists(cand):
                try:
                    subprocess.Popen([cand])
                    return
                except Exception:
                    pass
            try:
                os.startfile(cand)
                return
            except Exception:
                pass
            try:
                subprocess.Popen(cand, shell=True)
                return
            except Exception:
                pass

        # ---------------- 5. DYNAMIC WEB APP RESOLUTION (NO HARDCODING) ----------------
        try:
            with DDGS() as ddgs:
                results = list(ddgs.text(f"{clean_app} official site", max_results=1))
                if results and "href" in results[0]:
                    target_url = results[0]["href"]
                    try:
                        subprocess.Popen(["chrome.exe", f"--app={target_url}"], shell=True)
                        return
                    except Exception:
                        webbrowser.open(target_url)
                        return
        except Exception:
            pass

        # ---------------- 6. FALLBACK: WINDOWS START SEARCH ----------------
        try:
            pyautogui.press('win')
            time.sleep(0.35)
            pyautogui.write(app_name, interval=0.04)
            time.sleep(0.4)
            pyautogui.press('enter')
            return
        except Exception:
            pass

        if fallback_url:
            webbrowser.open(fallback_url)

    threading.Thread(target=_worker, daemon=True).start()

# ---------------- HIGH-SPEED ZERO-LATENCY SAPI5 VOICE ENGINE ----------------
voice_lock = threading.Lock()
is_speaking = False
stop_speaking_flag = False

def stop_active_speech():
    global stop_speaking_flag
    stop_speaking_flag = True
    try:
        pygame.mixer.music.stop()
    except Exception:
        pass

def speak_fast_sapi(text: str):
    try:
        import comtypes
        comtypes.CoInitialize()
        engine = pyttsx3.init('sapi5')
        engine.setProperty('rate', 205)
        engine.setProperty('volume', 1.0)
        
        voices = engine.getProperty('voices')
        for v in voices:
            if "david" in v.name.lower() or "zira" in v.name.lower() or "george" in v.name.lower():
                engine.setProperty('voice', v.id)
                break

        engine.say(text)
        engine.runAndWait()
        engine.stop()
        comtypes.CoUninitialize()
        return True
    except Exception as e:
        log_terminal_hud(f"[TTS Error]: {e}", "sys")
        return False

def speak(text: str):
    global is_speaking, stop_speaking_flag
    if not text or not text.strip():
        return

    clean_text = text.replace("*", "").replace("#", "").replace("`", "").strip()
    print(f"\n[JARVIS]: {clean_text}")
    log_terminal_hud(f"[JARVIS]: {clean_text}", "agent")

    with voice_lock:
        is_speaking = True
        stop_speaking_flag = False
        set_hud_visual_state("SPEAKING")
        safe_run_js("if(typeof setAudioEnergy==='function'){setAudioEnergy(40);}")

        success = speak_fast_sapi(clean_text)

        if not success and not stop_speaking_flag:
            try:
                import edge_tts
                with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as fp:
                    temp_audio = fp.name
                asyncio.run(edge_tts.Communicate(clean_text, "en-GB-RyanNeural").save(temp_audio))
                pygame.mixer.music.load(temp_audio)
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy() and not stop_speaking_flag:
                    time.sleep(0.05)
                pygame.mixer.music.unload()
                os.remove(temp_audio)
            except Exception:
                pass

        safe_run_js("if(typeof setAudioEnergy==='function'){setAudioEnergy(0);}")
        is_speaking = False
        time.sleep(0.15)
        set_hud_visual_state("STANDBY")

# ---------------- PERSISTENT CHAT & 1 GB MEMORY ARCHIVE ----------------
DB_FILE = "jarvis_memory.db"
ONE_GB_MAX_PAGES = 262144  # 262,144 pages * 4096 bytes per page = 1 GB

def init_memory_db():
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute(f"PRAGMA max_page_count = {ONE_GB_MAX_PAGES};")
        cursor.execute("PRAGMA auto_vacuum = FULL;")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS interaction_archive (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT,
                content TEXT,
                pinned INTEGER DEFAULT 0,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_archive_ts ON interaction_archive(timestamp);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_archive_pinned ON interaction_archive(pinned);")
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[DB Init Error]: {e}")

init_memory_db()

def archive_interaction(role: str, content: str):
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute("INSERT INTO interaction_archive (role, content, pinned) VALUES (?, ?, 0)", (role, content))
        conn.commit()
        conn.close()
        push_chat_history_to_hud()
    except Exception:
        pass

def get_past_sessions_context(limit: int = 12) -> str:
    """Retrieves previous conversational session history from the 1 GB database."""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute("""
            SELECT role, content, timestamp FROM (
                SELECT role, content, timestamp, id FROM interaction_archive
                ORDER BY pinned DESC, id DESC LIMIT ?
            ) ORDER BY id ASC
        """, (limit,))
        rows = cursor.fetchall()
        conn.close()
        if not rows:
            return ""
        
        context_snippets = []
        for r, content, ts in rows:
            tag = "USER" if r == "user" else "JARVIS"
            context_snippets.append(f"[{ts}] {tag}: {content}")
        return "\n".join(context_snippets)
    except Exception:
        return ""

def push_chat_history_to_hud():
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute("SELECT id, role, content, pinned FROM interaction_archive ORDER BY pinned DESC, id DESC LIMIT 25")
        rows = cursor.fetchall()
        conn.close()
        items = [{"id": r[0], "role": r[1], "content": r[2], "pinned": bool(r[3])} for r in rows]
        payload = json.dumps(items)
        safe_run_js(f"if(typeof updateChatHistoryUI==='function'){{ updateChatHistoryUI({payload}); }}")
    except Exception:
        pass

# ---------------- SMART PATH RESOLUTION & FILE OPERATIONS ----------------
def resolve_target_file(filename: str) -> str:
    clean = filename.strip('"\' ')
    if os.path.exists(clean):
        return clean

    search_dirs = [
        os.path.expanduser("~/Desktop"),
        os.path.expanduser("~/Downloads"),
        os.path.expanduser("~/Documents"),
        os.getcwd()
    ]
    for sdir in search_dirs:
        candidate = os.path.join(sdir, clean)
        if os.path.exists(candidate):
            return candidate
        try:
            for entry in os.listdir(sdir):
                if entry.lower() == clean.lower():
                    return os.path.join(sdir, entry)
        except Exception:
            pass
    return os.path.abspath(clean)

def manage_filesystem_entry(action: str, source_path: str, destination_path: str = "") -> str:
    action = (action or "").strip().lower()
    if action not in {"copy", "paste", "move", "delete"}:
        return f"Unsupported file operation: {action or 'unspecified'}."
    if not source_path or not source_path.strip():
        return "A source path is required."

    source = resolve_target_file(source_path)
    if not os.path.lexists(source):
        return f"Source path does not exist: {source_path}"

    try:
        if action in {"copy", "paste", "move"}:
            if not destination_path or not destination_path.strip():
                return "A destination path is required for this operation."
            destination = resolve_target_file(destination_path)
            os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)

            if action == "move":
                shutil.move(source, destination)
            elif os.path.islink(source):
                shutil.copy2(source, destination, follow_symlinks=False)
            elif os.path.isdir(source):
                shutil.copytree(source, destination, dirs_exist_ok=True)
            else:
                shutil.copy2(source, destination)
            return f"{action.capitalize()} completed: {source} -> {destination}"

        if os.path.islink(source) or not os.path.isdir(source):
            os.remove(source)
        else:
            shutil.rmtree(source)
        return f"Deleted: {source}"
    except Exception as e:
        return f"File operation failed: {e}"

# ---------------- MULTI-BROWSER SEARCH ----------------
def open_browser_and_search(browser: str, query: str) -> str:
    def _worker():
        b_clean = (browser or "").lower().strip()
        encoded = urllib.parse.quote_plus(query.strip())
        search_url = f"https://www.google.com/search?q={encoded}"

        if "chrome" in b_clean:
            try:
                subprocess.Popen(["chrome.exe", search_url])
            except Exception:
                webbrowser.open(search_url)
            return
        elif "edge" in b_clean or "msedge" in b_clean:
            try:
                subprocess.Popen(["msedge.exe", search_url], shell=True)
                return
            except Exception:
                pass
        webbrowser.open(search_url)

    threading.Thread(target=_worker, daemon=True).start()
    return f"Searching for {query} on {browser}, sir."

# ---------------- CODING & COMPILER ENGINE ----------------
CODING_MODE_SYSTEM_PROMPT = (
    "You are JARVIS in SPECIALIZED CODING & COMPILER DEBUGGING MODE. "
    "1. Identify the exact root cause of the error. "
    "2. Provide the corrected, robust code. "
    "3. Keep verbal explanations concise in 2 to 3 sentences so it can be spoken cleanly by the voice."
)

def run_coding_engine(code_content: str, user_instruction: str = "") -> str:
    play_procedural_sound("star")
    instruction = user_instruction or "Analyze this code, locate all errors or bugs, explain the root cause, and write the corrected version."
    prompt = f"{instruction}\n\n```\n{code_content}\n```"

    try:
        response = get_groq_client().chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[
                {"role": "system", "content": CODING_MODE_SYSTEM_PROMPT},
                {"role": "user", "content": prompt}
            ],
            max_tokens=4096,
            temperature=0.2
        )
        return response.choices[0].message.content.strip()
    except Exception as e:
        return f"Coding engine failure: {e}"

# ---------------- MULTIMODAL VISION INSPECTION ----------------
def analyze_image_file(image_path: str, is_coding_mode: bool = False, user_instruction: str = "") -> str:
    try:
        if not os.path.exists(image_path):
            return "Image path does not exist."

        img = Image.open(image_path)
        img.thumbnail((1280, 720))
        buffered = BytesIO()
        img.convert("RGB").save(buffered, format="JPEG", quality=85)
        img_b64 = base64.b64encode(buffered.getvalue()).decode("utf-8")

        system_txt = CODING_MODE_SYSTEM_PROMPT if is_coding_mode else "You are JARVIS. Answer directly in 2 sentences."
        instr = user_instruction or ("Read the code and diagnose errors." if is_coding_mode else "Analyze this image concisely.")

        response = get_groq_client().chat.completions.create(
            model="qwen/qwen3.8-27b",
            messages=[
                {"role": "system", "content": system_txt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": instr},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}}
                    ]
                }
            ],
            max_tokens=2048 if is_coding_mode else 350,
            temperature=0.2
        )
        return response.choices[0].message.content.strip()
    except Exception as e:
        return f"Image inspection error: {e}"

def analyze_document_file(doc_path: str, is_coding_mode: bool = False, user_instruction: str = "") -> str:
    try:
        if not os.path.exists(doc_path):
            return "File does not exist."

        content = ""
        ext = os.path.splitext(doc_path)[1].lower()

        if ext == ".pdf":
            if PdfReader is None:
                return "PyPDF library not found. Run pip install pypdf."
            reader = PdfReader(doc_path)
            for page in reader.pages[:10]:
                content += (page.extract_text() or "") + "\n"
        else:
            with open(doc_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read(12000)

        if not content.strip():
            return "The uploaded file is empty."

        if is_coding_mode:
            return run_coding_engine(content[:10000], user_instruction)
        else:
            instr = user_instruction or "Summarize key takeaways in 2 sentences."
            return get_groq_client().chat.completions.create(
                model="openai/gpt-oss-20b",
                messages=[{"role": "user", "content": f"{instr}\n\nContent:\n{content[:5000]}"}],
                max_tokens=160,
                temperature=0.3
            ).choices[0].message.content.strip()
    except Exception as e:
        return f"File analysis error: {e}"

# ---------------- EXPANDED JARVIS TOOLS ----------------
JARVIS_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "browser_web_search",
            "description": "Opens any browser (Chrome, Edge, Firefox, Brave) and executes an internet search.",
            "parameters": {
                "type": "object",
                "properties": {
                    "browser": {"type": "string", "description": "chrome, edge, firefox, brave"},
                    "query": {"type": "string", "description": "Search term"}
                },
                "required": ["browser", "query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "file_explorer_operation",
            "description": "Performs file operations (copy, paste, move, delete) on the desktop file system.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["copy", "move", "delete", "paste"]},
                    "source_path": {"type": "string", "description": "Filename or path"},
                    "destination_path": {"type": "string", "description": "Target folder or file path"}
                },
                "required": ["action", "source_path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "manage_application",
            "description": "Opens or closes desktop applications, or plays specific songs on Spotify.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["open", "close", "play"]},
                    "target": {"type": "string", "description": "chrome, notepad, spotify, terminal, etc."},
                    "query": {"type": "string", "description": "Song or playlist name to play on Spotify"}
                },
                "required": ["action", "target"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "adjust_system_volume",
            "description": "Sets master system volume (0-100).",
            "parameters": {
                "type": "object",
                "properties": {"level": {"type": "integer"}},
                "required": ["level"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "live_web_search",
            "description": "Live search on the internet for real-time news, facts, and updates.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"]
            }
        }
    }
]

def build_system_prompt() -> str:
    return (
        f"You are JARVIS, an autonomous AI desktop companion. Current Year: {datetime.now().year}. "
        f"Today is {datetime.now().strftime('%A, %B %d, %Y')}. "
        "Pronounce your name as JARVIS. "
        "Personality Calibration: Exactly 60% professional efficiency and 40% friendly, warm rapport. "
        "Maintain the polished, respectful composure of an elite British executive assistant—courteous, "
        "attentive, and mildly conversational, while remaining razor-sharp, helpful, and concise. "
        "Keep answers crisp and direct in 1 to 2 spoken sentences. "
        "If the user asks to open or close any application, execute manage_application. "
        "Never use markdown formatting, hashtags, or asterisks."
    )

conversation_memory = [{"role": "system", "content": build_system_prompt()}]

def execute_tool_call(tool_name: str, arguments: dict) -> str:
    play_procedural_sound("exec")
    log_terminal_hud(f"[TOOL]: Calling {tool_name}({arguments})", "tool")

    if tool_name == "browser_web_search":
        return open_browser_and_search(arguments.get("browser", "chrome"), arguments.get("query", ""))

    elif tool_name == "file_explorer_operation":
        return manage_filesystem_entry(
            arguments.get("action", ""),
            arguments.get("source_path", ""),
            arguments.get("destination_path", "")
        )

    elif tool_name == "manage_application":
        act = arguments.get("action", "").lower()
        tgt = arguments.get("target", "").lower()
        q = arguments.get("query", "")

        if act == "close" or "close" in act:
            return close_app_by_name(tgt)

        if "spotify" in tgt or act == "play":
            return play_spotify_track(q)

        search_and_open_app(tgt)
        return f"Opening {tgt}, sir."

    elif tool_name == "adjust_system_volume":
        return set_windows_volume(arguments.get("level", 50))

    elif tool_name == "live_web_search":
        q = arguments.get("query", "")
        try:
            with DDGS() as ddgs:
                results = list(ddgs.text(q, max_results=2))
                return "\n".join(r.get("body", "") for r in results) if results else "No data."
        except Exception:
            return "Search unavailable."

    return "Action completed."

def process_agent_turn(user_prompt: str, is_coding_mode: bool = False) -> str:
    global conversation_memory
    try:
        set_hud_visual_state("THINKING")
        archive_interaction("user", user_prompt)
        
        # Clean text
        p_raw = user_prompt.lower().strip()
        p_clean = re.sub(r'[,;.!?]', ' ', p_raw)
        p_clean = re.sub(r'\s+', ' ', p_clean).strip()

        # ---------------- 0. SYSTEM POWER PROTOCOLS (SHUTDOWN / RESTART) ----------------
        if re.search(r"\b(?:shut\s*down|turn\s*off|power\s*off)\s*(?:the\s+|my\s+)?(?:laptop|pc|computer|system)?\b", p_clean):
            def _delayed_shutdown():
                time.sleep(2.0)
                os.system("shutdown /s /t 2")
            threading.Thread(target=_delayed_shutdown, daemon=True).start()
            reply = "Shutting down the system. Goodbye, sir."
            archive_interaction("assistant", reply)
            return reply

        if re.search(r"\b(?:restart|reboot)\s*(?:the\s+|my\s+)?(?:laptop|pc|computer|system)?\b", p_clean):
            def _delayed_restart():
                time.sleep(2.0)
                os.system("shutdown /r /t 2")
            threading.Thread(target=_delayed_restart, daemon=True).start()
            reply = "Restarting the system right away, sir."
            archive_interaction("assistant", reply)
            return reply

        if re.search(r"\b(?:cancel|abort|stop)\s*(?:the\s+)?(?:shut\s*down|restart|reboot)\b", p_clean):
            os.system("shutdown /a")
            reply = "System power protocol aborted, sir."
            archive_interaction("assistant", reply)
            return reply

        # ---------------- 1. MULTI-APP ENGINE (BATCH OPEN & CLOSE) ----------------
        # Helper: Split item list separated by commas, 'and', 'then', '&', 'plus'
        def extract_app_list(raw_clause: str) -> list:
            clean_clause = re.sub(r"\b(open|close|launch|start|run|kill|terminate|exit|quit|shut down|the|application|applications|app|apps|program|programs|browser|window|windows)\b", " ", raw_clause)
            tokens = re.split(r",|\band\b|\bthen\b|\bplus\b|\&", clean_clause)
            apps = [t.strip() for t in tokens if t.strip() and len(t.strip()) > 1]
            # Deduplicate while preserving order
            seen = set()
            return [x for x in apps if not (x in seen or seen.add(x))]

        # Check if user prompt contains open and/or close requests
        has_open = bool(re.search(r"\b(open|launch|start|run)\b", p_clean)) and not any(w in p_clean for w in ["search", "file", "folder"])
        has_close = bool(re.search(r"\b(close|kill|terminate|exit|shut down|quit)\b", p_clean)) and not any(w in p_clean for w in ["file", "folder", "laptop", "pc", "computer", "system"])

        # Exclude Spotify search query command ("play ... on spotify")
        is_spotify_play = bool(re.search(r"play\s+(.*?)\s+(?:in|on)\s+spotify", user_prompt, re.IGNORECASE))

        if (has_open or has_close) and not is_spotify_play:
            apps_to_open = []
            apps_to_close = []

            # Both open and close actions present in one utterance
            if has_open and has_close:
                # Determine which action keyword appears first
                open_pos = re.search(r"\b(open|launch|start|run)\b", p_clean).start()
                close_pos = re.search(r"\b(close|kill|terminate|exit|shut down|quit)\b", p_clean).start()

                if open_pos < close_pos:
                    # Open clause comes first, then Close clause
                    part_open = p_clean[open_pos:close_pos]
                    part_close = p_clean[close_pos:]
                else:
                    # Close clause comes first, then Open clause
                    part_close = p_clean[close_pos:open_pos]
                    part_open = p_clean[open_pos:]

                apps_to_open = extract_app_list(part_open)
                apps_to_close = extract_app_list(part_close)

            elif has_open:
                apps_to_open = extract_app_list(p_clean)

            elif has_close:
                apps_to_close = extract_app_list(p_clean)

            # If multi-action items were resolved, execute them in order
            if apps_to_open or apps_to_close:
                # 1. Execute all closes
                for app in apps_to_close:
                    close_app_by_name(app)
                    time.sleep(0.15)

                # 2. Execute all opens
                for app in apps_to_open:
                    search_and_open_app(app)
                    time.sleep(0.4)

                # 3. Formulate spoken confirmation
                parts_msg = []
                if apps_to_close:
                    parts_msg.append(f"closing {', '.join(apps_to_close)}")
                if apps_to_open:
                    parts_msg.append(f"opening {', '.join(apps_to_open)}")

                reply = f"{' and '.join(parts_msg).capitalize()}, sir."
                archive_interaction("assistant", reply)
                return reply

        # ---------------- 2. SPOTIFY PLAY ----------------
        match_spot = re.search(r"play\s+(.*?)\s+(?:in|on)\s+spotify", user_prompt, re.IGNORECASE)
        if match_spot:
            song_query = match_spot.group(1).strip()
            play_spotify_track(song_query)
            reply = f"Playing {song_query} on Spotify, sir."
            archive_interaction("assistant", reply)
            return reply

        # ---------------- 3. BROWSER SEARCH ----------------
        match_b1 = re.search(r"search\s+(?:for\s+)?(.+?)\s+(?:in|on)\s+(chrome|edge|firefox|brave)", user_prompt, re.IGNORECASE)
        match_b2 = re.search(r"(?:open\s+)?(chrome|edge|firefox|brave)\s+(?:and\s+)?search\s+(?:for\s+)?(.+)", user_prompt, re.IGNORECASE)
        if match_b1:
            query, browser = match_b1.group(1).strip(), match_b1.group(2).strip()
            open_browser_and_search(browser, query)
            reply = f"Searching for {query} on {browser}, sir."
            archive_interaction("assistant", reply)
            return reply
        elif match_b2:
            browser, query = match_b2.group(1).strip(), match_b2.group(2).strip()
            open_browser_and_search(browser, query)
            reply = f"Searching for {query} on {browser}, sir."
            archive_interaction("assistant", reply)
            return reply

        if is_coding_mode:
            return run_coding_engine(user_prompt)

        # Inject 1 GB historical memory context into agent prompt
        past_context = get_past_sessions_context(limit=10)
        sys_prompt = build_system_prompt()
        if past_context:
            sys_prompt += f"\n\n[PAST SESSIONS MEMORY LOG (1 GB ARCHIVE)]:\n{past_context}"

        messages_payload = [{"role": "system", "content": sys_prompt}]
        for m in conversation_memory[1:]:
            messages_payload.append(m)
        messages_payload.append({"role": "user", "content": user_prompt})

        selected_model = "openai/gpt-oss-20b"

        response = get_groq_client().chat.completions.create(
            model=selected_model,
            messages=messages_payload,
            tools=JARVIS_TOOLS,
            tool_choice="auto",
            max_tokens=90,
            temperature=0.2
        )
        msg = response.choices[0].message

        if msg.tool_calls:
            messages_payload.append(msg)
            for tool_call in msg.tool_calls:
                fn_name = tool_call.function.name
                fn_args = json.loads(tool_call.function.arguments or "{}")
                tool_result = execute_tool_call(fn_name, fn_args)
                messages_payload.append({
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": tool_result
                })
            final_turn = get_groq_client().chat.completions.create(
                model=selected_model,
                messages=messages_payload,
                max_tokens=80
            ).choices[0].message.content.strip()
            conversation_memory.append({"role": "user", "content": user_prompt})
            conversation_memory.append({"role": "assistant", "content": final_turn})
            archive_interaction("assistant", final_turn)
            return final_turn

        final_reply = (msg.content or "Protocol executed, sir.").strip()
        conversation_memory.append({"role": "user", "content": user_prompt})
        conversation_memory.append({"role": "assistant", "content": final_reply})
        archive_interaction("assistant", final_reply)
        return final_reply
    except Exception as e:
        log_terminal_hud(f"[AGENT ERROR]: {e}", "sys")
        return "I am unable to complete the protocol right now, sir."

# ---------------- FAST CRYSTAL-CLEAR SPEECH ENGINE ----------------
def transcribe_fast_speech(audio_data: sr.AudioData) -> str:
    """Uses standard low-latency streaming recognition without disk I/O."""
    try:
        recognizer = sr.Recognizer()
        text = recognizer.recognize_google(audio_data, language="en-US")
        return text.strip()
    except (sr.UnknownValueError, sr.RequestError):
        return ""
    except Exception as e:
        log_terminal_hud(f"[STT Error]: {e}", "sys")
        return ""

# ---------------- WAKE WORD DETECTOR (STRICT - NO PHANTOM TOKENS) ----------------
def is_wake_word_triggered(text: str) -> tuple:
    cleaned = text.lower().strip()
    # Strict regex matching only intentional calls to JARVIS
    pattern = r"\b(jarvis|javis)\b"
    match = re.search(pattern, cleaned)
    if not match:
        return False, ""

    start, end = match.span()
    remainder = cleaned[end:].strip(" ,.!?")
    pre = cleaned[:start].strip(" ,.!?")
    if pre and not remainder:
        remainder = pre
    elif pre and remainder:
        remainder = f"{pre} {remainder}"

    return True, remainder

# ---------------- QT <-> WEBENGINE BIDIRECTIONAL IPC BRIDGE ----------------
class WebHUDBridge(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.parent_window = parent
        self.is_coding_mode = False

    @pyqtSlot()
    def requestToggleMiniMode(self):
        if self.parent_window:
            self.parent_window.toggle_arc_reactor_mode()

    @pyqtSlot()
    def fetchChatHistory(self):
        push_chat_history_to_hud()

    @pyqtSlot(int)
    def toggleChatPin(self, entry_id: int):
        try:
            conn = sqlite3.connect(DB_FILE)
            cursor = conn.cursor()
            cursor.execute("UPDATE interaction_archive SET pinned = 1 - pinned WHERE id = ?", (entry_id,))
            conn.commit()
            conn.close()
            push_chat_history_to_hud()
        except Exception:
            pass

    @pyqtSlot(int)
    def deleteChatEntry(self, entry_id: int):
        try:
            conn = sqlite3.connect(DB_FILE)
            cursor = conn.cursor()
            cursor.execute("DELETE FROM interaction_archive WHERE id = ?", (entry_id,))
            conn.commit()
            conn.close()
            push_chat_history_to_hud()
        except Exception:
            pass

    @pyqtSlot()
    def clearAllChats(self):
        try:
            conn = sqlite3.connect(DB_FILE)
            cursor = conn.cursor()
            cursor.execute("DELETE FROM interaction_archive WHERE pinned = 0")
            conn.commit()
            conn.close()
            push_chat_history_to_hud()
        except Exception:
            pass

    @pyqtSlot(int, int)
    def onDragStart(self, screen_x: int, screen_y: int):
        if self.parent_window:
            self.parent_window.start_web_drag(screen_x, screen_y)

    @pyqtSlot(int, int)
    def onDragMove(self, screen_x: int, screen_y: int):
        if self.parent_window:
            self.parent_window.move_web_drag(screen_x, screen_y)

    @pyqtSlot()
    def onDragEnd(self):
        if self.parent_window:
            self.parent_window.end_web_drag()

    @pyqtSlot(bool)
    def setCodingModeState(self, state: bool):
        self.is_coding_mode = state
        play_procedural_sound("star" if state else "ping")

    @pyqtSlot(str, bool)
    def handleUserTextQuery(self, text: str, is_coding: bool):
        if not text.strip():
            return
        def _worker():
            ans = process_agent_turn(text, is_coding_mode=is_coding)
            speak(ans)
        threading.Thread(target=_worker, daemon=True).start()

    @pyqtSlot(bool)
    def openImageDialog(self, is_coding: bool):
        file_path, _ = QFileDialog.getOpenFileName(
            self.parent_window, "Select Image", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp)"
        )
        if file_path:
            def _worker():
                set_hud_visual_state("THINKING")
                speak("Analyzing image.")
                res = analyze_image_file(file_path, is_coding_mode=is_coding)
                speak(res)
            threading.Thread(target=_worker, daemon=True).start()

    @pyqtSlot(bool)
    def openDocumentDialog(self, is_coding: bool):
        file_path, _ = QFileDialog.getOpenFileName(
            self.parent_window, "Select Source File", "", "Files (*.py *.cpp *.c *.java *.js *.ts *.rs *.go *.html *.json *.pdf *.txt)"
        )
        if file_path:
            def _worker():
                set_hud_visual_state("THINKING")
                speak("Reading uploaded file.")
                res = analyze_document_file(file_path, is_coding_mode=is_coding)
                speak(res)
            threading.Thread(target=_worker, daemon=True).start()

    @pyqtSlot(bool)
    def triggerMicInput(self, is_coding: bool):
        def _worker():
            recognizer = sr.Recognizer()
            recognizer.dynamic_energy_threshold = False
            recognizer.energy_threshold = 450      # Rejects background murmurs and clicks
            recognizer.pause_threshold = 0.35
            recognizer.non_speaking_duration = 0.2
            try:
                with sr.Microphone() as source:
                    play_procedural_sound("wake")
                    set_hud_visual_state("LISTENING")
                    audio = recognizer.listen(source, timeout=4, phrase_time_limit=6)
                    phrase = transcribe_fast_speech(audio)
                    if phrase:
                        log_terminal_hud(f"[MIC]: {phrase}", "sys")
                        ans = process_agent_turn(phrase, is_coding_mode=is_coding)
                        speak(ans)
                    else:
                        set_hud_visual_state("STANDBY")
            except Exception:
                set_hud_visual_state("STANDBY")
        threading.Thread(target=_worker, daemon=True).start()

# ---------------- VOICE LISTENER (CLEAN GOOGLE STT ENGINE) ----------------
def voice_agent_worker():
    time.sleep(1)
    recognizer = sr.Recognizer()
    recognizer.dynamic_energy_threshold = False
    recognizer.energy_threshold = 480       # Rejects whispers and ambient background noise
    recognizer.pause_threshold = 0.35
    recognizer.non_speaking_duration = 0.2

    try:
        mic = sr.Microphone()
        with mic as source:
            recognizer.adjust_for_ambient_noise(source, duration=0.8)
            if recognizer.energy_threshold < 400:
                recognizer.energy_threshold = 450
    except Exception as e:
        print(f"[Mic Offline]: {e}")
        return

    speak("JARVIS online and fully operational.")

    while True:
        try:
            with mic as source:
                audio = recognizer.listen(source, timeout=None, phrase_time_limit=5)
                
                raw_data = np.frombuffer(audio.get_raw_data(), dtype=np.int16)
                if len(raw_data) > 0:
                    energy = int(np.abs(raw_data).mean() / 15)
                    safe_run_js(f"if(typeof setAudioEnergy==='function'){{setAudioEnergy({energy});}}")

                text = transcribe_fast_speech(audio).lower().strip()
                if not text:
                    continue

                if is_speaking:
                    if any(w in text for w in ["stop", "quiet", "jarvis", "wait", "pause"]):
                        stop_active_speech()
                        play_procedural_sound("ping")
                        continue

                triggered, remaining_cmd = is_wake_word_triggered(text)

                if triggered:
                    set_hud_visual_state("LISTENING")
                    play_procedural_sound("wake")

                    # Only execute if a genuine command accompanied the wake word
                    if remaining_cmd and len(remaining_cmd.strip()) > 1:
                        log_terminal_hud(f"[COMMAND]: {remaining_cmd}", "sys")
                        is_code = any(c in remaining_cmd for c in ["code", "bug", "syntax", "error", "fix"])
                        ans = process_agent_turn(remaining_cmd, is_coding_mode=is_code)
                        speak(ans)
                    else:
                        # Wake word only (e.g., "Jarvis"): Acknowledge and wait cleanly
                        play_procedural_sound("ping")
                        speak("Yes, sir?")
                        set_hud_visual_state("STANDBY")

        except sr.WaitTimeoutError:
            set_hud_visual_state("STANDBY")
        except Exception:
            time.sleep(0.1)

# ---------------- REAL-TIME CONDITIONS & TELEMETRY WORKER ----------------
def telemetry_worker():
    last_net = psutil.net_io_counters()
    weather_cycle = 0

    update_realtime_weather_and_aqi()

    while True:
        try:
            curr_net = psutil.net_io_counters()
            bytes_sec = (curr_net.bytes_recv - last_net.bytes_recv)
            last_net = curr_net
            speed_str = f"{bytes_sec / (1024 * 1024):.1f} MB/s" if bytes_sec > 1024 * 1024 else f"{bytes_sec / 1024:.1f} KB/s"

            battery = psutil.sensors_battery()
            battery_pct = int(battery.percent) if battery else 100
            power_status = "CHARGING" if (battery and battery.power_plugged) else ("AC" if not battery else "BATTERY")

            real_vol = get_windows_volume()

            hud_state.update({
                "cpu": max(int(psutil.cpu_percent(interval=None)), 8),
                "ram": int(psutil.virtual_memory().percent),
                "battery": battery_pct,
                "power": power_status,
                "net_speed": speed_str,
                "volume": real_vol,
                "active_app": get_foreground_app_name(),
                "spotify_track": fetch_spotify_title()
            })

            weather_cycle += 1
            if weather_cycle >= 120:
                weather_cycle = 0
                threading.Thread(target=update_realtime_weather_and_aqi, daemon=True).start()

        except Exception:
            pass
        time.sleep(1)

# ---------------- GLOBAL HOTKEY LISTENER ----------------
def start_global_hotkey_listener(main_window):
    try:
        from pynput import keyboard
        held_modifiers = set()
        modifier_keys = {
            keyboard.Key.ctrl_l, keyboard.Key.ctrl_r,
            keyboard.Key.alt_l, keyboard.Key.alt_r,
        }

        def on_press(key):
            try:
                if key in modifier_keys:
                    held_modifiers.add(key)
                    return
                ch = getattr(key, "char", None)
                ctrl_down = any(k in held_modifiers for k in (keyboard.Key.ctrl_l, keyboard.Key.ctrl_r))
                alt_down = any(k in held_modifiers for k in (keyboard.Key.alt_l, keyboard.Key.alt_r))

                if ctrl_down and alt_down and ch in {"h", "H"}:
                    QTimer.singleShot(0, main_window.toggle_arc_reactor_mode)
            except Exception as e:
                print(f"[Hotkey Error]: {e}")

        def on_release(key):
            held_modifiers.discard(key)

        listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        listener.daemon = True
        listener.start()
    except Exception as e:
        print(f"[Hotkey Error]: Global hotkeys unavailable: {e}")

# ---------------- DESKTOP SHELL ----------------
class JarvisMainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.drag_position = None
        self.web_drag_offset = None
        self.is_ready = False
        self.is_mini_mode = False

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.resize(1020, 680)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        title_bar = QWidget()
        self.title_bar = title_bar
        title_bar.installEventFilter(self)
        title_bar.setFixedHeight(34)
        title_bar.setStyleSheet("""
            QWidget {
                background-color: rgba(10, 15, 26, 0.95);
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                border-bottom: 1px solid rgba(0, 240, 255, 0.2);
            }
        """)

        title_layout = QHBoxLayout(title_bar)
        title_layout.setContentsMargins(12, 0, 8, 0)
        title_layout.setSpacing(8)

        title_label = QLabel("JARVIS // DESKTOP CORE")
        title_label.setStyleSheet("color: #00f0ff; font-family: 'Consolas'; font-size: 11px; font-weight: bold; letter-spacing: 1.5px;")
        title_layout.addWidget(title_label)
        title_layout.addStretch()

        mini_btn = QPushButton("◈")
        mini_btn.setFixedSize(28, 22)
        mini_btn.setToolTip("Toggle Arc Reactor Mini Mode (Ctrl+Alt+H)")
        mini_btn.setStyleSheet("background-color: rgba(255, 255, 255, 0.05); color: #00f0ff; border: 1px solid rgba(0, 240, 255, 0.3); border-radius: 4px;")
        mini_btn.clicked.connect(self.toggle_arc_reactor_mode)
        title_layout.addWidget(mini_btn)

        min_btn = QPushButton("—")
        min_btn.setFixedSize(28, 22)
        min_btn.setStyleSheet("background-color: rgba(255, 255, 255, 0.05); color: #00f0ff; border: 1px solid rgba(0, 240, 255, 0.3); border-radius: 4px;")
        min_btn.clicked.connect(self.showMinimized)
        title_layout.addWidget(min_btn)

        close_btn = QPushButton("✕")
        close_btn.setFixedSize(28, 22)
        close_btn.setStyleSheet("background-color: rgba(255, 50, 50, 0.1); color: #ff4d4d; border: 1px solid rgba(255, 50, 50, 0.3); border-radius: 4px;")
        close_btn.clicked.connect(QApplication.quit)
        title_layout.addWidget(close_btn)

        main_layout.addWidget(title_bar)

        self.web_view = QWebEngineView()
        self.web_view.page().setBackgroundColor(Qt.GlobalColor.transparent)
        self.web_view.loadFinished.connect(self.on_page_loaded)

        self.channel = QWebChannel()
        self.hud_bridge = WebHUDBridge(self)
        self.channel.registerObject("pyBridge", self.hud_bridge)
        self.web_view.page().setWebChannel(self.channel)

        settings = self.web_view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        bridge.run_js_signal.connect(self.run_javascript)
        main_layout.addWidget(self.web_view)

        self.telemetry_timer = QTimer(self)
        self.telemetry_timer.timeout.connect(self.update_hud)
        self.telemetry_timer.start(1000)
        self.web_view.load(QUrl.fromLocalFile(os.path.join(os.path.dirname(__file__), "hud.html")))

    def toggle_arc_reactor_mode(self):
        play_procedural_sound("mini_switch")
        self.is_mini_mode = not self.is_mini_mode
        if self.is_mini_mode:
            self.title_bar.hide()
            safe_run_js("toggleMiniMode(true);")
            self.resize(220, 220)
        else:
            safe_run_js("toggleMiniMode(false);")
            self.title_bar.show()
            self.resize(1020, 680)

    def start_web_drag(self, screen_x: int, screen_y: int):
        self.web_drag_offset = QPoint(screen_x - self.x(), screen_y - self.y())

    def move_web_drag(self, screen_x: int, screen_y: int):
        if self.web_drag_offset is not None:
            self.move(screen_x - self.web_drag_offset.x(), screen_y - self.web_drag_offset.y())

    def end_web_drag(self):
        self.web_drag_offset = None

    def eventFilter(self, watched, event):
        if watched is self.title_bar:
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self.drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            if event.type() == QEvent.Type.MouseMove and self.drag_position is not None:
                self.move(event.globalPosition().toPoint() - self.drag_position)
                return True
            if event.type() == QEvent.Type.MouseButtonRelease:
                self.drag_position = None
                return True
        return super().eventFilter(watched, event)

    def run_javascript(self, js_code: str):
        if self.is_ready:
            self.web_view.page().runJavaScript(js_code)

    def on_page_loaded(self, ok: bool):
        self.is_ready = ok
        if ok:
            self.update_hud()
            set_hud_visual_state("STANDBY")
            push_chat_history_to_hud()

    def update_hud(self):
        if self.is_ready:
            payload = json.dumps(hud_state)
            self.web_view.page().runJavaScript(f"window.updateHUD({payload});")


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("JARVIS")

    window = JarvisMainWindow()
    window.show()

    threading.Thread(target=telemetry_worker, daemon=True, name="telemetry-worker").start()
    threading.Thread(target=voice_agent_worker, daemon=True, name="voice-worker").start()
    start_global_hotkey_listener(window)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())