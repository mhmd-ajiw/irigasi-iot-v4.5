"""
Backend Penyiraman Tanaman Otomatis 3 Zona
FastAPI + MQTT (paho) + SQLite + Ollama (AI lokal)

Pembagian tugas:
  - KODE (deterministik)  : aturan penyiraman, deteksi anomali, semua pengaman pompa, memahami perintah chat,
                            menghitung statistik riwayat, memeriksa angka pada jawaban AI (lihat ai_logic.py)
  - AI (Ollama)           : hanya merangkai kalimat dari data yang disiapkan kode; perintah siram TIDAK diputuskan AI

Jalankan  : uvicorn main:app --host 0.0.0.0 --port 8000
Mode demo : SIMULATE=1 uvicorn main:app ...   (tanpa ESP32 dan tanpa MQTT)
"""
import asyncio
import json
import logging
import os
import sqlite3
import sys
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

sys.path.insert(0, str(Path(__file__).parent))
from ai_logic import (SYSTEM_PROMPT, VERSION as LOGIC_VERSION, Analysis, analyze, check_answer,  # noqa: E402
                      clean_answer, decide, est_tokens, fast_answer, hist_stats, looks_like_reasoning, refine_answer,
                      make_label, off_topic, reason_text, render_context, render_summary, trend_of, user_prompt, water_reply)

MAIN_VERSION = "4.5"         # dicek uji_ai.py lewat /api/ai/stats; harus sama dengan VERSION di ai_logic.py
GENERIC_ADVICE_CTX = ("[CATATAN] Pertanyaan umum (perawatan atau penjelasan istilah). Tidak ada data sensor yang dilampirkan. "
                      "Istilah sistem: KERING = kelembapan tanah sama dengan atau di bawah batas siram; BASAH = sama dengan atau "
                      "di atas target; NORMAL = di antara keduanya. Batas siram dan target diatur per tanaman. "
                      "Jawab secara umum, tanpa angka dan tanpa menyebut kondisi tanaman tertentu.")

# ------------------------------------------------------------------ pengaturan env
MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_USER = os.getenv("MQTT_USER", "iot")
MQTT_PASS = os.getenv("MQTT_PASS", "")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
# Pilihan model di dashboard. Kunci -> (nama tampil, tag Ollama, dukung parameter 'think')
MODELS = {
    # Qwen: varian "instruct" (tanpa mode berpikir). Tag "qwen3:4b" selalu berpikir (uji nyata: ~1.300 token per jawaban).
    "qwen":  {"label": "Qwen3 4B",     "tag": "qwen3:4b-instruct", "think": False, "warn": ""},
    "llama": {"label": "Llama 3.2 3B", "tag": "llama3.2:3b", "think": False,
              "warn": "Model ini kecil dan pada uji sering keliru atau menolak menjawab; jangan jadikan dasar keputusan."},
    "gemma": {"label": "Gemma 3 4B",   "tag": "gemma3:4b",   "think": False, "warn": ""},
}
_env_key = os.getenv("OLLAMA_MODEL_KEY", "qwen")
active_key = _env_key if _env_key in MODELS else "qwen"      # diganti dari database saat startup
SIMULATE = os.getenv("SIMULATE", "0") == "1"
SIM_FAULT_ZONE = int(os.getenv("SIM_FAULT_ZONE", "0"))  # 1-3: pompa zona itu "macet" (demo anomali)
DB_PATH = os.getenv("DB_PATH", str(Path(__file__).parent / "data.db"))

T_TELE, T_CMD, T_EVENT, T_ONLINE = (
    "irigasi/telemetri",
    "irigasi/perintah",
    "irigasi/event",
    "irigasi/online",
)

STALE_SEC = 30          # data > 30 detik dianggap basi -> otomatis tidak menyiram
MAX_MANUAL_SEC = 10     # sama dengan batas keras di firmware

log = logging.getLogger("irigasi")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


# ------------------------------------------------------------------ model konfigurasi
class Zone(BaseModel):
    name: str = Field(max_length=24)
    low: float = Field(ge=0, le=100)        # mulai menyiram bila kelembapan <= ini (%)
    target: float = Field(ge=0, le=100)     # berhenti bila kelembapan >= ini (%)
    dry_raw: int = Field(ge=0, le=4095)     # nilai ADC sensor di udara/kering
    wet_raw: int = Field(ge=0, le=4095)     # nilai ADC sensor di air/basah

    @model_validator(mode="after")
    def _check(self):
        if self.low >= self.target:
            raise ValueError("batas mulai harus lebih kecil dari target")
        if self.dry_raw <= self.wet_raw:
            raise ValueError("nilai kering harus lebih besar dari nilai basah")
        return self


