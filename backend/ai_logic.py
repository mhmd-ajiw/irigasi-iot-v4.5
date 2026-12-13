"""
Logika AI chat yang bersifat deterministik (tanpa FastAPI dan tanpa SQLite) agar mudah diuji.

Prinsip: KODE yang memahami maksud pertanyaan, memilih tanaman, menjalankan perintah siram/stop,
menghitung statistik riwayat, menyusun konteks ringkas, dan memeriksa angka pada jawaban AI.
Model bahasa (Ollama) hanya merangkai kalimat dari konteks yang sudah disiapkan kode.
"""
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field

VERSION = "4.5"                # dicek uji_ai.py agar tidak salah memasang berkas lama
MAX_HISTORY_H = 168.0          # sama dengan retensi database (prune_db 7 hari)
MIN_HISTORY_H = 5 / 60         # 5 menit
DEFAULT_HISTORY_H = 6.0
DEFAULT_WATER_H = 24.0
CONTEXT_TOKEN_BUDGET = 500     # batas konteks data (PRD FR-2.3)
GENERIC_WORDS = {"tanaman", "zona", "pot", "pompa", "nomor", "tumbuhan", "kebun"}


def est_tokens(text: str) -> int:
    """Perkiraan kasar jumlah token (teks Indonesia ~3 karakter/token). Angka sebenarnya: prompt_eval_count Ollama."""
    return math.ceil(len(text) / 3.0)


# ====================================================================== pemahaman pertanyaan
_ORD = {"pertama": 1, "satu": 1, "kedua": 2, "dua": 2, "ketiga": 3, "tiga": 3,
        "keempat": 4, "empat": 4, "kelima": 5, "lima": 5}
_ZONE_NUM = re.compile(
    r"\b(?:tanaman|zona|pot|pompa|nomor|no)\.?\s*(?:ke-?)?(\d+)\b"
    r"(?!\s*(?:jam|menit|hari|detik|dtk|kali|x\b|ml|%|cm))")
_ZONE_ORD = re.compile(r"\b(?:tanaman|zona|pot|pompa)\s+(pertama|kedua|ketiga|keempat|kelima|satu|dua|tiga|empat|lima)\b")
_ALL = re.compile(r"(?<!tanaman )(?<!zona )(?<!pot )(?<!pompa )\b(semua|seluruh|semuanya|ketiga|ketiganya|masing-masing|tiap|setiap)\b")

_TIME = re.compile(r"(\d+(?:[.,]\d+)?)\s*(menit|mnt|jam|hari)\b")
_SEC = re.compile(r"(\d+)\s*(?:detik|dtk|sekon)\b")
_MIN = re.compile(r"(\d+)\s*menit\b")

_CMD_STRONG = re.compile(r"\b(siram|sirami|siramkan)\b")
_CMD_WEAK = re.compile(r"\b(nyalakan|hidupkan|alirkan)\b")
_CMD_CTX = re.compile(r"\b(pompa|air|zona|tanaman|pot)\b")
_STOP = re.compile(r"\b(stop|setop|hentikan|matikan)\b")
_STOP_CTX = re.compile(r"\b(pompa|siram|penyiraman|tanaman|zona|semua|semuanya)\b")
_NEG = re.compile(r"\b(jangan|tidak|nggak|gak|enggak|tak|batal|batalkan)\b")
_QUESTION = re.compile(r"\b(kapan|apakah|apa|berapa|sudah|belum|pernah|terakhir|kenapa|mengapa|bagaimana|"
                       r"kok|bisakah|haruskah|perlukah|seberapa|mana|siapa)\b")
_COND = re.compile(r"\b(jika|kalau|seandainya|andai|bila|apabila|nanti|besok|lusa|setiap|tiap|rutin|jadwal|otomatis)\b")
_POLITE = re.compile(r"\b(tolong|bisa|coba|mohon|silakan|ayo|please)\b")

_HIST = re.compile(r"\b(rata-rata|rata rata|rerata|tertinggi|terendah|maksimum|minimum|maksimal|minimal|puncak|"
                   r"riwayat|tren|perubahan|grafik|selama|sepanjang|fluktuasi)\b")
_WLOG = re.compile(r"\b(siram\w*|disiram\w*|penyiraman|siraman|menyiram\w*)\b|"
                   r"\b(air yang (?:terpakai|dipakai|keluar)|total air|liter|ml)\b")
_ADVICE = re.compile(r"\b(sebaik(?:nya)?|saran|tips|rekomendasi|ideal|cara merawat|perawatan|layu|menguning|busuk|"
                     r"perlu berapa|butuh berapa|seberapa sering|kenapa mati|merawat)\b")
_SUPPORTED = re.compile(r"\b(kelembap\w*|lembab|kering|basah|tanaman|pompa|siram\w*|zona|anomali|"
                        r"terkunci|otomatis|disiram\w*|penyiraman)\b")

# Pertanyaan fakta sempit: dijawab kode dari data (tanpa AI) karena model kecil sering salah membaca data yang sudah ada.
_HIST_KIND = {
    "avg": re.compile(r"\b(rata-rata|rata rata|rerata)\b"),
    "max": re.compile(r"\b(tertinggi|maksimum|maksimal|puncak)\b"),
    "min": re.compile(r"\b(terendah|minimum|minimal)\b"),
}
_HIST_OTHER = re.compile(r"\b(riwayat|tren|perubahan|grafik|fluktuasi|sepanjang)\b")
# Pertanyaan jadwal/frekuensi penyiraman yang meminta saran: sistem ini berbasis ambang kelembapan, bukan jadwal.
_SCHED = re.compile(r"\b(sebaik(?:nya)?|ideal(?:nya)?|seharus(?:nya)?|bagus(?:nya)?|baik(?:nya)?|perlu|harus)\b.*"
                    r"\b(seberapa sering|berapa kali (?:dalam |per |tiap |setiap )?(?:sehari|seminggu|sepekan|sebulan|hari|minggu)|jadwal)\b"
                    r"|\bjadwal (?:siram|penyiraman|menyiram)\w*")
_FAST = {
    "moist": re.compile(r"\b(berapa|bagaimana)\b.*\b(kelembap\w*|lembab)\b|\b(kelembap\w*)\b.*\b(sekarang|saat ini|terkini)\b"),
    "water": re.compile(r"\bberapa kali\b.*\b(siram|disiram|penyiraman|menyiram)\w*|"
                        r"\b(kapan|terakhir)\b.*\b(disiram|siram|penyiraman)\b"),
    "auto": re.compile(r"\botomatis\b.*\b(aktif|hidup|nyala|mati|jalan|apakah|status)\b|"
                       r"\b(apakah|status)\b.*\botomatis\b"),
    "lock": re.compile(r"\b(terkunci|dikunci|anomali|kunci)\b"),
    "dry": re.compile(r"\bpaling kering\b|\bterkering\b"),
    "wet": re.compile(r"\bpaling (?:basah|lembap\w*)\b|\bterbasah\b"),
    "need": re.compile(r"\b(perlu|harus|butuh)\b\s+(?:segera\s+)?(?:di)?siram\w*"),
    # v4.4: pertanyaan penilaian yang dulu diserahkan ke AI (hasil uji v4.3: Qwen/Gemma salah menilai 16-24%)
    "thirst": re.compile(r"\b(kekurangan|kurang|butuh|perlu)\s+(?:banyak\s+)?air\b|\bkekeringan\b|\bhaus\b"),
    "attn": re.compile(r"\b(perhatian|diperhatikan|aneh|janggal|masalah|bermasalah|gangguan|error|rusak|bahaya|waspada|"
                       r"darurat|ada yang salah|baik-baik saja)\b"),
    "defn": re.compile(r"\b(arti|maksud|apa itu|apa bedanya|perbedaan)\b.*\b(status|kering|normal|basah|batas siram|target)\b"),
    "cond": re.compile(r"\b(kondisi|keadaan|ringkas\w*|gambaran|laporan)\b"),
}
# "apa yang sebaiknya saya lakukan?" -> tindakan per tanaman dari data (bukan saran perawatan umum)
_TODO = re.compile(r"\b(apa|bagaimana)\b.*\b(sebaik|harus|perlu|mesti)\b.*\b(lakukan|dilakukan|kerjakan|dikerjakan)\b|"
                   r"\btindakan\b|\blangkah\b.*\bselanjutnya\b")
_CARE = re.compile(r"\b(layu|menguning|busuk|merawat|perawatan|cara|tips|agar|supaya|biar)\b")
# pertanyaan yang butuh penalaran/perbandingan: tetap ke AI
_WHY = re.compile(r"\b(kenapa|mengapa|penyebab|alasan|bandingkan|dibanding\w*|prediksi|perkiraan)\b")
# pertanyaan konsep/perawatan tanpa menyebut tanaman tertentu ("arti status KERING", "kenapa tanaman membusuk")
_CONCEPT = re.compile(r"\b(arti|maksud|apa itu|apa bedanya|perbedaan|(?:mem)?busuk\w*|layu\w*|menguning|akibat\w*|dampak)\b")
# "kenapa Tanaman 2 turun?": sistem tidak mencatat penyebab, hanya nilai; dijawab kode, bukan dikarang model
_WHYCHG = re.compile(r"\b(kenapa|mengapa)\b.*\b(turun|naik|berkurang|bertambah|berubah|menurun|meningkat)\b")
# pengandaian/akibat umum ("apa akibatnya jika tanaman kekurangan air?") bukan pertanyaan tentang data sekarang
_HYPO = re.compile(r"\b(jika|kalau|bila|apabila|seandainya|akibat\w*|dampak|bahaya\w*)\b")
_COMPARE = re.compile(r"\b(bandingkan|dibandingkan|perbandingan|banding)\b")
_STATE_WORDS = re.compile(r"\b(sekarang|saat ini|kini|hari ini|kondisi|keadaan|terkini)\b")

# (label untuk jawaban, pola pada pertanyaan)
UNSUPPORTED = [
    ("sensor suhu", re.compile(r"\b(suhu|temperatur|temperature|derajat)\b")),
    ("sensor kelembapan udara", re.compile(r"\b(kelembap\w* udara|humidity|kelembaban udara)\b")),
    ("sensor cahaya", re.compile(r"\b(cahaya|lux|intensitas|sinar matahari)\b")),
    ("sensor pH tanah", re.compile(r"\b(ph|keasaman)\b")),
    ("sensor level air tangki", re.compile(r"\b(tangki|toples|level air|volume air|sisa air|air habis|isi air|"
                                           r"ketinggian air|stok air)\b")),
    ("data cuaca", re.compile(r"\b(cuaca|hujan|prakiraan|angin)\b")),
    ("sensor nutrisi/pupuk", re.compile(r"\b(nutrisi|pupuk|npk)\b")),
    ("pemantauan di area tersebut", re.compile(r"\b(garasi|dapur|ruang tamu|kamar|teras|halaman|gudang|kolam)\b")),
]
# kata yang tidak boleh diklaim AI tanpa negasi (pemeriksaan pada jawaban)
_SYSTEM_CLAIM = re.compile(r"\b(sistem|sensor|dashboard|esp32|alat|terdeteksi|terukur|memantau|mengukur|saat ini|sekarang)\b")
_ANSWER_FORBIDDEN = re.compile(r"\b(suhu|temperatur|cuaca|hujan|ph|lux|cahaya|tangki|toples|kelembap\w* udara|humidity)\b")
_NEGATION = re.compile(r"\b(tidak|belum|bukan|tanpa|tak|nggak)\b")


@dataclass
class Analysis:
    text: str
    command: str | None = None                 # "water" | "stop" | None
    sec: int | None = None
    zones: list[int] = field(default_factory=list)
    all_zones: bool = False
    ambiguous: list[tuple[str, list[int]]] = field(default_factory=list)
    out_of_range: list[int] = field(default_factory=list)
    want_hist: bool = False
    hist_h: float = DEFAULT_HISTORY_H
    hist_note: str = ""
    want_wlog: bool = False
    wlog_h: float = DEFAULT_WATER_H
    advice: bool = False
    unsupported: list[str] = field(default_factory=list)
    unsupported_only: bool = False
    blocked_command: bool = False              # ada kata siram tetapi bukan perintah langsung
    fast: str | None = None                    # fakta sempit: "moist" | "water" | "auto" | "lock" | "need" | "hist" | "thirst" | "attn" | "cond" | "todo" | "trend" | "defn" | "whychg" | "compare"
    hist_kinds: list[str] = field(default_factory=list)   # untuk fast == "hist": "avg" | "max" | "min"
    blocked_reason: str = ""                   # "neg" | "cond" | "question" | "other" (bila blocked_command)
    sched: bool = False                        # minta saran jadwal/frekuensi penyiraman
    fast_mixed: bool = False                   # fakta sempit + topik tanpa sensor (mis. "kelembapan dan suhunya")
    generic_advice: bool = False               # saran perawatan umum: AI tidak diberi data sensor sama sekali
    wlog_label: str = "24 jam terakhir"


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", s.lower())


def _strip_nya(w: str) -> str:
    return w[:-3] if len(w) > 5 and w.endswith("nya") else w


def resolve_zones(t: str, names: list[str]):
    """Tentukan tanaman yang disebut. Hasil: (zona_valid, ambigu, di_luar_rentang, semua)."""
    n_zones = len(names)
    zones: set[int] = set()
    out: set[int] = set()
    ambiguous: list[tuple[str, list[int]]] = []
    for m in _ZONE_NUM.finditer(t):
        n = int(m.group(1))
        (zones if 1 <= n <= n_zones else out).add(n)
    for m in _ZONE_ORD.finditer(t):
        n = _ORD[m.group(1)]
        (zones if 1 <= n <= n_zones else out).add(n)

    msg_words = _words(t)
    msg_set = set(msg_words) | {_strip_nya(w) for w in msg_words}
    msg_joined = " ".join(msg_words)
    name_words = [[w for w in _words(nm) if w not in GENERIC_WORDS and not w.isdigit() and len(w) >= 3] for nm in names]
    for i, nm in enumerate(names):                      # frasa nama penuh
        nn = " ".join(_words(nm))
        if nn and re.search(r"\b" + re.escape(nn) + r"\b", msg_joined):
            zones.add(i + 1)
    seen = set()
    for i, ws in enumerate(name_words):                 # kata dari nama
        for w in ws:
            if w not in msg_set or w in seen:
                continue
            owners = [j + 1 for j, ws2 in enumerate(name_words) if w in ws2]
            seen.add(w)
            if len(owners) == 1:
                zones.add(owners[0])
            elif not (set(owners) & zones):             # kata yang sama dipakai >1 tanaman dan belum terpilih
                ambiguous.append((w, owners))
    allz = bool(_ALL.search(t))
    return sorted(zones), ambiguous, sorted(out), allz


def parse_window_h(t: str, now: float | None = None) -> float | None:
    m = _TIME.search(t)
    if m:
        v = float(m.group(1).replace(",", "."))
        unit = m.group(2)
        return v / 60 if unit in ("menit", "mnt") else v * 24 if unit == "hari" else v
    if "setengah jam" in t:
        return 0.5
    if re.search(r"\bsejam\b", t):
        return 1.0
    if re.search(r"\b(sehari|24 jam)\b", t):
        return 24.0
    if re.search(r"\b(seminggu|sepekan)\b", t):
        return 168.0
    if re.search(r"\bhari ini\b", t):
        lt = time.localtime(now if now is not None else time.time())
        return max(0.5, lt.tm_hour + lt.tm_min / 60)
    return None


def detect_command(t: str) -> str | None:
    """Perintah langsung saja. Pertanyaan, kalimat negatif, bersyarat, atau terjadwal TIDAK dijalankan."""
    if _NEG.search(t) or _QUESTION.search(t) or _COND.search(t):
        return None
    if t.rstrip().endswith("?") and not _POLITE.search(t):
        return None
    if _STOP.search(t) and _STOP_CTX.search(t):
        return "stop"
    if _CMD_STRONG.search(t) or (_CMD_WEAK.search(t) and _CMD_CTX.search(t)):
        return "water"
    return None


def _pick_fast(t: str) -> list[str]:
    """Maksud fakta yang cocok. 'cond' (kondisi umum) kalah bila ada maksud yang lebih spesifik."""
    hits = [k for k, rx in _FAST.items() if rx.search(t)]
    if len(hits) > 1 and "cond" in hits:
        hits.remove("cond")
    return hits