class Pump(BaseModel):
    ml_per_sec: float = Field(ge=1, le=200)   # debit pompa hasil ukur (mL/detik)
    pulse_sec: int = Field(ge=1, le=10)       # lama satu siraman
    wait_sec: int = Field(ge=10, le=600)      # jeda tunggu air meresap
    max_pulses: int = Field(ge=1, le=10)      # maksimal siraman beruntun
    min_rise: float = Field(ge=0, le=20)      # kenaikan kelembapan minimum (%) agar dianggap normal


class Config(BaseModel):
    zones: list[Zone] = Field(min_length=3, max_length=3)
    pump: Pump
    auto: bool = True


DEFAULT_CONFIG = {
    "zones": [
        {"name": "Tanaman 1", "low": 35, "target": 60, "dry_raw": 3000, "wet_raw": 1300},
        {"name": "Tanaman 2", "low": 35, "target": 60, "dry_raw": 3000, "wet_raw": 1300},
        {"name": "Tanaman 3", "low": 35, "target": 60, "dry_raw": 3000, "wet_raw": 1300},
    ],
    "pump": {"ml_per_sec": 15, "pulse_sec": 4, "wait_sec": 45, "max_pulses": 4, "min_rise": 2},
    "auto": True,
}


# ------------------------------------------------------------------ database
@contextmanager
def db():
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=5000")
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def init_db():
    with db() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("CREATE TABLE IF NOT EXISTS readings(ts REAL, m1 REAL, m2 REAL, m3 REAL)")
        # Migrasi otomatis jika database lama masih memiliki kolom tank/dist (bekas HC-SR04)
        cols = {r["name"] for r in con.execute("PRAGMA table_info(readings)").fetchall()}
        if "tank" in cols or "dist" in cols:
            con.execute("CREATE TABLE readings_new(ts REAL, m1 REAL, m2 REAL, m3 REAL)")
            con.execute("INSERT INTO readings_new(ts, m1, m2, m3) SELECT ts, m1, m2, m3 FROM readings")
            con.execute("DROP TABLE readings")
            con.execute("ALTER TABLE readings_new RENAME TO readings")
        con.execute("CREATE INDEX IF NOT EXISTS ix_readings_ts ON readings(ts)")
        con.execute("CREATE TABLE IF NOT EXISTS events(ts REAL, kind TEXT, zone INTEGER, ml REAL, text TEXT)")
        con.execute("CREATE INDEX IF NOT EXISTS ix_events_ts ON events(ts)")
        con.execute("CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)")
        # Bersihkan kunci 'tank' dari config tersimpan lama bila ada
        row = con.execute("SELECT v FROM settings WHERE k='config'").fetchone()
        if row:
            try:
                raw_cfg = json.loads(row["v"])
                if isinstance(raw_cfg, dict) and "tank" in raw_cfg:
                    raw_cfg.pop("tank", None)
                    validated = Config.model_validate(raw_cfg)
                    con.execute("INSERT OR REPLACE INTO settings(k, v) VALUES('config', ?)", (validated.model_dump_json(),))
            except Exception:
                pass


def prune_db(days: int = 7):
    cut = time.time() - days * 86400
    with db() as con:
        con.execute("DELETE FROM readings WHERE ts < ?", (cut,))
        con.execute("DELETE FROM events WHERE ts < ?", (cut,))


def load_config() -> Config:
    with db() as con:
        row = con.execute("SELECT v FROM settings WHERE k='config'").fetchone()
    if row:
        try:
            return Config.model_validate_json(row["v"])
        except Exception:
            log.warning("konfigurasi tersimpan rusak, pakai default")
    return Config.model_validate(DEFAULT_CONFIG)


def save_config(new_cfg: Config):
    with db() as con:
        con.execute("INSERT OR REPLACE INTO settings(k, v) VALUES('config', ?)", (new_cfg.model_dump_json(),))


def add_event(kind: str, zone: int = 0, text: str = "", ml: float = 0.0):
    with db() as con:
        con.execute("INSERT INTO events(ts, kind, zone, ml, text) VALUES(?,?,?,?,?)",
                    (time.time(), kind, zone, ml, text))
    log.info("event %s zona=%s %s", kind, zone, text)