def analyze(text: str, names: list[str], now: float | None = None) -> Analysis:
    t = " ".join(text.lower().split())
    t = re.sub(r"\b(\w{3,})nya\b", r"\1", t)          # "suhunya" -> "suhu", "kaktusnya" -> "kaktus"
    an = Analysis(text=text)
    an.zones, an.ambiguous, an.out_of_range, an.all_zones = resolve_zones(t, names)
    an.command = detect_command(t)
    an.blocked_command = an.command is None and bool(_CMD_STRONG.search(t))
    if an.blocked_command:
        an.blocked_reason = ("question" if _QUESTION.search(t) else "neg" if _NEG.search(t)
                             else "cond" if _COND.search(t) else "question" if t.rstrip().endswith("?") else "other")
    an.sched = an.command is None and bool(_SCHED.search(t))

    ms = _SEC.search(t)
    if ms:
        an.sec = int(ms.group(1))
    else:
        mm = _MIN.search(t)
        if mm and an.command == "water":
            an.sec = int(mm.group(1)) * 60

    win = parse_window_h(t, now)
    an.advice = bool(_ADVICE.search(t))
    if _HIST.search(t) or (win is not None and re.search(r"\b(terakhir|lalu|belakangan)\b", t)):
        an.want_hist = True
        h = DEFAULT_HISTORY_H if win is None else win
        if h > MAX_HISTORY_H:
            an.hist_note = (f"Periode diminta {h:g} jam, tetapi riwayat hanya disimpan 7 hari "
                            f"(168 jam); data yang dipakai: 168 jam terakhir.")
            h = MAX_HISTORY_H
        elif h < MIN_HISTORY_H:
            h = MIN_HISTORY_H
        an.hist_h = h
    if _WLOG.search(t) and an.command is None:
        an.want_wlog = True
        if win is not None:
            an.wlog_h = min(max(win, MIN_HISTORY_H), MAX_HISTORY_H)

    if an.want_wlog:
        an.wlog_label = "hari ini" if re.search(r"\bhari ini\b", t) else f"{_dur(an.wlog_h)} terakhir"
    an.unsupported = [label for label, rx in UNSUPPORTED if rx.search(t)]
    rest = t
    for _, rx in UNSUPPORTED:                     # "kelembapan udara" jangan dihitung sebagai topik yang didukung
        rest = rx.sub(" ", rest)
    has_supported = bool(_SUPPORTED.search(rest)) or bool(an.zones) or an.all_zones
    an.unsupported_only = bool(an.unsupported) and not has_supported
    todo = (an.command is None and not an.unsupported and not an.sched and not an.want_hist
            and bool(_TODO.search(t)) and not _CARE.search(t))
    whychg = (an.command is None and not an.unsupported and not an.sched and not an.want_hist
              and bool(_WHYCHG.search(t)) and (bool(an.zones) or "kelembap" in t) and not _HYPO.search(t))
    compare = (an.command is None and not an.unsupported and not an.sched and not an.want_hist
               and bool(_COMPARE.search(t)) and len(an.zones) >= 2 and not an.all_zones)
    if todo:
        an.fast = "todo"
    elif whychg:
        an.fast = "whychg"
    elif compare:
        an.fast = "compare"
    elif (an.command is None and an.unsupported and has_supported and not an.advice and not an.sched
            and not an.want_hist):
        hits = [] if (_WHY.search(rest) or _HYPO.search(rest)) else _pick_fast(rest)
        if len(hits) == 1:                              # bagian yang didukung dijawab kode; sisanya "tidak tersedia"
            an.fast, an.fast_mixed = hits[0], True
    elif an.command is None and not an.advice and not an.unsupported and not an.sched:
        kinds = [k for k, rx in _HIST_KIND.items() if rx.search(t)]
        if an.want_hist:
            if _WHY.search(t) and not (_COMPARE.search(t) and len(an.zones) >= 2):
                pass                                    # butuh penalaran: AI
            elif an.want_wlog and _FAST["water"].search(t):
                an.fast = "water"                       # "berapa kali disiram selama 24 jam"
            elif an.want_wlog:
                pass                                    # campuran riwayat + penyiraman: AI
            elif kinds and not _HIST_OTHER.search(t):   # rata-rata / tertinggi / terendah: dihitung kode
                an.fast, an.hist_kinds = "hist", kinds
            else:                                       # tren/pergerakan: arah dihitung kode dari data awal-akhir
                an.fast = "trend"
        else:
            hits = [] if (_WHY.search(t) or _HYPO.search(t)) else _pick_fast(t)   # "kenapa/bandingkan" butuh penalaran: AI
            if len(hits) == 1:                          # tepat satu maksud; campuran diserahkan ke AI
                an.fast = hits[0]
    an.generic_advice = ((an.advice or bool(_CONCEPT.search(t))) and an.fast is None and an.command is None and not an.zones and not an.all_zones
                         and not an.want_hist and not an.want_wlog and not an.unsupported
                         and not an.sched and not _STATE_WORDS.search(t))
    return an


# ====================================================================== keputusan alur
@dataclass
class Plan:
    kind: str                                   # "reply" | "water" | "stop" | "llm"
    text: str = ""
    zone: int = 0
    zones: list[int] = field(default_factory=list)
    sec: int = 0
    clamped: bool = False
    notes: list[str] = field(default_factory=list)


def join_id(items: list[str]) -> str:
    """["a","b","c"] -> "a, b, dan c" """
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + (", dan " if len(items) > 2 else " dan ") + items[-1]


def zone_list(names: list[str]) -> str:
    return ", ".join(f"{n} (zona {i + 1})" for i, n in enumerate(names))


def decide(an: Analysis, names: list[str], default_sec: int, max_sec: int,
           thresholds: list[tuple[float, float]] | None = None) -> Plan:
    n = len(names)
    # 1) perintah langsung (dijalankan kode, tanpa AI)
    if an.command == "stop":
        zs = an.zones if an.zones and not an.all_zones else list(range(1, n + 1))
        return Plan("stop", zones=zs)
    if an.command == "water":
        if an.out_of_range and not an.zones:
            return Plan("reply", f"Tanaman nomor {', '.join(map(str, an.out_of_range))} tidak ada. "
                                 f"Sistem hanya memiliki {n} tanaman: {zone_list(names)}.")
        if an.ambiguous and not an.zones:
            tok, owners = an.ambiguous[0]
            opts = " atau ".join(f"{names[o - 1]} (zona {o})" for o in owners)
            return Plan("reply", f"Nama \"{tok}\" cocok dengan beberapa tanaman: {opts}. Sebutkan nomor zonanya.")
        if an.all_zones or len(an.zones) > 1:
            return Plan("reply", "Penyiraman hanya bisa satu tanaman dalam satu waktu. "
                                 f"Sebutkan salah satu: {zone_list(names)}.")
        if not an.zones:
            return Plan("reply", f"Tanaman mana yang disiram? Pilih salah satu: {zone_list(names)}.")
        sec = an.sec if an.sec is not None else default_sec
        clamped = sec > max_sec or sec < 1
        sec = int(max(1, min(max_sec, sec)))
        return Plan("water", zone=an.zones[0], sec=sec, clamped=clamped)

    # 1b) kata siram tetapi bukan perintah langsung: larangan atau bersyarat/terjadwal dijawab pasti oleh kode
    if an.blocked_command and an.blocked_reason == "neg":
        return Plan("reply", "Tidak ada penyiraman yang dijalankan. Perintah yang mengandung larangan atau penolakan "
                             "tidak dieksekusi dari chat, dan tidak mengubah pengaturan apa pun. Bila penyiraman otomatis "
                             "ingin dicegah, matikan Mode Penyiraman Otomatis di dashboard.")
    if an.blocked_command and an.blocked_reason == "cond":
        return Plan("reply", "Perintah bersyarat atau terjadwal (misalnya \"kalau ... siram\", \"besok\", \"setiap hari\") "
                             "tidak didukung dari chat, jadi tidak ada penyiraman yang dijalankan. Penyiraman otomatis "
                             "diatur lewat Mode Penyiraman Otomatis di dashboard (berdasarkan batas siram tiap tanaman). "
                             f"Untuk menyiram sekarang, tulis: \"siram {names[0]} 5 detik\".")
    if an.sched:
        th = ""
        if thresholds:
            th = " Batas saat ini: " + "; ".join(
                f"{names[i]} siram ≤{lo:g}%, target {tg:g}%" for i, (lo, tg) in enumerate(thresholds)) + "."
        return Plan("reply", "Sistem ini tidak memakai jadwal tetap. Saat Mode Penyiraman Otomatis aktif, tanaman disiram "
                             "bertahap berdasarkan kelembapan: mulai saat kelembapan ≤ batas siram dan berhenti saat "
                             f"mencapai target.{th} Seberapa sering tanaman disiram bergantung pada kecepatan tanah "
                             "mengering. Untuk melihat frekuensi sebenarnya, tanyakan misalnya: "
                             f"\"berapa kali {names[0]} disiram dalam 24 jam terakhir?\".")

    # 2) tanaman yang tidak ada
    if an.out_of_range and not an.zones and not an.all_zones:
        return Plan("reply", f"Tanaman nomor {', '.join(map(str, an.out_of_range))} tidak ada. "
                             f"Data tersedia hanya untuk {n} tanaman: {zone_list(names)}.")
    # 3) hanya menanyakan hal yang tidak punya sensor
    if an.unsupported_only and not an.advice:
        what = join_id(an.unsupported)
        return Plan("reply", f"Data tidak tersedia. Sistem ini tidak memiliki {what}. "
                             f"Yang dipantau: kelembapan tanah {zone_list(names)}, status pompa, dan riwayat penyiraman.")

    # 4) selebihnya dijawab AI dari data yang disiapkan kode
    notes: list[str] = []
    if an.unsupported:
        notes.append(f"Sistem TIDAK punya {join_id(an.unsupported)}. Untuk bagian itu jawab 'Data tidak tersedia'.")
    if an.out_of_range:
        notes.append(f"Tanaman nomor {', '.join(map(str, an.out_of_range))} tidak ada (hanya 1-{n}).")
    for tok, owners in an.ambiguous:
        notes.append(f"Kata '{tok}' cocok dengan beberapa tanaman: {', '.join(names[o - 1] for o in owners)}.")
    if an.hist_note:
        notes.append(an.hist_note)
    if an.blocked_command:
        notes.append("Chat hanya menjalankan perintah langsung, contoh: 'siram <nama tanaman> 5 detik'. "
                     "Pertanyaan, perintah bersyarat, atau terjadwal tidak dijalankan.")
    return Plan("llm", notes=notes)