# ------------------------------------------------------------------ keadaan runtime
cfg: Config = None  # diisi saat startup
lock = threading.Lock()
state = {
    "ts": 0.0, "raw": [None] * 3, "moist": [None] * 3,
    "pump": [0, 0, 0], "online": False, "rssi": None, "pending_until": 0.0,
    "ai_ok": False,
}
zstate = [
    {"pulses": 0, "start_moist": None, "last_end": 0.0, "cooldown_until": 0.0, "locked": False, "msg": ""}
    for _ in range(3)
]
mqtt_client = None
sim = None
ai_lock = asyncio.Lock()


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def raw_to_moist(raw: int, z: Zone) -> float:
    return round(clamp((z.dry_raw - raw) / (z.dry_raw - z.wet_raw) * 100.0, 0, 100), 1)


# ------------------------------------------------------------------ MQTT
def ingest_telemetry(d: dict):
    """Dipanggil oleh MQTT maupun simulator: hitung %, simpan, perbarui state."""
    raws = d.get("soil", [])
    if not isinstance(raws, list) or len(raws) != 3:
        return
    try:
        raws_int = [int(r) for r in raws]
    except (TypeError, ValueError):
        return
    c = cfg
    moist = [raw_to_moist(r, c.zones[i]) for i, r in enumerate(raws_int)]
    pump_raw = d.get("pump", [0, 0, 0])
    pump = [int(bool(x)) for x in pump_raw] if isinstance(pump_raw, list) and len(pump_raw) == 3 else [0, 0, 0]
    now = time.time()
    with lock:
        state.update(ts=now, raw=raws_int, moist=moist,
                     pump=pump, rssi=d.get("rssi"), online=True)
    with db() as con:
        con.execute("INSERT INTO readings(ts, m1, m2, m3) VALUES(?,?,?,?)",
                    (now, moist[0], moist[1], moist[2]))


def ingest_event(d: dict):
    t = d.get("type")
    try:
        zone = int(d.get("zone", 0) or 0)
    except (TypeError, ValueError):
        zone = 0
    reason = str(d.get("reason", ""))
    if t == "pump_start":
        with lock:
            state["pending_until"] = 0.0
            if 1 <= zone <= 3:
                state["pump"][zone - 1] = 1
    elif t == "pump_stop":
        with lock:
            state["pending_until"] = 0.0
            if 1 <= zone <= 3:
                state["pump"][zone - 1] = 0
                zstate[zone - 1]["last_end"] = time.time()
        add_event("stop", zone, f"pompa berhenti ({reason})")
    elif t == "reject":
        with lock:
            state["pending_until"] = 0.0
        add_event("reject", zone, f"perintah ditolak ESP32: {reason}")


def start_mqtt():
    global mqtt_client
    import paho.mqtt.client as mqtt

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="irigasi-backend")
    c.username_pw_set(MQTT_USER, MQTT_PASS)

    def on_connect(client, userdata, flags, reason_code, properties):
        log.info("MQTT tersambung: %s", reason_code)
        client.subscribe([(T_TELE, 0), (T_EVENT, 0), (T_ONLINE, 0)])

    def on_message(client, userdata, msg):
        try:
            if msg.topic == T_ONLINE:
                with lock:
                    state["online"] = msg.payload.decode() == "1"
                return
            d = json.loads(msg.payload.decode())
            if msg.topic == T_TELE:
                ingest_telemetry(d)
            elif msg.topic == T_EVENT:
                ingest_event(d)
        except Exception:
            log.exception("gagal memproses pesan %s", msg.topic)

    c.on_connect = on_connect
    c.on_message = on_message
    c.reconnect_delay_set(min_delay=1, max_delay=15)
    c.connect_async(MQTT_HOST, MQTT_PORT, keepalive=30)
    c.loop_start()
    mqtt_client = c


# ------------------------------------------------------------------ simulator (tanpa hardware)
class Simulator:
    """Meniru ESP32: kelembapan menurun, pompa menaikkan kelembapan."""

    def __init__(self):
        self.moist = [28.0, 55.0, 42.0]
        self.pump_until = [0.0, 0.0, 0.0]
        self.fault = SIM_FAULT_ZONE

    def cmd(self, zone: int, sec: int):
        i = zone - 1
        now = time.time()
        if sec == 0:
            was_on = self.pump_until[i] > now
            self.pump_until[i] = 0.0
            if was_on:
                ingest_event({"type": "pump_stop", "zone": zone, "reason": "stop_manual"})
            return
        if any(u > now for u in self.pump_until):
            ingest_event({"type": "reject", "zone": zone, "reason": "pompa_lain_aktif"})
        else:
            self.pump_until[i] = now + min(sec, MAX_MANUAL_SEC)
            ingest_event({"type": "pump_start", "zone": zone, "reason": "ok"})

    def step(self, dt: float):
        now = time.time()
        c = cfg
        for i in range(3):
            running = self.pump_until[i] > now
            if running:
                if self.fault != i + 1:                       # zona rusak: air tidak sampai ke pot
                    self.moist[i] = min(100, self.moist[i] + 1.8 * dt)
            else:
                self.moist[i] = max(0, self.moist[i] - 0.08 * dt)  # menguap perlahan
            if self.pump_until[i] and not running:
                self.pump_until[i] = 0.0
                ingest_event({"type": "pump_stop", "zone": i + 1, "reason": "selesai"})
        raws = [int(c.zones[i].dry_raw - self.moist[i] / 100 * (c.zones[i].dry_raw - c.zones[i].wet_raw))
                for i in range(3)]
        ingest_telemetry({"soil": raws, "pump": [int(u > now) for u in self.pump_until], "rssi": -55})


async def sim_loop():
    while True:
        await asyncio.sleep(2)
        try:
            sim.step(2.0)
        except Exception:
            log.exception("simulator error")


# ------------------------------------------------------------------ pengiriman perintah + pengaman
def _pump_busy_unlocked(now: float) -> bool:
    return any(state["pump"]) or now < state["pending_until"]


def send_pump(zone: int, sec: int, source: str) -> tuple[bool, str]:
    """Satu-satunya pintu keluar perintah pompa. Semua sumber (otomatis/manual/AI) lewat sini."""
    if not 1 <= zone <= 3:
        return False, "zona harus 1-3"
    if not 0 <= sec <= MAX_MANUAL_SEC:
        return False, f"durasi harus 0-{MAX_MANUAL_SEC} detik"
    now = time.time()
    if sec == 0:
        with lock:
            state["pending_until"] = 0.0
        _publish_cmd(zone, 0)
        return True, "perintah stop dikirim"
    c = cfg
    with lock:
        if not state["online"] and not SIMULATE:
            return False, "ESP32 offline"
        if now - state["ts"] > STALE_SEC:
            return False, "data sensor basi"
        if _pump_busy_unlocked(now):
            return False, "pompa lain sedang aktif"
        state["pending_until"] = now + sec + 3
    ml = sec * c.pump.ml_per_sec
    _publish_cmd(zone, sec)
    add_event("water", zone, f"siram {sec} dtk ({source}) ~{ml:.0f} mL", ml)
    return True, f"zona {zone} disiram {sec} detik"


def _publish_cmd(zone: int, sec: int):
    if SIMULATE:
        sim.cmd(zone, sec)
    elif mqtt_client is not None:
        mqtt_client.publish(T_CMD, json.dumps({"zone": zone, "sec": sec}))


# ------------------------------------------------------------------ pengendali otomatis
def control_tick():
    c = cfg
    if not c.auto:
        return
    now = time.time()
    with lock:
        if now - state["ts"] > STALE_SEC or _pump_busy_unlocked(now):
            return
        moists = list(state["moist"])
        z_snap = [dict(z) for z in zstate]

    candidates = []
    pending_events = []
    z_updates = {}

    for i in range(3):
        z, m = z_snap[i], moists[i]
        if m is None or z["locked"]:
            continue
        zc = c.zones[i]
        if z["pulses"] > 0:                                   # sedang dalam siklus siram bertahap
            if now - z["last_end"] < c.pump.wait_sec:
                continue                                      # tunggu air meresap
            start_m = z["start_moist"] if z["start_moist"] is not None else m
            rise = m - start_m
            if m >= zc.target:
                z_updates[i] = {"pulses": 0, "msg": ""}
                pending_events.append(("done", i + 1, f"{zc.name}: target {zc.target:.0f}% tercapai ({m:.0f}%)"))
                continue
            if z["pulses"] >= 2 and rise < c.pump.min_rise:
                z_updates[i] = {"locked": True, "msg": "Anomali: kelembapan tidak naik"}
                pending_events.append((
                    "anomaly", i + 1,
                    f"{zc.name}: {z['pulses']}x siram tapi naik hanya {rise:.1f}% - cek selang/pompa. Zona dikunci.",
                ))
                continue
            if z["pulses"] >= c.pump.max_pulses:
                z_updates[i] = {"pulses": 0, "cooldown_until": now + 300, "msg": "Target belum tercapai"}
                pending_events.append((
                    "limit", i + 1,
                    f"{zc.name}: batas {c.pump.max_pulses}x siram tercapai ({m:.0f}%), istirahat 5 menit",
                ))
                continue
            candidates.append((zc.low - m, -i, i))
        elif m <= zc.low and now >= z["cooldown_until"]:
            candidates.append((zc.low - m, -i, i))

    if z_updates:
        with lock:
            for idx, upd in z_updates.items():
                zstate[idx].update(upd)
    for kind, zone_num, text in pending_events:
        add_event(kind, zone_num, text)

    if not candidates:
        return

    candidates.sort(reverse=True)                             # defisit terbesar = paling kering (tie-break: Z1..Z3)
    _, _, i = candidates[0]
    sec = c.pump.pulse_sec
    ok, _ = send_pump(i + 1, sec, "otomatis")
    if ok:
        with lock:
            z = zstate[i]
            if z["pulses"] == 0:
                z["start_moist"] = moists[i]
            z["pulses"] += 1
            z["last_end"] = now + sec
            z["msg"] = f"Siram bertahap {z['pulses']}/{c.pump.max_pulses}"