def water_reply(name: str, zone: int, sec: int, clamped: bool, ok: bool, msg: str) -> str:
    if ok:
        s = f"Menyiram {name} (zona {zone}) selama {sec} detik."
        if clamped:
            s += " Durasi disesuaikan ke batas yang diizinkan (1-10 detik)."
        return s
    return f"Penyiraman {name} (zona {zone}) ditolak: {msg}."


# ====================================================================== statistik (murni, dari data yang diberikan)
def trend_of(rows: list, zone_idx: int) -> str:
    """rows: (ts, m1, m2, m3) urut waktu, ~15 menit terakhir. Hasil: naik | turun | stabil | belum cukup data."""
    pts = [(r[0], r[1 + zone_idx]) for r in rows if r[1 + zone_idx] is not None]
    if len(pts) < 6 or pts[-1][0] - pts[0][0] < 300:
        return "belum cukup data"

    def med(v):
        v = sorted(v)
        return v[len(v) // 2]
    d = med([p[1] for p in pts[-3:]]) - med([p[1] for p in pts[:3]])
    return "naik" if d >= 2 else "turun" if d <= -2 else "stabil"


def hist_stats(rows: list, n_zones: int = 3) -> dict:
    """rows: (ts, m1, m2, m3) urut waktu. Hasil per zona: n, min(+waktu), maks(+waktu), rata-rata, awal, akhir."""
    zs = {i + 1: {"n": 0, "sum": 0.0, "min": None, "min_ts": None, "max": None, "max_ts": None,
                  "first": None, "last": None} for i in range(n_zones)}
    for r in rows:
        ts = r[0]
        for i in range(n_zones):
            v = r[1 + i]
            if v is None:
                continue
            z = zs[i + 1]
            z["n"] += 1
            z["sum"] += v
            if z["min"] is None or v < z["min"]:
                z["min"], z["min_ts"] = v, ts
            if z["max"] is None or v > z["max"]:
                z["max"], z["max_ts"] = v, ts
            if z["first"] is None:
                z["first"] = v
            z["last"] = v
    for z in zs.values():
        z["avg"] = round(z["sum"] / z["n"], 1) if z["n"] else None
    return {"n": len(rows), "first_ts": rows[0][0] if rows else None,
            "last_ts": rows[-1][0] if rows else None, "zones": zs}


# ====================================================================== penyusunan konteks (diet data)
def _pct(v) -> str:
    return "-" if v is None else f"{v:.1f}%"


def _g(v) -> str:
    return f"{v:g}"


def _when(ts: float, now: float) -> str:
    lt = time.localtime(ts)
    if time.strftime("%Y%m%d", lt) == time.strftime("%Y%m%d", time.localtime(now)):
        return time.strftime("%H:%M", lt)
    return time.strftime("%m-%d %H:%M", lt)


def _dur(h: float) -> str:
    if h < 1:
        return f"{round(h * 60)} menit"
    return f"{int(h)} jam" if abs(h - round(h)) < 1e-6 else f"{h:.1f} jam"


def zone_label(z: dict) -> str:
    m = z["moist"]
    if m is None:
        return "TIDAK ADA DATA"
    if m <= z["low"]:
        return "KERING"
    if m >= z["target"]:
        return "BASAH"
    return "NORMAL"


def derive_findings(f: dict) -> list[str]:
    out: list[str] = []
    zs = f["zones"]
    age = f.get("age")
    if not f["online"]:
        if age is None:
            out.append("ESP32 OFFLINE: belum ada data sensor sejak server dinyalakan; kondisi tanaman tidak diketahui.")
        else:
            out.append(f"ESP32 OFFLINE atau data basi: nilai kelembapan adalah pembacaan terakhir ({age / 60:.0f} menit lalu); "
                       "kondisi sekarang tidak diketahui.")
    if not f["auto"]:
        out.append("Mode otomatis MATI: tidak ada penyiraman otomatis.")
    with_data = [z for z in zs if z["moist"] is not None]
    if with_data:
        dry = min(with_data, key=lambda z: z["moist"])
        out.append(f"Terkering saat ini: Z{dry['i']} {dry['name']} ({_pct(dry['moist'])}).")
    below = [z["name"] for z in with_data if z["moist"] <= z["low"]]
    if below:
        out.append(f"Di bawah batas siram: {', '.join(below)}.")
    for z in zs:
        if z["locked"]:
            out.append(f"Z{z['i']} {z['name']} TERKUNCI karena anomali (kelembapan tidak naik setelah disiram); "
                       "periksa selang/pompa lalu buka kunci di dashboard.")
    return out[:5]


def _zone_line(z: dict, now: float) -> str:
    lw = z.get("last_water")
    last = f"terakhir disiram {_when(lw, now)}" if lw else "tidak ada catatan siram 7 hari terakhir"
    s = (f"Z{z['i']} {z['name']}: {_pct(z['moist'])} {zone_label(z)}; batas siram ≤{_g(z['low'])}%, "
         f"target {_g(z['target'])}%; pompa {'MENYALA' if z['pump'] else 'mati'}; "
         f"tren 15 mnt: {z.get('trend') or 'belum cukup data'}; {last}")
    if z["locked"]:
        s += "; TERKUNCI (anomali)"
    elif z.get("cycle"):
        s += f"; {z['cycle']}"
    return s


def build_sections(f: dict, an: Analysis, notes: list[str]) -> list[dict]:
    now = f["now"]
    secs: list[dict] = []
    status = "online" if f["online"] else "OFFLINE"
    if f.get("age") is not None:
        status += f" (data {f['age']:.0f} dtk lalu)"
    secs.append({"key": "head", "prio": 100, "title": "WAKTU",
                 "text": f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(now))} | ESP32: {status} | "
                         f"Mode otomatis: {'AKTIF' if f['auto'] else 'MATI'}"})
    secs.append({"key": "zones", "prio": 100, "title": "TANAMAN",
                 "text": "\n".join(_zone_line(z, now) for z in f["zones"])})
    finds = derive_findings(f)
    if finds:
        secs.append({"key": "finds", "prio": 90, "title": "TEMUAN", "text": "\n".join("- " + x for x in finds)})
    if notes:
        secs.append({"key": "notes", "prio": 95, "title": "CATATAN", "text": "\n".join("- " + x for x in notes)})

    h = f.get("hist")
    if h is not None:
        focus = an.zones if an.zones and not an.all_zones else [z["i"] for z in f["zones"]]
        title = f"RIWAYAT {_dur(f['hist_hours'])} terakhir"
        if not h["n"]:
            secs.append({"key": "hist", "prio": 80, "title": title, "text": "tidak ada data tersimpan pada periode ini."})
        else:
            span_h = (h["last_ts"] - h["first_ts"]) / 3600
            head = f"{h['n']} data"
            if span_h < 0.8 * f["hist_hours"]:
                head += f"; data baru tercatat {span_h:.1f} jam (lebih pendek dari periode diminta)"
            lines = [head]
            for i in focus:
                z = h["zones"][i]
                nm = f["zones"][i - 1]["name"]
                if not z["n"]:
                    lines.append(f"Z{i} {nm}: tidak ada data")
                    continue
                lines.append(f"Z{i} {nm}: awal {_pct(z['first'])}, akhir {_pct(z['last'])}, "
                             f"min {_pct(z['min'])} ({_when(z['min_ts'], now)}), "
                             f"maks {_pct(z['max'])} ({_when(z['max_ts'], now)}), rata-rata {_pct(z['avg'])}")
            secs.append({"key": "hist", "prio": 80, "title": title, "text": "\n".join(lines)})

    w = f.get("wlog")
    if w is not None:
        title = f"PENYIRAMAN {_dur(f['wlog_hours'])} terakhir"
        parts = []
        for z in f["zones"]:
            r = w["zones"].get(z["i"], {"n": 0, "ml": 0})
            parts.append(f"Z{z['i']} {z['name']}: {r['n']}x, {r['ml']:.0f} mL")
        txt = "; ".join(parts)
        if w.get("anomalies"):
            txt += f"; anomali tercatat: {w['anomalies']}x"
        secs.append({"key": "wlog", "prio": 70, "title": title, "text": txt})

    ev = f.get("events") or []
    if ev:
        lines = []
        for e in ev:
            zn = f" Z{e['zone']}" if e["zone"] else ""
            lines.append(f"{_when(e['ts'], now)} {e['kind']}{zn} {str(e['text'])[:60]}")
        secs.append({"key": "events", "prio": 40, "title": "KEJADIAN TERBARU", "text": "\n".join(lines)})
    return secs