async def control_loop():
    while True:
        await asyncio.sleep(3)
        try:
            control_tick()
            with lock:                                        # tandai offline bila data basi
                if time.time() - state["ts"] > STALE_SEC and not SIMULATE:
                    state["online"] = False
        except Exception:
            log.exception("control_tick error")


# ------------------------------------------------------------------ AI lokal (Ollama)
# Pembagian tugas agar AI tidak berhalusinasi (rancangan: modul ai_logic.py):
#   KODE : memahami maksud, memilih tanaman, menjalankan perintah siram/stop, menghitung statistik,
#          menyusun konteks ringkas, dan MEMERIKSA angka pada jawaban AI.
#   AI   : hanya merangkai kalimat dari konteks itu. Jawaban yang memuat angka/sensor di luar data dibuang.
ai_stats = {"total": 0, "kode": 0, "ai": 0, "ditolak_validator": 0, "fallback": 0, "aksi": 0, "dibersihkan": 0}


def gather_facts(an: Analysis) -> dict:
    """Kumpulkan fakta mentah dari keadaan runtime + database (dijalankan di thread terpisah)."""
    now = time.time()
    c = cfg
    with lock:
        moists, pumps = list(state["moist"]), list(state["pump"])
        online, ts = state["online"], state["ts"]
        zs = [dict(z) for z in zstate]
    age = (now - ts) if ts else None
    wlog_since = now - an.wlog_h * 3600
    with db() as con:
        last_w = {r["zone"]: r["t"] for r in con.execute(
            "SELECT zone, MAX(ts) t FROM events WHERE kind='water' GROUP BY zone").fetchall()}
        wrows = con.execute("SELECT zone, COUNT(*) n, COALESCE(SUM(ml),0) ml FROM events "
                            "WHERE kind='water' AND ts > ? GROUP BY zone", (wlog_since,)).fetchall()
        anom = con.execute("SELECT COUNT(*) FROM events WHERE kind='anomaly' AND ts > ?", (wlog_since,)).fetchone()[0]
        ev = [dict(r) for r in con.execute(
            "SELECT ts, kind, zone, text FROM events WHERE kind NOT IN ('ai','config') "
            "ORDER BY ts DESC LIMIT 5").fetchall()]
        rec = [tuple(r) for r in con.execute(
            "SELECT ts, m1, m2, m3 FROM readings WHERE ts > ? ORDER BY ts", (now - 900,)).fetchall()]
        hist_rows = None
        if an.want_hist:
            hist_rows = [tuple(r) for r in con.execute(
                "SELECT ts, m1, m2, m3 FROM readings WHERE ts > ? ORDER BY ts", (now - an.hist_h * 3600,)).fetchall()]
    zones = []
    for i in range(3):
        zc = c.zones[i]
        zones.append({"i": i + 1, "name": zc.name, "moist": moists[i], "low": zc.low, "target": zc.target,
                      "pump": bool(pumps[i]), "locked": bool(zs[i]["locked"]),
                      "cycle": zs[i]["msg"] if zs[i]["pulses"] > 0 and not zs[i]["locked"] else "",
                      "last_water": last_w.get(i + 1), "trend": trend_of(rec, i)})
    facts = {"now": now, "age": age, "online": bool(online or SIMULATE), "auto": c.auto, "zones": zones,
             "events": ev, "hist": None, "hist_hours": an.hist_h,
             "wlog": {"zones": {r["zone"]: {"n": r["n"], "ml": r["ml"]} for r in wrows}, "anomalies": anom},
             "wlog_hours": an.wlog_h}
    if hist_rows is not None:
        facts["hist"] = hist_stats(hist_rows)
    return facts


def active_tag() -> str:
    return MODELS[active_key]["tag"]