def render_context(f: dict, an: Analysis, notes: list[str] | None = None, budget: int = CONTEXT_TOKEN_BUDGET) -> str:
    secs = build_sections(f, an, notes or [])

    def join(ss):
        return "\n".join(f"[{s['title']}] " + (s["text"] if "\n" not in s["text"] else "\n" + s["text"]) for s in ss)
    text = join(secs)
    while est_tokens(text) > budget:                 # buang bagian berprioritas terendah
        droppable = [s for s in secs if s["prio"] < 100]
        if not droppable:
            break
        low = min(droppable, key=lambda s: s["prio"])
        secs.remove(low)
        text = join(secs)
    return text


def fast_answer(f: dict, an: Analysis) -> str:
    """Jawaban pasti untuk pertanyaan fakta sempit. Semua angka langsung dari data."""
    s = _fast_core(f, an)
    if an.fast_mixed and s:
        s += f" Data tidak tersedia: sistem tidak memiliki {join_id(an.unsupported)}."
    return s


def _fast_core(f: dict, an: Analysis) -> str:
    now = f["now"]
    zs = f["zones"]
    focus = [z for z in zs if z["i"] in an.zones] if an.zones and not an.all_zones else zs
    off = not f["online"]
    if an.fast == "moist":
        with_data = [z for z in focus if z["moist"] is not None]
        if not with_data:
            return "Belum ada data kelembapan: ESP32 offline atau belum mengirim data."
        parts = [f"{z['name']}: {_pct(z['moist'])} ({zone_label(z)}; batas siram ≤{_g(z['low'])}%, target {_g(z['target'])}%)"
                 for z in with_data]
        s = "; ".join(parts) + "."
        if off:
            s = "ESP32 OFFLINE atau data basi, ini pembacaan terakhir. " + s
        return s
    if an.fast == "water":
        w = (f.get("wlog") or {"zones": {}})["zones"]
        parts = []
        for z in focus:
            r = w.get(z["i"], {"n": 0, "ml": 0})
            lw = z.get("last_water")
            last = f"terakhir disiram {_when(lw, now)}" if lw else "tidak ada catatan siram dalam 7 hari terakhir"
            parts.append(f"{z['name']}: {r['n']}x disiram ({r['ml']:.0f} mL) {an.wlog_label}; {last}")
        return "; ".join(parts) + "."
    if an.fast == "auto":
        s = f"Mode otomatis {'AKTIF' if f['auto'] else 'MATI'}."
        if off:
            s += " ESP32 sedang OFFLINE, sehingga penyiraman otomatis tidak berjalan."
        return s
    if an.fast == "lock":
        locked = [z for z in focus if z["locked"]]
        if locked:
            return "; ".join(f"{z['name']} TERKUNCI karena anomali (kelembapan tidak naik setelah disiram); "
                             "periksa selang/pompa lalu buka kunci di dashboard" for z in locked) + "."
        s = "Tidak ada tanaman yang terkunci karena anomali."
        if off:
            s += " Catatan: ESP32 OFFLINE, ini status terakhir yang diketahui."
        return s
    if an.fast in ("dry", "wet"):
        with_data = [z for z in zs if z["moist"] is not None]
        if not with_data:
            return "Belum ada data kelembapan: ESP32 offline atau belum mengirim data."
        z = (min if an.fast == "dry" else max)(with_data, key=lambda x: x["moist"])
        s = (f"{'Terkering' if an.fast == 'dry' else 'Terbasah'} saat ini: {z['name']} (zona {z['i']}) "
             f"{_pct(z['moist'])}, {zone_label(z)}; batas siram ≤{_g(z['low'])}%, target {_g(z['target'])}%.")
        if off:
            s += " Catatan: ESP32 OFFLINE atau data basi, ini pembacaan terakhir."
        return s
    if an.fast == "need":
        parts = []
        for z in focus:
            m = z["moist"]
            if m is None:
                parts.append(f"{z['name']}: tidak diketahui (belum ada data kelembapan)")
            elif m <= z["low"]:
                parts.append(f"{z['name']}: YA, perlu disiram ({_pct(m)} KERING, sudah di bawah atau sama dengan batas siram {_g(z['low'])}%)")
            else:
                parts.append(f"{z['name']}: belum perlu ({_pct(m)} {zone_label(z)}, di atas batas siram {_g(z['low'])}%; target {_g(z['target'])}%)")
        s = "; ".join(parts) + "."
        if any(z["moist"] is not None and z["moist"] <= z["low"] for z in focus):
            s += (" Mode otomatis AKTIF, jadi tanaman yang kering akan disiram otomatis." if f["auto"] else
                  " Mode otomatis MATI, jadi tidak akan disiram otomatis; siram manual lewat dashboard atau perintah chat.")
        if off:
            s += " Catatan: ESP32 OFFLINE atau data basi, ini pembacaan terakhir."
        return s
    if an.fast == "hist":
        h = f.get("hist")
        label = _dur(f["hist_hours"])
        if not h or not h["n"]:
            return f"Tidak ada data kelembapan tersimpan pada {label} terakhir."
        lines = []
        for z in focus:
            st = h["zones"][z["i"]]
            if not st["n"]:
                lines.append(f"{z['name']}: tidak ada data pada periode ini")
                continue
            bits = []
            for k in an.hist_kinds:
                if k == "avg":
                    bits.append(f"rata-rata {_pct(st['avg'])}")
                elif k == "max":
                    bits.append(f"tertinggi {_pct(st['max'])} ({_when(st['max_ts'], now)})")
                else:
                    bits.append(f"terendah {_pct(st['min'])} ({_when(st['min_ts'], now)})")
            lines.append(f"{z['name']}: " + ", ".join(bits))
        span_h = (h["last_ts"] - h["first_ts"]) / 3600
        tail = f"Dasar: {h['n']} data, {label} terakhir"
        if span_h < 0.8 * f["hist_hours"]:
            tail += f" (data baru tercatat {span_h:.1f} jam)"
        return "Kelembapan " + "; ".join(lines) + f". {tail}."
    if an.fast == "trend":
        return _trend_answer(f, focus)
    if an.fast == "thirst":
        return _thirst_answer(f, focus, all_zones=focus is zs or len(focus) == len(zs))
    if an.fast == "attn":
        return _attn_answer(f, focus)
    if an.fast == "todo":
        return _todo_answer(f, focus)
    if an.fast == "cond":
        return _cond_answer(f, focus)
    if an.fast == "defn":
        return _defn_answer(f)
    if an.fast == "whychg":
        return _whychg_answer(f, focus)
    if an.fast == "compare":
        return _compare_answer(f, focus)
    return ""


# ---- v4.4: penilaian dihitung kode (kategori KERING = kelembapan <= batas siram, sama seperti zone_label)
def _is_dry(z: dict) -> bool:
    return z["moist"] is not None and z["moist"] <= z["low"]