async def ollama_chat(messages: list) -> tuple[str, dict]:
    m = MODELS[active_key]
    # Parameter dipasang per permintaan (bukan Modelfile) agar pilihan 3 model di dashboard tetap berfungsi.
    body = {"model": m["tag"], "messages": messages, "stream": False, "keep_alive": "5m",
            "options": {"temperature": 0.1, "top_p": 0.8, "num_ctx": 2048, "num_predict": 220}}
    if m["think"]:                                            # hanya Qwen3 yang punya mode berpikir
        body["think"] = False
    async with httpx.AsyncClient(timeout=120) as cl:
        r = await cl.post(f"{OLLAMA_URL}/api/chat", json=body)
        if r.status_code == 400 and "think" in body:          # jaga-jaga bila versi Ollama menolak 'think'
            body.pop("think")
            r = await cl.post(f"{OLLAMA_URL}/api/chat", json=body)
        r.raise_for_status()
        j = r.json()
        return j["message"]["content"], {"prompt_tokens": j.get("prompt_eval_count"),
                                         "gen_tokens": j.get("eval_count")}


async def installed_tags() -> set:
    async with httpx.AsyncClient(timeout=3) as cl:
        r = await cl.get(f"{OLLAMA_URL}/api/tags")
        return {m["name"] for m in r.json().get("models", [])}


async def loaded_tags() -> set:
    async with httpx.AsyncClient(timeout=3) as cl:
        r = await cl.get(f"{OLLAMA_URL}/api/ps")
        return {m["name"] for m in r.json().get("models", [])}


async def ai_health_loop():
    while True:
        try:
            ok = active_tag() in await installed_tags()
        except Exception:
            ok = False
        with lock:
            state["ai_ok"] = ok
        await asyncio.sleep(30)


def load_active_model():
    global active_key
    with db() as con:
        row = con.execute("SELECT v FROM settings WHERE k='ai_model'").fetchone()
    if row and row["v"] in MODELS:
        active_key = row["v"]


# ------------------------------------------------------------------ aplikasi
@asynccontextmanager
async def lifespan(app: FastAPI):
    global cfg, sim
    init_db()
    prune_db()
    cfg = load_config()
    load_active_model()
    tasks = [asyncio.create_task(control_loop()), asyncio.create_task(ai_health_loop())]
    if SIMULATE:
        sim = Simulator()
        tasks.append(asyncio.create_task(sim_loop()))
        log.info("MODE SIMULASI aktif (tanpa ESP32)")
    else:
        start_mqtt()
    yield
    for t in tasks:
        t.cancel()
    if mqtt_client is not None:
        try:
            mqtt_client.disconnect()
        except Exception:
            pass
        mqtt_client.loop_stop()


app = FastAPI(title="Irigasi IoT", lifespan=lifespan)

# Opsional: izinkan dashboard buatan sendiri dari alamat/port lain, contoh:
#   CORS_ORIGINS="http://localhost:5500,http://192.168.43.1:5500"
# Kosong (bawaan) = tidak ada izin lintas alamat; dashboard bawaan satu alamat dengan backend.
_cors = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
if _cors:
    from fastapi.middleware.cors import CORSMiddleware
    app.add_middleware(CORSMiddleware, allow_origins=_cors, allow_methods=["GET", "POST"], allow_headers=["Content-Type"])


class PumpReq(BaseModel):
    zone: int
    sec: int


class ChatReq(BaseModel):
    message: str = Field(min_length=1, max_length=500)


@app.get("/api/state")
def api_state():
    now = time.time()
    c = cfg
    with lock:
        ts = state["ts"]
        moist = list(state["moist"])
        raw = list(state["raw"])
        pump = list(state["pump"])
        online = state["online"]
        rssi = state["rssi"]
        ai_ok = state["ai_ok"]
        z_snap = [dict(z) for z in zstate]
    zones = []
    for i in range(3):
        zc, zs = c.zones[i], z_snap[i]
        if zs["locked"]:
            status = "locked"
        elif pump[i]:
            status = "watering"
        elif zs["pulses"] > 0:
            status = "waiting"
        elif moist[i] is not None and moist[i] <= zc.low:
            status = "dry"
        else:
            status = "ok"
        zones.append({"i": i + 1, "name": zc.name, "moist": moist[i], "raw": raw[i],
                      "low": zc.low, "target": zc.target, "pump": pump[i], "status": status,
                      "msg": zs["msg"]})
    with db() as con:
        ev = [dict(r) for r in con.execute(
            "SELECT ts, kind, zone, text FROM events ORDER BY ts DESC LIMIT 15").fetchall()]
    return {"ts": now, "age": round(now - ts, 1) if ts else None,
            "online": online or SIMULATE, "rssi": rssi, "simulate": SIMULATE,
            "auto": c.auto, "pulse_sec": c.pump.pulse_sec,
            "ai": {"ok": ai_ok, "model": MODELS[active_key]["label"], "key": active_key},
            "zones": zones, "events": ev}