def _offline_text(f: dict) -> str:
    age = f.get("age")
    if age is None:
        return "ESP32 OFFLINE: belum ada data sensor sejak server dinyalakan"
    return f"ESP32 OFFLINE atau data basi (pembacaan terakhir {age / 60:.0f} menit lalu)"


def _issues(f: dict, focus: list[dict]) -> list[str]:
    out: list[str] = []
    if not f["online"]:
        out.append(_offline_text(f))
    if not f["auto"]:
        out.append("mode otomatis MATI sehingga tidak ada penyiraman otomatis")
    for z in focus:
        if z["locked"]:
            out.append(f"{z['name']} TERKUNCI karena anomali (kelembapan tidak naik setelah disiram)")
        if z["moist"] is None:
            out.append(f"{z['name']}: belum ada data kelembapan")
        elif _is_dry(z):
            out.append(f"{z['name']} {_pct(z['moist'])} KERING, sudah di bawah atau sama dengan batas siram {_g(z['low'])}%")
    return out


def _driest_text(focus: list[dict]) -> str:
    wd = [z for z in focus if z["moist"] is not None]
    if not wd:
        return ""
    z = min(wd, key=lambda x: x["moist"])
    return f"Terkering: {z['name']} {_pct(z['moist'])} {zone_label(z)} (batas siram ≤{_g(z['low'])}%)."


def _wet_note(focus: list[dict]) -> str:
    wet = [z["name"] for z in focus if z["moist"] is not None and zone_label(z) == "BASAH"]
    if not wet:
        return ""
    return f" Info: {join_id(wet)} berstatus BASAH (di atas target); sistem tidak menyiram tanaman yang sudah basah."


def _thirst_answer(f: dict, focus: list[dict], all_zones: bool = True) -> str:
    dry = [z for z in focus if _is_dry(z)]
    if dry:
        s = "Ya, ada yang kekurangan air (kelembapan ≤ batas siram): " + "; ".join(
            f"{z['name']} {_pct(z['moist'])} (batas siram ≤{_g(z['low'])}%)" for z in dry) + "."
        s += (" Mode otomatis AKTIF, jadi akan disiram otomatis." if f["auto"] else
              " Mode otomatis MATI, jadi tidak akan disiram otomatis; siram manual lewat dashboard atau perintah chat.")
    else:
        who = "tanaman" if all_zones else join_id([z["name"] for z in focus])
        s = (f"Tidak ada {who} yang kekurangan air: semua di atas batas siram. " if all_zones else
             f"{who} tidak kekurangan air: di atas batas siram. ") + _driest_text(focus)
        s += _wet_note(focus)
    nod = [z["name"] for z in focus if z["moist"] is None]
    if nod:
        s += f" Belum ada data kelembapan: {join_id(nod)}."
    if not f["online"]:
        s += f" Catatan: {_offline_text(f)}; ini pembacaan terakhir."
    return s.strip()


def _attn_answer(f: dict, focus: list[dict]) -> str:
    issues = _issues(f, focus)
    if issues:
        s = "Yang perlu diperhatikan: " + "; ".join(issues) + "."
    else:
        s = ("Tidak ada masalah terdeteksi: ESP32 online, mode otomatis AKTIF, tidak ada tanaman terkunci, "
             "dan tidak ada tanaman di bawah batas siram. ") + _driest_text(focus)
    return (s + _wet_note(focus)).strip()


def _todo_answer(f: dict, focus: list[dict]) -> str:
    acts: list[str] = []
    if not f["online"]:
        acts.append(f"Periksa daya dan WiFi ESP32: {_offline_text(f)}, kondisi tanaman tidak bisa dipastikan")
    for z in focus:
        if z["locked"]:
            acts.append(f"Periksa selang dan pompa {z['name']}, lalu buka kunci di dashboard (TERKUNCI karena anomali)")
        elif z["moist"] is None:
            acts.append(f"{z['name']}: belum ada data kelembapan, periksa sensornya")
        elif _is_dry(z):
            acts.append(f"{z['name']} {_pct(z['moist'])} KERING (batas siram ≤{_g(z['low'])}%): " +
                        ("mode otomatis AKTIF, akan disiram otomatis" if f["auto"] else
                         "siram manual lewat dashboard atau perintah chat karena mode otomatis MATI"))
    if not f["auto"] and not any(_is_dry(z) for z in focus):
        acts.append("Mode otomatis MATI: aktifkan di dashboard bila ingin penyiraman otomatis")
    if acts:
        return "Tindakan: " + "; ".join(acts) + "."
    return ("Tidak ada tindakan yang diperlukan sekarang: semua tanaman di atas batas siram dan mode otomatis AKTIF. "
            + _driest_text(focus) + _wet_note(focus)).strip()


def _zone_text(z: dict, now: float) -> str:
    if z["moist"] is None:
        return f"{z['name']} (zona {z['i']}): belum ada data kelembapan."
    lw = z.get("last_water")
    last = f"terakhir disiram {_when(lw, now)}" if lw else "tidak ada catatan siram 7 hari terakhir"
    s = (f"{z['name']} (zona {z['i']}): {_pct(z['moist'])} {zone_label(z)} (batas siram ≤{_g(z['low'])}%, "
         f"target {_g(z['target'])}%), pompa {'MENYALA' if z['pump'] else 'mati'}, "
         f"tren 15 menit {z.get('trend') or 'belum cukup data'}, {last}")
    if z["locked"]:
        s += ", TERKUNCI (anomali)"
    return s + "."


def _cond_answer(f: dict, focus: list[dict]) -> str:
    head = f"ESP32 {'online' if f['online'] else 'OFFLINE'}, mode otomatis {'AKTIF' if f['auto'] else 'MATI'}."
    s = head + " " + " ".join(_zone_text(z, f["now"]) for z in focus)
    if len(focus) > 1:
        d = _driest_text(focus)
        if d:
            s += " " + d
    if not f["online"]:
        s += " Catatan: data basi, ini pembacaan terakhir."
    return s


def _defn_answer(f: dict) -> str:
    per = "; ".join(f"{z['name']} ≤{_g(z['low'])}% / {_g(z['target'])}%" for z in f["zones"])
    return ("KERING: kelembapan sama dengan atau di bawah batas siram (syarat penyiraman otomatis). "
            "NORMAL: di antara batas siram dan target. BASAH: sama dengan atau di atas target (tidak disiram). "
            f"Batas siram / target diatur per tanaman, saat ini: {per}.")


def _whychg_answer(f: dict, focus: list[dict]) -> str:
    return ("Sistem hanya mencatat nilai kelembapan dan penyiraman, bukan penyebab perubahannya, sehingga penyebabnya "
            "tidak bisa dipastikan dari data. Yang tercatat: " + " ".join(_zone_text(z, f["now"]) for z in focus))


def _compare_answer(f: dict, focus: list[dict]) -> str:
    s = " ".join(_zone_text(z, f["now"]) for z in focus)
    wd = sorted((z for z in focus if z["moist"] is not None), key=lambda z: z["moist"])
    if len(wd) >= 2:
        a, b = wd[0], wd[-1]
        s += (f" Perbandingan: {a['name']} ({_pct(a['moist'])}) lebih kering daripada {b['name']} ({_pct(b['moist'])})."
              if a["moist"] != b["moist"] else " Perbandingan: kelembapan keduanya sama.")
    return s


def _trend_answer(f: dict, focus: list[dict]) -> str:
    h = f.get("hist")
    label = _dur(f["hist_hours"])
    if not h or not h["n"]:
        return f"Tidak ada data kelembapan tersimpan pada {label} terakhir."
    now = f["now"]
    lines = []
    for z in focus:
        st = h["zones"][z["i"]]
        if not st["n"]:
            lines.append(f"{z['name']}: tidak ada data pada periode ini")
            continue
        d = st["last"] - st["first"]
        arah = "stabil" if abs(d) < 2 else ("naik" if d > 0 else "turun")
        extra = f"; pernah menyentuh batas siram ({_g(z['low'])}%)" if st["min"] <= z["low"] else ""
        lines.append(f"{z['name']}: {arah} ({_pct(st['first'])} → {_pct(st['last'])}, {d:+.1f} poin); "
                     f"min {_pct(st['min'])} ({_when(st['min_ts'], now)}), maks {_pct(st['max'])} "
                     f"({_when(st['max_ts'], now)}), rata-rata {_pct(st['avg'])}{extra}")
    span_h = (h["last_ts"] - h["first_ts"]) / 3600
    tail = f"Dasar: {h['n']} data, {label} terakhir"
    if span_h < 0.8 * f["hist_hours"]:
        tail += f" (data baru tercatat {span_h:.1f} jam)"
    return "Tren kelembapan " + "; ".join(lines) + f". {tail}."


def reason_text(bad_numbers: list, bad_terms: list) -> str:
    """Alasan jawaban model ditolak, dalam bahasa awam (untuk label di dashboard)."""
    r = []
    if bad_numbers:
        r.append("memuat angka yang tidak ada di data sistem")
    for t in bad_terms:
        if "penalaran" in t:
            r.append("berisi penalaran internal atau bahasa Inggris, bukan jawaban")
        elif "bertentangan" in t:
            r.append("isinya bertentangan dengan data (mis. menyatakan data tidak ada padahal ada)")
        else:
            r.append("menyebut sensor atau data yang tidak dimiliki sistem")
    return "; ".join(dict.fromkeys(r)) or "tidak sesuai dengan data sistem"


def make_label(mode: str, model: str, dropped: int = 0, reason: str = "", ai_off: bool = False, warn: str = "") -> dict:
    """Label keandalan jawaban untuk ditampilkan di dashboard. level: pasti | ai | sebagian | ditolak | ringkasan."""
    if mode == "kode":
        return {"level": "pasti", "teks": "Dijawab langsung dari data dan aturan sistem, bukan tebakan AI."}
    if mode == "ai":
        if dropped:
            t = (f"Dijawab {model}. {dropped} kalimat dibuang karena bertentangan dengan data. "
                 "Kesimpulan lain tetap bisa keliru; cocokkan dengan kartu tanaman.")
            return {"level": "sebagian", "teks": t + (f" {warn}" if warn else "")}
        t = (f"Dijawab {model}. Angka sudah dicocokkan dengan data sistem, tetapi kesimpulan model bisa keliru; "
             "cocokkan dengan kartu tanaman.")
        return {"level": "ai", "teks": t + (f" {warn}" if warn else "")}
    if ai_off:
        return {"level": "ringkasan", "teks": "AI lokal tidak aktif atau gagal menjawab. Yang ditampilkan adalah ringkasan otomatis dari data sistem."}
    return {"level": "ditolak", "teks": (f"Jawaban {model} DITOLAK karena tidak akurat ({reason}). "
                                         "Yang ditampilkan adalah ringkasan otomatis dari data sistem.")}


_FRIENDLY = {"WAKTU": "Waktu", "TANAMAN": "Kondisi tanaman", "TEMUAN": "Temuan", "CATATAN": "Catatan",
             "KEJADIAN TERBARU": "Kejadian terbaru"}


def render_summary(f: dict, an: Analysis, notes: list[str] | None = None) -> str:
    """Ringkasan tanpa AI (AI mati, gagal, atau jawabannya ditolak validator). Angkanya sama dengan konteks."""
    secs = build_sections(f, an, notes or [])
    out = []
    for s in secs:
        title = _FRIENDLY.get(s["title"], s["title"].capitalize())
        out.append(f"{title}:\n{s['text']}")
    return "\n\n".join(out)


# ====================================================================== prompt
SYSTEM_PROMPT = (
    "Kamu asisten sistem penyiraman tanaman otomatis (3 tanaman, sensor kelembapan tanah, 3 pompa).\n"
    "ATURAN:\n"
    "1. Jawab HANYA dari blok DATA. Jangan menebak dan jangan memakai angka atau fakta dari luar DATA.\n"
    "2. Salin angka persis seperti di DATA. Jangan membulatkan, menghitung, atau membuat angka baru.\n"
    "3. Tulis \"Data tidak tersedia\" HANYA jika informasinya benar-benar tidak ada di DATA. "
    "Jika DATA memuat jawabannya (termasuk jumlah 0x, tidak ada yang TERKUNCI, atau status OFFLINE), jawab dari situ.\n"
    "4. Jika ESP32 OFFLINE atau nilai kelembapan tidak ada, sebutkan itu sebagai alasannya.\n"
    "5. Hanya jika CATATAN menyebut sistem tidak punya suatu sensor, nyatakan itu. Jangan menyinggung sensor pada pertanyaan lain.\n"
    "6. Untuk pertanyaan riwayat, sebutkan periode datanya.\n"
    "7. Kamu tidak bisa menyiram atau mengubah pengaturan lewat jawaban ini. Jika CATATAN menyebut perintah tidak dijalankan, "
    "jelaskan bentuk perintah yang benar.\n"
    "8. Bahasa Indonesia semiformal, maksimal 4 kalimat, tanpa tabel dan tanpa markdown.\n"
    "9. Hanya untuk pertanyaan saran perawatan umum (DATA tidak memuat angka sensor): boleh memberi saran perawatan yang lazim, "
    "awali dengan \"Saran umum:\", maksimal 3 kalimat, tanpa angka apa pun, dan jangan menyarankan jadwal, durasi, atau volume "
    "penyiraman.\n"
    "10. Berhenti setelah pertanyaan terjawab. Jangan menambah kalimat penutup atau penjelasan sensor yang tidak ditanyakan."
)


def user_prompt(context: str, question: str) -> str:
    return f"DATA:\n{context}\n\nPERTANYAAN: {question}\n\nJAWABAN:"


# ====================================================================== validator jawaban AI
_NUM = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)(\s*%)?")


def _numbers(text: str):
    out = []
    for m in _NUM.finditer(text):
        out.append((float(m.group(1).replace(",", ".")), bool(m.group(2))))
    return out


def _match(x: float, pool) -> bool:
    for v in pool:
        if abs(x - v) < 1e-6:
            return True
        if float(x).is_integer() and not float(v).is_integer() and int(x) in (math.floor(v), math.ceil(v), round(v)):
            return True                              # pembulatan wajar (22.5 -> 22/23)
    return False


@dataclass
class Guard:
    ok: bool
    bad_numbers: list[float] = field(default_factory=list)
    bad_terms: list[str] = field(default_factory=list)


def check_answer(answer: str, context: str, question: str, strict: bool = True, generic: bool = False) -> Guard:
    """Semua angka persen harus ada di konteks. Mode strict: semua angka lain juga. Tanpa klaim sensor yang tidak ada."""
    ctx_nums = _numbers(context)
    ctx_all = {v for v, _ in ctx_nums}
    ctx_pct = {v for v, p in ctx_nums if p}
    q_all = {v for v, _ in _numbers(question)}
    base = {0.0, 1.0, 2.0, 3.0}
    bad_nums: list[float] = []
    for v, is_pct in _numbers(answer):
        if is_pct:
            if not _match(v, ctx_pct):
                bad_nums.append(v)
        elif strict and not _match(v, ctx_all | q_all | base):
            bad_nums.append(v)
    bad_terms: list[str] = []
    for sent in re.split(r"[.!?\n]+", answer.lower()):
        m = _ANSWER_FORBIDDEN.search(sent)
        if m and not _NEGATION.search(sent):
            if generic and not _SYSTEM_CLAIM.search(sent):
                continue                    # saran umum ("tanaman butuh cahaya") bukan klaim tentang sensor sistem
            bad_terms.append(m.group(0))
    return Guard(not bad_nums and not bad_terms, bad_nums, bad_terms)


_UNAVAIL = re.compile(r"\b(?:tidak|belum) tersedia\b|\b(?:tidak|belum) ada data\b")
_SENSOR_HABIT = re.compile(r"\b(?:sistem ini|sistem)\b.*\b(?:hanya )?(?:memiliki|punya|mempunyai)\b.*\b(?:sensor|data)\b")
_RECOMMEND = re.compile(r"\b(pertimbangkan|sebaiknya|disarankan|dianjurkan|anjuran|rekomendasi|idealnya|jadwalkan|"
                        r"setiap|tiap|rutin|per hari|per minggu)\b")
_QTY = re.compile(r"\d+(?:[.,]\d+)?\s*(?:menit|mnt|detik|dtk|ml|jam|hari|kali|x|liter)\b")
_UNWATERED = re.compile(r"\b(?:belum|tidak) pernah (?:di)?siram\w*|\bbelum (?:di)?siram\w*|\btidak (?:di)?siram\w*")