@app.get("/api/history")
def api_history(minutes: int = 60):
    minutes = int(clamp(minutes, 5, 1440))
    since = time.time() - minutes * 60
    with db() as con:
        rows = con.execute("SELECT ts, m1, m2, m3 FROM readings WHERE ts > ? ORDER BY ts", (since,)).fetchall()
    step = max(1, len(rows) // 300)                           # maksimal ~300 titik
    return [{"ts": r["ts"], "m": [r["m1"], r["m2"], r["m3"]]} for r in rows[::step]]


@app.get("/api/config")
def api_get_config():
    return cfg.model_dump()


@app.post("/api/config")
def api_set_config(new: Config):
    global cfg
    cfg = new
    save_config(cfg)
    add_event("config", 0, "pengaturan diperbarui")
    return {"ok": True}


@app.post("/api/pump")
def api_pump(req: PumpReq):
    ok, msg = send_pump(req.zone, req.sec, "manual")
    if not ok:
        raise HTTPException(409, msg)
    if req.sec > 0:                                           # siram manual membatalkan siklus otomatis zona itu
        with lock:
            zstate[req.zone - 1].update(pulses=0, msg="")
    return {"ok": True, "message": msg}


@app.post("/api/zone/{n}/reset")
def api_zone_reset(n: int):
    if not 1 <= n <= 3:
        raise HTTPException(404, "zona tidak ada")
    with lock:
        zstate[n - 1].update(locked=False, pulses=0, msg="", cooldown_until=0.0)
    add_event("reset", n, f"{cfg.zones[n - 1].name}: kunci anomali dibuka oleh pengguna")
    return {"ok": True}


class ModelReq(BaseModel):
    key: str


@app.get("/api/ai/models")
async def api_ai_models():
    try:
        inst, load = await installed_tags(), await loaded_tags()
        reachable = True
    except Exception:
        inst, load, reachable = set(), set(), False
    return {"reachable": reachable, "active": active_key,
            "models": [{"key": k, "label": m["label"], "tag": m["tag"],
                        "installed": m["tag"] in inst, "loaded": m["tag"] in load}
                       for k, m in MODELS.items()]}


async def _keep_alive(tag: str, value):
    """keep_alive=0 membongkar model dari memori; '5m' memuat (pemanasan) model."""
    async with httpx.AsyncClient(timeout=120) as cl:
        await cl.post(f"{OLLAMA_URL}/api/generate", json={"model": tag, "keep_alive": value})


@app.post("/api/ai/model")
async def api_ai_model(req: ModelReq):
    """Pilih satu model. Model lain dibongkar dari memori, hanya yang dipilih dimuat."""
    global active_key
    if req.key not in MODELS:
        raise HTTPException(404, "model tidak dikenal")
    tag = MODELS[req.key]["tag"]
    try:
        if tag not in await installed_tags():
            raise HTTPException(409, f"Model belum diunduh. Jalankan: ollama pull {tag}")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "Ollama tidak terjangkau")
    async with ai_lock:                                       # tunggu jawaban yang sedang berjalan selesai
        try:
            for k, m in MODELS.items():
                if k != req.key:
                    await _keep_alive(m["tag"], 0)            # bongkar model lain
            await _keep_alive(tag, "5m")                      # muat model terpilih
        except Exception as e:
            log.warning("ganti model gagal: %s", e)
            raise HTTPException(503, "Gagal memuat model")
        active_key = req.key
        with db() as con:
            con.execute("INSERT OR REPLACE INTO settings(k, v) VALUES('ai_model', ?)", (req.key,))
    with lock:
        state["ai_ok"] = True
    add_event("ai", 0, f"model AI diganti ke {MODELS[req.key]['label']}")
    return {"ok": True, "active": active_key}


@app.get("/api/ai/stats")
def api_ai_stats():
    """Penghitung sejak server menyala: berapa jawaban dari kode, dari AI, dan berapa yang ditolak validator."""
    return {"versi_main": MAIN_VERSION, "versi_ai_logic": LOGIC_VERSION, **ai_stats}