_NEUTRAL_DRY = re.compile(r"\b(?:paling|ter|lebih|tidak|belum|kurang|bukan)\s?kering\b|\bterkering\b")
_NEUTRAL_WET = re.compile(r"\b(?:paling|ter|lebih|tidak|belum|kurang|bukan)\s?basah\b|\bterbasah\b")
_IMPERATIVE = re.compile(r"\b(jangan|pastikan|sebaiknya|biarkan|hindari|lakukan|siram lagi|segera)\b")
_CLAUSE = re.compile(r"(?<!\d),|,(?!\d)|;|\b(?:sedangkan|sementara|namun|tetapi)\b")
_NEUTRAL_NORM = re.compile(r"\b(?:tidak|belum|kurang|bukan|di bawah|di atas|mendekati|batas)\s+(?:batas\s+)?normal\b")
_STATUS_WORD = re.compile(r"\b(kering|normal|basah)\b")
_BELOW = re.compile(r"\b(?:di bawah|kurang dari|lebih rendah dari)\s+(?:batas|ambang)\b")
_ABOVE = re.compile(r"\b(?:melebihi|di atas|lewat)\s+(?:batas|ambang)\s+(?:siram|minimum|bawah)\b")
_NEED_CLAIM = re.compile(r"\b(?:kekurangan air|kurang air|perlu (?:di)?siram\w*|perlu air|butuh (?:air|(?:di)?siram\w*)|harus (?:di)?siram\w*)\b")
_NEED_ATTN = re.compile(r"\b(?:perlu (?:di)?perhatian\w*|kekurangan|kurang|butuh|perlu)\b")
_BELOW_NORMAL = re.compile(r"\bdi bawah (?:batas )?(?:kelembapan )?normal\b|\bkurang dari normal\b")
_MODE_ZONE = re.compile(r"\bdalam mode (?:mati|aktif|menyala)\b")


def off_topic(answer: str, f: dict, an: Analysis) -> bool:
    """Pertanyaan menyebut tanaman tertentu, tetapi jawaban tidak menyebut tanaman itu dan tidak berisi data sama sekali
    (hasil uji v4.4: jawaban umum 'kelembapan tanah adalah faktor penting ...' lolos untuk 'Bandingkan Tanaman 1 dan 2')."""
    if not an.zones or an.generic_advice:
        return False
    low = answer.lower()
    if re.search(r"\d", low):
        return False
    return not any(z["i"] in an.zones and (z["name"].lower() in low or re.search(rf"\bz{z['i']}\b", low)) for z in f["zones"])


def _zones_in(text: str, f: dict) -> list[dict]:
    ids = set(re.findall(r"\bz(\d)\b", text))
    return [z for z in f["zones"] if z["name"].lower() in text or str(z["i"]) in ids and f"z{z['i']}" in text]


def contradicts_label(sentence: str, f: dict) -> bool:
    """Klaim 'kering' / 'basah' tentang SATU tanaman yang bertentangan dengan status zonanya (KERING/NORMAL/BASAH).
    Hasil uji Gemma: '52.4% tergolong kering' padahal batas siram 35% (status NORMAL). Klaim relatif
    ('paling kering', 'terkering') tidak dihitung karena tetap benar pada tanaman berstatus NORMAL."""
    low = sentence.lower()
    for clause in _CLAUSE.split(low):
        zs = _zones_in(clause, f)
        if len(zs) != 1 or zs[0]["moist"] is None:
            continue
        label = zone_label(zs[0])
        if label != "KERING" and re.search(r"\b(?:kering|kekeringan)\b", _NEUTRAL_DRY.sub("", clause)):
            return True
        if label != "BASAH" and re.search(r"\bbasah\b", _NEUTRAL_WET.sub("", clause)):
            return True
        plain = _NEUTRAL_NORM.sub("", _NEUTRAL_WET.sub("", _NEUTRAL_DRY.sub("", clause)))
        if any(tok.upper() != label for tok in _STATUS_WORD.findall(plain)):
            return True                                        # mis. "terlalu basah dengan 98.1% NORMAL"
    return False


def contradicts_claim(sentence: str, f: dict) -> bool:
    """Klaim tentang batas siram / kebutuhan air yang bertentangan dengan data (hasil uji v4.3).
    Contoh: 'kelembapan 45.8% di bawah batas siram 35%', 'Ya, ada tanaman yang kekurangan air' saat tidak ada
    yang KERING, 'perlu perhatian karena melebihi batas siram', 'Tanaman 3 dalam mode mati'."""
    low = sentence.lower()
    neg = bool(_NEGATION.search(low))
    refs = _zones_in(low, f) or [z for z in f["zones"]]
    any_dry = any(_is_dry(z) for z in refs)
    if _MODE_ZONE.search(low) and _zones_in(low, f):
        return True                                            # mode otomatis berlaku untuk seluruh sistem
    if neg:
        return False
    if (_BELOW.search(low) or _NEED_CLAIM.search(low) or _BELOW_NORMAL.search(low)) and not any_dry:
        return True
    if _ABOVE.search(low) and _NEED_ATTN.search(low):
        return True                                            # logika terbalik: di atas batas siram = tidak perlu siram
    return False


def unavailable_allowed(f: dict, an: Analysis) -> bool:
    """Kapan kalimat 'data tidak tersedia' benar: sensor/tanaman memang tidak ada, atau data memang kosong."""
    if an.unsupported or an.out_of_range:
        return True
    if not f["online"] or any(z["moist"] is None for z in f["zones"]):
        return True
    h = f.get("hist")
    if an.want_hist and (h is None or not h["n"] or any(not h["zones"][z["i"]]["n"] for z in f["zones"])):
        return True
    return False


def refine_answer(answer: str, f: dict, an: Analysis) -> tuple[str, list[str]]:
    """Buang KALIMAT yang bertentangan dengan data (model kecil sering menambahkannya). Kalimat lain dibiarkan.
    Hasil: (jawaban bersih, daftar kalimat yang dibuang). Jawaban kosong berarti harus diganti ringkasan kode."""
    if not an.advice:                                          # label "Saran umum:" hanya untuk pertanyaan saran
        answer = re.sub(r"^\s*saran umum:\s*", "", answer, flags=re.I)
    allow = unavailable_allowed(f, an)
    focus = [z for z in f["zones"] if z["i"] in an.zones] if an.zones and not an.all_zones else f["zones"]
    kept: list[str] = []
    dropped: list[str] = []
    for sent in re.split(r"(?<=[.!?])\s+|\n+", answer.strip()):
        low = sent.lower()
        bad = False
        if not allow and (_UNAVAIL.search(low) or _SENSOR_HABIT.search(low)):
            bad = True                                         # "Data tidak tersedia" padahal datanya ada
        elif _QTY.search(low) and ((an.advice and (_RECOMMEND.search(low) or not _zones_in(low, f)))
                                   or (_IMPERATIVE.search(low) and not _zones_in(low, f))):
            bad = True                                         # angka saran (menit, jam, mL) tanpa dasar data
        elif an.generic_advice and (re.search(r"\d", low) or _zones_in(low, f)):
            bad = True                                         # saran umum tidak boleh memuat angka atau data tanaman
        elif not an.generic_advice and (contradicts_label(sent, f) or contradicts_claim(sent, f)):
            bad = True                                         # status/batas siram bertentangan dengan data zona
        elif _UNWATERED.search(low):
            named = [z for z in f["zones"] if z["name"].lower() in low or f"z{z['i']}" in re.findall(r"\bz\d\b", low)]
            if any(z.get("last_water") for z in (named or focus)):
                bad = True                                     # "belum disiram" padahal ada catatan siram
        (dropped if bad else kept).append(sent)
    return " ".join(kept).strip(), dropped


_REASONING = re.compile(r"\b(the user|okay,|let's|let me|i need to|i should|first, i|wait,|looking at the)\b", re.I)
_EN_WORDS = re.compile(r"\b(the|is|and|to|of|that|this|which|it|for|with|so|but|are)\b", re.I)


def looks_like_reasoning(s: str) -> bool:
    """Penalaran internal model (sering berbahasa Inggris) yang bocor ke jawaban. Hasil uji nyata: Qwen3 4B."""
    if "</think>" in s or "<think>" in s or _REASONING.search(s):
        return True
    words = re.findall(r"[A-Za-z']+", s)
    return len(words) >= 8 and len(_EN_WORDS.findall(s)) / len(words) > 0.25


def clean_answer(s: str) -> str:
    if "</think>" in s:                                      # penalaran tanpa tag pembuka, jawaban sesudah </think>
        s = s.rsplit("</think>", 1)[1]
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S).strip()
    s = s.replace("**", "").replace("`", "")
    if s.upper().startswith("JAWABAN:"):
        s = s[8:].strip()
    return s[:900] or "Tidak ada jawaban."