@app.post("/api/chat")
async def api_chat(req: ChatReq):
    t0 = time.time()
    ai_stats["total"] += 1
    names = [z.name for z in cfg.zones]
    an = analyze(req.message, names, now=t0)
    plan = decide(an, names, cfg.pump.pulse_sec, MAX_MANUAL_SEC, [(z.low, z.target) for z in cfg.zones])

    def reply(answer, mode, action=None, label=None, **meta):
        meta.update(mode=mode, model=MODELS[active_key]["tag"], ms=int((time.time() - t0) * 1000), ver=MAIN_VERSION)
        return {"answer": answer, "ai": mode == "ai", "action": action, "mode": mode, "meta": meta,
                "label": label or make_label(mode, MODELS[active_key]["label"])}

    # ---- jalur KODE (tanpa AI): balasan pasti, perintah siram/stop
    if plan.kind == "reply":
        ai_stats["kode"] += 1
        return reply(plan.text, "kode")
    if plan.kind == "water":
        ok, msg = send_pump(plan.zone, plan.sec, "chat")
        if ok:                                                # sama seperti siram manual: batalkan siklus otomatis zona itu
            with lock:
                zstate[plan.zone - 1].update(pulses=0, msg="")
        ai_stats["kode"] += 1
        ai_stats["aksi"] += 1
        action = {"zone": plan.zone, "sec": plan.sec, "executed": ok, "message": msg}
        return reply(water_reply(names[plan.zone - 1], plan.zone, plan.sec, plan.clamped, ok, msg), "kode", action)
    if plan.kind == "stop":
        for z in plan.zones:
            send_pump(z, 0, "chat")
        ai_stats["kode"] += 1
        ai_stats["aksi"] += 1
        label = ", ".join(f"{names[z - 1]} (zona {z})" for z in plan.zones)
        action = {"zone": plan.zones[0] if len(plan.zones) == 1 else 0, "sec": 0, "executed": True,
                  "message": "perintah stop dikirim"}
        return reply(f"Perintah stop dikirim untuk {label}.", "kode", action)

    # ---- jalur AI: kode menyiapkan data, AI merangkai kalimat, kode memeriksa hasilnya
    facts = await asyncio.to_thread(gather_facts, an)
    if an.fast:                                               # fakta sempit: jawaban pasti dari kode, tanpa AI
        ai_stats["kode"] += 1
        return reply(fast_answer(facts, an), "kode")
    ctx = (GENERIC_ADVICE_CTX if an.generic_advice else render_context(facts, an, plan.notes))
    ctx_tokens = est_tokens(ctx)
    summary = render_summary(facts, an, plan.notes)
    with lock:
        ai_ok = state["ai_ok"]
    if not ai_ok:
        ai_stats["fallback"] += 1
        return reply(summary, "fallback", label=make_label("fallback", "", ai_off=True), ctx_tokens_est=ctx_tokens)
    msgs = [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt(ctx, req.message)}]
    async with ai_lock:                                       # satu permintaan AI dalam satu waktu
        try:
            raw, usage = await ollama_chat(msgs)
        except Exception as e:
            log.warning("AI gagal: %s", e)
            ai_stats["fallback"] += 1
            return reply(summary, "fallback", label=make_label("fallback", "", ai_off=True), ctx_tokens_est=ctx_tokens)
    cleaned = clean_answer(raw)
    bocor = looks_like_reasoning(cleaned)                             # penalaran internal / bahasa Inggris
    answer, dropped = refine_answer(cleaned, facts, an)               # buang kalimat yang bertentangan dengan data
    if dropped:
        log.info("kalimat AI dibuang (bertentangan dengan data): %s", dropped)
        ai_stats["dibersihkan"] += 1
    guard = check_answer(answer, ctx, req.message, strict=not an.advice, generic=an.generic_advice)
    if bocor:
        guard.ok, guard.bad_terms = False, ["jawaban berisi penalaran internal atau bahasa Inggris"]
    elif not answer:
        guard.ok, guard.bad_terms = False, ["seluruh jawaban bertentangan dengan data"]
    elif off_topic(answer, facts, an):
        guard.ok, guard.bad_terms = False, ["jawaban tidak membahas tanaman yang ditanyakan"]
    if not guard.ok:
        log.warning("jawaban AI dibuang (angka=%s, istilah=%s): %s", guard.bad_numbers, guard.bad_terms, answer[:200])
        ai_stats["ditolak_validator"] += 1
        label = make_label("fallback", MODELS[active_key]["label"], reason=reason_text(guard.bad_numbers, guard.bad_terms))
        return reply(summary, "fallback", label=label,
                     ctx_tokens_est=ctx_tokens, guard_numbers=guard.bad_numbers, guard_terms=guard.bad_terms,
                     mentah=raw[:400], **usage)
    ai_stats["ai"] += 1
    label = make_label("ai", MODELS[active_key]["label"], dropped=len(dropped), warn=MODELS[active_key]["warn"])
    return reply(answer, "ai", label=label, ctx_tokens_est=ctx_tokens, kalimat_dibuang=len(dropped),
                 **({"mentah": raw[:400]} if dropped else {}), **usage)


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
