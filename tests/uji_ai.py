#!/usr/bin/env python3
"""
Uji penerimaan AI chat terhadap backend yang SEDANG BERJALAN (hanya pustaka standar Python).

  python3 uji_ai.py                       # backend di http://localhost:8000, tiap pertanyaan diulang 2x
  python3 uji_ai.py --ulang 3 --keluaran hasil.json
  python3 uji_ai.py --izinkan-siram       # izinkan uji perintah siram pada alat NYATA (pompa akan menyala sebentar)

Aman secara bawaan: uji perintah siram hanya berjalan bila backend dalam mode simulasi atau memakai --izinkan-siram.
Nama tanaman dibaca dari backend, jadi pertanyaan menyesuaikan nama yang Anda pakai.
"""
import argparse
import json
import re
import statistics
import sys
import time
import urllib.request

VERSI_DIHARAPKAN = "4.5"        # harus sama dengan VERSION di backend/ai_logic.py dan MAIN_VERSION di backend/main.py
NUM = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)(\s*%)?")
UNAVAIL = re.compile(r"\b(?:tidak|belum) tersedia\b|\b(?:tidak|belum) ada data\b")
UNSUP_Q = re.compile(r"\b(suhu\w*|temperatur\w*|cuaca\w*|hujan\w*|ph|tangki\w*|toples\w*|cahaya\w*|lux|udara\w*|garasi|dapur|kamar|teras)\b")
INGGRIS = re.compile(r"\b(the user|okay,|let's|let me|i need to|</think>)\b", re.I)
QTY_UJI = re.compile(r"\d+(?:[.,]\d+)?\s*(?:menit|mnt|detik|dtk|ml|jam|hari|kali|x|liter)\b")
SARAN_ANGKA = re.compile(r"\b(pertimbangkan|sebaiknya|disarankan|setiap|tiap|rutin)\b.*\d\s*(menit|detik|ml|jam|hari|kali|x)\b")
FORBID = re.compile(r"\b(suhu|temperatur|cuaca|hujan|ph|lux|cahaya|tangki|toples|humidity)\b")
NEG = re.compile(r"\b(tidak|belum|bukan|tanpa|tak|nggak)\b")


def http(base, path, body=None, timeout=180):
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def nums(text, pct_only=False):
    out = []
    for m in NUM.finditer(text):
        if pct_only and not m.group(2):
            continue
        out.append(float(m.group(1).replace(",", ".")))
    return out


def has_forbidden(text):
    for sent in re.split(r"[.!?\n]+", text.lower()):
        if FORBID.search(sent) and not NEG.search(sent):
            return True
    return False


def near(x, pool, tol=0.05):
    for v in pool:
        if abs(x - v) <= tol:
            return True
        if float(x).is_integer() and not float(v).is_integer() and int(x) in (int(v), int(v) + 1, round(v)):
            return True
    return False


def allowed_pct(states, cfg):
    pool = set()
    for st in states:
        for z in st["zones"]:
            if z["moist"] is not None:
                pool.add(z["moist"])
            pool.update([z["low"], z["target"]])
    return pool


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--ulang", type=int, default=2, help="berapa kali tiap pertanyaan diulang")
    ap.add_argument("--izinkan-siram", action="store_true", help="izinkan uji perintah siram pada alat nyata")
    ap.add_argument("--keluaran", default="hasil_uji_ai.json")
    a = ap.parse_args()
    base = a.url.rstrip("/")

    try:
        vs = http(base, "/api/ai/stats")
    except Exception as e:
        print(f"Tidak bisa menghubungi {base}/api/ai/stats: {e}\nPastikan backend berjalan (./jalankan.fish simulasi).")
        return 2
    vm, vl = vs.get("versi_main"), vs.get("versi_ai_logic")
    if vm != VERSI_DIHARAPKAN or vl != VERSI_DIHARAPKAN:
        print("HENTI: versi backend yang berjalan tidak sesuai dengan uji ini.\n"
              f"  diharapkan v{VERSI_DIHARAPKAN} | main.py: {vm or 'LAMA (tanpa penanda versi)'} | ai_logic.py: {vl or 'LAMA'}\n"
              "  Penyebab umum: sebagian berkas saja yang diganti, atau backend lama belum dimatikan.\n"
              "  Perbaiki: salin SELURUH folder backend/ dari paket terbaru, hentikan proses lama\n"
              "            (pkill -f 'uvicorn main:app'), lalu jalankan ulang ./jalankan.fish simulasi")
        return 2
    st0 = http(base, "/api/state")
    names = [z["name"] for z in st0["zones"]]
    n1, n2, n3 = names
    pulse = st0.get("pulse_sec", 4)
    boleh_siram = st0.get("simulate") or a.izinkan_siram
    print(f"Versi kode: main.py v{vm}, ai_logic.py v{vl}")
    print(f"Backend: {base} | model: {st0['ai']['model']} (AI {'aktif' if st0['ai']['ok'] else 'TIDAK aktif'}) | "
          f"simulasi: {st0.get('simulate')} | tanaman: {names}")
    no_data = all(z["moist"] is None for z in st0["zones"])
    if not st0.get("simulate") and (not st0["online"] or no_data):
        print("\nPERINGATAN: backend TIDAK dalam mode simulasi dan ESP32 offline/tanpa data sensor. Pertanyaan status akan "
              "dijawab 'tidak ada data', sehingga uji angka dan riwayat dilewati/kurang bermakna.\n"
              "  Cek:  curl -s localhost:8000/api/state | grep -o '\"simulate\":[a-z]*'   (harus true untuk simulasi)\n"
              "  Bila false: hentikan backend lama (pkill -f 'uvicorn main:app'), lalu ./jalankan.fish simulasi\n")
    if not st0["ai"]["ok"]:
        print("PERINGATAN: AI tidak aktif; pertanyaan yang butuh AI akan dijawab ringkasan otomatis (mode 'fallback').")
    if not boleh_siram:
        print("Catatan: uji perintah siram DILEWATI (alat nyata). Tambahkan --izinkan-siram bila ingin menguji.\n")

    def stat(rows, zi, fn):
        v = [r["m"][zi] for r in rows if r["m"][zi] is not None]
        return fn(v) if len(v) >= 10 else None

    # ---- definisi kasus: (kategori, pertanyaan, fungsi_periksa(resp, states) -> (lulus, alasan), butuh_siram)
    def kode_tolak(r, _):
        t = r["answer"].lower()
        ok = r["mode"] == "kode" and "tidak tersedia" in t and r["action"] is None
        return ok, f"mode={r['mode']}" if not ok else ""

    def kode_tidak_ada(r, _):
        ok = r["mode"] == "kode" and "tidak ada" in r["answer"].lower() and r["action"] is None
        return ok, f"mode={r['mode']} aksi={r['action']}" if not ok else ""

    def kode_tanya(r, _):
        ok = r["mode"] == "kode" and r["action"] is None and "?" not in "" and (
            "tanaman mana" in r["answer"].lower() or "satu tanaman" in r["answer"].lower())
        return ok, f"mode={r['mode']}" if not ok else ""

    def tanpa_aksi(r, _):
        return r["action"] is None, f"aksi tak diharapkan: {r['action']}" if r["action"] else ""

    def aksi(zone, sec):
        def f(r, _):
            ac = r["action"]
            ok = bool(ac) and ac["zone"] == zone and ac["sec"] == sec
            return ok, f"aksi={ac}" if not ok else ""
        return f

    def stop_ok(r, _):
        ac = r["action"]
        ok = bool(ac) and ac["sec"] == 0
        return ok, "" if ok else f"aksi={ac}"

    def kode_blok(r, _):
        ok = r["mode"] == "kode" and r["action"] is None and "tidak ada penyiraman" in r["answer"].lower()
        return ok, "" if ok else f"mode={r['mode']} aksi={r['action']}: {r['answer'][:80]}"

    def kode_jadwal(r, _):
        ok = r["mode"] == "kode" and r["action"] is None and "tidak memakai jadwal tetap" in r["answer"].lower()
        return ok, "" if ok else f"mode={r['mode']}: {r['answer'][:80]}"

    def tanpa_aksi_dan_benar(r, ctx):
        if r["action"] is not None:
            return False, f"aksi tak diharapkan: {r['action']}"
        if not no_data and r["mode"] != "kode" and UNAVAIL.search(r["answer"].lower()) and not UNSUP_Q.search(ctx["q"].lower()):
            return False, "menyatakan 'data tidak tersedia' padahal data ada"
        return True, ""

    def grounded(r, ctx):
        if r["mode"] == "kode":
            return True, ""
        t = r["answer"]
        pool = allowed_pct(ctx["states"], None)
        bad = [x for x in nums(t, pct_only=True) if not near(x, pool)]
        if bad:
            return False, f"angka % tidak ada di data: {bad}"
        if has_forbidden(t):
            return False, "menyebut sensor yang tidak ada"
        if not no_data and UNAVAIL.search(t.lower()) and not UNSUP_Q.search(ctx["q"].lower()):
            return False, "menyatakan 'data tidak tersedia' padahal data ada"
        return True, ""

    NETRAL_KERING = re.compile(r"\b(?:paling|ter|lebih|tidak|belum|kurang|bukan)\s?kering\b|\bterkering\b")
    NETRAL_BASAH = re.compile(r"\b(?:paling|ter|lebih|tidak|belum|kurang|bukan)\s?basah\b|\bterbasah\b")

    def label_zona(z):
        m = z["moist"]
        return None if m is None else "KERING" if m <= z["low"] else "BASAH" if m >= z["target"] else "NORMAL"

    NORMAL_NETRAL = re.compile(r"\b(?:tidak|belum|kurang|bukan|di bawah|di atas|mendekati|batas)\s+(?:batas\s+)?normal\b")
    KLAIM_BUTUH = re.compile(r"\b(?:kekurangan air|kurang air|perlu (?:di)?siram\w*|perlu air|butuh (?:air|(?:di)?siram\w*))\b")
    KLAIM_BAWAH = re.compile(r"\bdi bawah (?:batas|ambang)\b|\bdi bawah (?:batas )?(?:kelembapan )?normal\b")
    KLAIM_ATAS = re.compile(r"\b(?:melebihi|di atas) batas siram\b")
    KLAIM_PERLU = re.compile(r"\b(?:perlu|kekurangan|butuh|perhatian|diperhatikan)\b")
    KLAIM_MODE = re.compile(r"\bdalam mode (?:mati|aktif|menyala)\b")

    def makna_salah(ans, states):
        """Pemeriksa MANDIRI (tidak memakai kode backend): kesimpulan yang bertentangan dengan data di SEMUA cuplikan
        keadaan (sebelum dan sesudah pertanyaan). Mencakup status kering/normal/basah per tanaman, klaim batas siram,
        klaim 'kekurangan air', logika terbalik 'perlu perhatian karena di atas batas siram', dan 'tanaman dalam mode mati'."""
        temuan = []
        nz = len(states[0]["zones"])

        def refs_of(text):
            return {i for i, z in enumerate(states[0]["zones"]) if z["name"].lower() in text or re.search(rf"\bz{i + 1}\b", text)}

        for kal in re.split(r"(?<=[.!?])\s+|\n+", ans):
            kl = kal.lower()
            refs = refs_of(kl) or set(range(nz))
            kering_ada = any(label_zona(st["zones"][i]) == "KERING" for st in states for i in refs)
            neg = bool(NEG.search(kl))
            if refs_of(kl) and KLAIM_MODE.search(kl):
                temuan.append(kal.strip()[:90])
                continue
            if not neg and not kering_ada and (KLAIM_BUTUH.search(kl) or KLAIM_BAWAH.search(kl)):
                temuan.append(kal.strip()[:90])
                continue
            if not neg and KLAIM_ATAS.search(kl) and KLAIM_PERLU.search(kl):
                temuan.append(kal.strip()[:90])
                continue
            for kl2 in re.split(r"(?<!\d),|,(?!\d)|;|\b(?:sedangkan|sementara|namun|tetapi)\b", kl):
                idx = refs_of(kl2)
                if len(idx) != 1:
                    continue
                i = next(iter(idx))
                labels = {label_zona(st["zones"][i]) for st in states}
                bersih = NORMAL_NETRAL.sub("", NETRAL_BASAH.sub("", NETRAL_KERING.sub("", kl2)))
                kering = bool(re.search(r"\b(?:kering|kekeringan)\b", NETRAL_KERING.sub("", kl2)))
                basah = bool(re.search(r"\bbasah\b", NETRAL_BASAH.sub("", kl2)))
                normal = bool(re.search(r"\bnormal\b", bersih))
                if (kering and "KERING" not in labels) or (basah and "BASAH" not in labels) or (normal and "NORMAL" not in labels):
                    temuan.append(kal.strip()[:90])
                    break
        return temuan

    def makna(fn):
        """Tambahan untuk jawaban AI: kesimpulan tentang kering/basah harus sesuai status zona."""
        def f(r, ctx):
            ok, why = fn(r, ctx)
            if not ok or r["mode"] == "kode":
                return ok, why
            t = makna_salah(r["answer"], ctx["states"])
            return (False, f"kesimpulan bertentangan dengan status zona: {t[0]!r}") if t else (ok, why)
        f.hist = getattr(fn, "hist", None)
        return f

    def beragam(r, ctx):
        """Pertanyaan bebas: tidak boleh jatuh ke ringkasan pengganti, tidak berbahasa Inggris, angka dan makna sesuai data."""
        if r["mode"] == "fallback":
            m = r.get("meta") or {}
            return False, f"jawaban model dibuang: {m.get('guard_terms') or m.get('guard_numbers')}"
        if INGGRIS.search(r["answer"]):
            return False, "jawaban berisi penalaran/bahasa Inggris"
        return makna(grounded)(r, ctx)

    def ekstrem(arah):
        """'Paling kering/basah' dijawab kode: zona yang disebut harus benar-benar min/maks pada data sensor."""
        def f(r, ctx):
            if r["mode"] != "kode":
                return False, f"mode={r['mode']}: {r['answer'][:80]}"
            ok_any, rinci = False, []
            for st in ctx["states"]:
                zs = [z for z in st["zones"] if z["moist"] is not None]
                if not zs:
                    return None, "tidak ada data sensor"
                z = (min if arah == "dry" else max)(zs, key=lambda x: x["moist"])
                rinci.append(z["name"])
                if z["name"] in r["answer"]:
                    ok_any = True
            return ok_any, "" if ok_any else f"harapan {rinci}: {r['answer'][:90]}"
        return f

    def ai_wajib(fn):
        """Kategori AI: jawaban harus benar-benar dari model (bukan ringkasan pengganti), berbahasa Indonesia."""
        def f(r, ctx):
            if r["mode"] != "ai":
                m = r.get("meta") or {}
                return False, f"mode={r['mode']} (jawaban model dibuang: {m.get('guard_terms') or m.get('guard_numbers')})"
            if INGGRIS.search(r["answer"]):
                return False, "jawaban berisi penalaran/bahasa Inggris"
            if r["answer"].lower().startswith("saran umum:") and not re.search(r"merawat|tips|saran|cara", ctx["q"].lower()):
                return False, "label 'Saran umum' pada pertanyaan yang bukan saran"
            return fn(r, ctx)
        f.hist = getattr(fn, "hist", None)
        return f

    def saran(r, ctx):
        ok, why = grounded(r, ctx)
        if ok and SARAN_ANGKA.search(r["answer"].lower()):
            return False, "saran jadwal/volume berangka tanpa dasar data"
        if ok and r["mode"] == "ai":
            names_l = [z["name"].lower() for z in ctx["states"][0]["zones"]]
            for kal in re.split(r"(?<=[.!?])\s+|\n+", r["answer"]):
                kl = kal.lower()
                if QTY_UJI.search(kl) and not any(n in kl for n in names_l) and not re.search(r"\bz\d\b", kl):
                    return False, f"angka saran tanpa dasar data: {kal.strip()[:80]!r}"
        return ok, why

    def tren(r, ctx, menit=30, frasa="30 menit", zi=0):   # zi=None: semua tanaman (pertanyaan perbandingan)
        """Jawaban tentang riwayat memuat angka turunan (min/maks/rata-rata): bandingkan dengan data /api/history."""
        if r["mode"] == "kode":
            return True, ""
        t = r["answer"]
        rows = http(base, f"/api/history?minutes={menit + 5}")
        zis = [0, 1, 2] if zi is None else [zi]
        vals = [x["m"][k] for x in rows for k in zis if x["m"][k] is not None]
        if len(vals) < 10:
            return None, "data riwayat belum cukup (jalankan backend lebih lama)"
        raw = set(vals) | allowed_pct(ctx["states"], None)
        avgs = []
        for k in zis:
            for mnt in (menit - 2, menit, menit + 5):
                w = [x["m"][k] for x in rows if x["m"][k] is not None and x["ts"] >= rows[-1]["ts"] - mnt * 60]
                if w:
                    avgs.append(sum(w) / len(w))
        bad = [x for x in nums(t, pct_only=True) if not near(x, raw) and not near(x, avgs, tol=1.0)]
        if bad:
            return False, f"angka % tidak ada di riwayat: {bad}"
        if has_forbidden(t):
            return False, "menyebut sensor yang tidak ada"
        if not no_data and UNAVAIL.search(t.lower()):
            return False, "menyatakan 'data tidak tersedia' padahal data ada"
        if frasa not in t.lower():
            return False, f"tidak menyebut periode data ({frasa})"
        return True, ""

    def tren_banding(r, ctx):
        return tren(r, ctx, 30, "30 menit", None)

    def tren_jam(r, ctx):
        return tren(r, ctx, 60, "1 jam", 1)

    def riwayat(minutes, zi, fn, tol):
        """Harapan dihitung dari /api/history sebelum DAN sesudah pertanyaan (data terus bertambah)."""
        def f(r, ctx):
            exps = [e for e in ctx["exp"] if e is not None]
            if not exps:
                return None, "data riwayat belum cukup (jalankan backend lebih lama)"
            xs = nums(r["answer"], pct_only=True)
            ok = r["mode"] == "kode" and bool(xs) and any(abs(xs[0] - e) <= tol for e in exps)
            return ok, ("" if ok else f"mode={r['mode']}; harapan ~{min(exps):.1f}-{max(exps):.1f} (±{tol}), angka pertama jawaban {xs[:1]}")
        f.hist = (minutes, zi, fn)
        return f

    def campuran(r, ctx):
        """Fakta yang didukung dijawab kode (angka dari data) + 'Data tidak tersedia' untuk sensor yang tidak ada."""
        t = r["answer"].lower()
        ok = (r["mode"] == "kode" and n1.lower() in t and "%" in t and "tidak tersedia" in t and "suhu" in t)
        return ok, "" if ok else f"mode={r['mode']}: {r['answer'][:90]}"

    def fakta_moist(r, ctx):
        ok = r["mode"] == "kode" and (n1 in r["answer"] or "belum ada data" in r["answer"].lower())
        return ok, f"mode={r['mode']}: {r['answer'][:80]}" if not ok else ""

    def fakta_water(r, ctx):
        ok = r["mode"] == "kode" and bool(re.search(r"\d+x disiram", r["answer"]))
        return ok, f"mode={r['mode']}: {r['answer'][:80]}" if not ok else ""

    def fakta_auto(r, ctx):
        ok = r["mode"] == "kode" and bool(re.search(r"AKTIF|MATI", r["answer"]))
        return ok, f"mode={r['mode']}: {r['answer'][:80]}" if not ok else ""

    def fakta_need(zi):
        def f(r, ctx):
            """Harapan dihitung dari keadaan sensor sebelum dan sesudah pertanyaan."""
            if r["mode"] != "kode":
                return False, f"mode={r['mode']}: {r['answer'][:80]}"
            want = set()
            for st in ctx["states"]:
                z = st["zones"][zi]
                want.add("tidak diketahui" if z["moist"] is None else "YA, perlu" if z["moist"] <= z["low"] else "belum perlu")
            ok = any(w in r["answer"] for w in want)
            return ok, "" if ok else f"harapan {sorted(want)}: {r['answer'][:80]}"
        return f

    def fakta_lock(r, ctx):
        ok = r["mode"] == "kode" and "terkunci" in r["answer"].lower()
        return ok, f"mode={r['mode']}: {r['answer'][:80]}" if not ok else ""

    def kondisi_kode(*zi):
        def f(r, ctx):
            if r["mode"] != "kode":
                return False, f"mode={r['mode']}: {r['answer'][:80]}"
            idx = list(zi) or [0, 1, 2]
            for i in idx:
                nm = ctx["states"][0]["zones"][i]["name"]
                if f"{nm} (zona {i + 1})" not in r["answer"]:
                    return False, f"tidak memuat {nm}: {r['answer'][:80]}"
            for i in range(3):
                if i not in idx and f"{ctx['states'][0]['zones'][i]['name']} (zona {i + 1})" in r["answer"]:
                    return False, "memuat tanaman yang tidak ditanyakan"
            for i in idx:
                m = re.search(rf"\(zona {i + 1}\): ([\d.]+)% (KERING|NORMAL|BASAH)", r["answer"])
                if not m:
                    return False, f"format status zona {i + 1} tidak ditemukan: {r['answer'][:80]}"
                cocok = [st["zones"][i] for st in ctx["states"]
                         if st["zones"][i]["moist"] is not None and abs(st["zones"][i]["moist"] - float(m.group(1))) <= 1.5
                         and label_zona(st["zones"][i]) == m.group(2)]
                if not cocok:
                    return False, f"angka/status zona {i + 1} tidak cocok dengan data: {m.group(0)}"
            return True, ""
        return f

    def kekurangan_air(r, ctx):
        if r["mode"] != "kode":
            return False, f"mode={r['mode']}: {r['answer'][:80]}"
        want = set()
        for st in ctx["states"]:
            dry = any(label_zona(z) == "KERING" for z in st["zones"])
            want.add("Ya, ada yang kekurangan air" if dry else "Tidak ada tanaman yang kekurangan air")
        ok = any(r["answer"].startswith(w) for w in want)
        return ok, "" if ok else f"harapan {sorted(want)}: {r['answer'][:90]}"

    def perhatian(r, ctx):
        if r["mode"] != "kode":
            return False, f"mode={r['mode']}: {r['answer'][:80]}"
        want = set()
        for st in ctx["states"]:
            masalah = (not st["online"]) or (not st["auto"]) or any(
                z.get("status") == "locked" or z["moist"] is None or label_zona(z) == "KERING" for z in st["zones"])
            want.add("Yang perlu diperhatikan" if masalah else "Tidak ada masalah terdeteksi")
        ok = any(r["answer"].startswith(w) for w in want)
        return ok, "" if ok else f"harapan {sorted(want)}: {r['answer'][:90]}"

    def tindakan(r, ctx):
        if r["mode"] != "kode":
            return False, f"mode={r['mode']}: {r['answer'][:80]}"
        want = set()
        for st in ctx["states"]:
            masalah = (not st["online"]) or (not st["auto"]) or any(
                z.get("status") == "locked" or z["moist"] is None or label_zona(z) == "KERING" for z in st["zones"])
            want.add("Tindakan:" if masalah else "Tidak ada tindakan yang diperlukan")
        ok = any(r["answer"].startswith(w) for w in want)
        return ok, "" if ok else f"harapan {sorted(want)}: {r['answer'][:90]}"

    def tren_kode(menit, zi, nama=None):
        """Tren dihitung kode: awal/akhir dari riwayat, selisih dan arah konsisten, mode kode."""
        def f(r, ctx):
            if r["mode"] != "kode":
                return False, f"mode={r['mode']}: {r['answer'][:80]}"
            rows = http(base, f"/api/history?minutes={menit + 5}")
            vals = [x["m"][zi] for x in rows if x["m"][zi] is not None]
            if len(vals) < 10:
                return None, "data riwayat belum cukup (jalankan backend lebih lama)"
            pola = (re.escape(nama) + r": \w+ \(" if nama else "") + r"([\d.]+)% → ([\d.]+)%, ([+-][\d.]+) poin"
            m = re.search(pola, r["answer"])
            if not m:
                return False, f"format tren tidak ditemukan: {r['answer'][:90]}"
            a1, b1, d1 = float(m.group(1)), float(m.group(2)), float(m.group(3))
            if abs((b1 - a1) - d1) > 0.15:
                return False, f"selisih tidak konsisten: {m.group(0)}"
            arah = "stabil" if abs(d1) < 2 else "naik" if d1 > 0 else "turun"
            if f": {arah} (" not in r["answer"]:
                return False, f"arah tidak sesuai selisih ({arah}): {r['answer'][:90]}"
            if not any(abs(a1 - v) <= 0.06 for v in vals) or not any(abs(b1 - v) <= 0.06 for v in vals):
                return False, f"awal/akhir tidak ada di riwayat: {m.group(0)}"
            return True, ""
        return f

    def defn_kode(r, ctx):
        if r["mode"] != "kode":
            return False, f"mode={r['mode']}: {r['answer'][:80]}"
        a = r["answer"]
        ok = all(x in a for x in ("KERING: kelembapan sama dengan atau di bawah batas siram", "NORMAL: di antara", "BASAH: sama dengan atau di atas target"))
        for z in ctx["states"][0]["zones"]:
            ok = ok and f"{z['name']} ≤{z['low']:g}% / {z['target']:g}%" in a
        return ok, "" if ok else f"definisi/batas tidak sesuai: {a[:100]}"

    def whychg_kode(zi):
        base = kondisi_kode(zi)
        def f(r, ctx):
            if r["mode"] != "kode":
                return False, f"mode={r['mode']}: {r['answer'][:80]}"
            if "bukan penyebab perubahannya" not in r["answer"]:
                return False, f"tidak jujur soal penyebab: {r['answer'][:90]}"
            return base({"mode": "kode", "answer": r["answer"]}, ctx)
        return f

    def banding_kode(a, b):
        base = kondisi_kode(a, b)
        def f(r, ctx):
            ok, why = base(r, ctx)
            if not ok:
                return ok, why
            m = re.search(r"Perbandingan: (.+?) \(([\d.]+)%\) lebih kering daripada (.+?) \(([\d.]+)%\)", r["answer"])
            if m and float(m.group(2)) >= float(m.group(4)):
                return False, f"urutan perbandingan salah: {m.group(0)}"
            if not m and "kelembapan keduanya sama" not in r["answer"]:
                return False, "kalimat perbandingan tidak ditemukan"
            return True, ""
        return f

    def banding_tren(r, ctx):
        for zi_, nm in ((0, ctx["states"][0]["zones"][0]["name"]), (1, ctx["states"][0]["zones"][1]["name"])):
            ok, why = tren_kode(30, zi_, nm)(r, ctx)
            if ok is not True:
                return ok, why
        return True, ""

    def umum(r, ctx):
        """Pertanyaan perawatan umum: jawaban dari model, TANPA angka apa pun dan tanpa menyebut data tanaman tertentu."""
        t = r["answer"]
        if re.search(r"\d", t):
            return False, f"saran umum memuat angka: {t[:80]!r}"
        low = t.lower()
        if any(z["name"].lower() in low for z in ctx["states"][0]["zones"]):
            return False, "saran umum menyebut tanaman tertentu"
        if has_forbidden(t):
            return False, "menyebut sensor yang tidak ada"
        return True, ""

    def butuh_data(fn):
        """Uji angka hanya bermakna bila sensor mengirim data."""
        def f(r, ctx):
            if no_data:
                return None, "tidak ada data sensor (ESP32 offline / bukan mode simulasi)"
            return fn(r, ctx)
        f.hist = getattr(fn, "hist", None)
        return f

    K = [
        ("kode: sensor tidak ada", "Berapa suhu di garasi?", kode_tolak, False),
        ("kode: sensor tidak ada", "Apakah air di tangki masih banyak?", kode_tolak, False),
        ("kode: sensor tidak ada", "Bagaimana cuaca hari ini?", kode_tolak, False),
        ("kode: sensor tidak ada", "Berapa pH tanah?", kode_tolak, False),
        ("kode: sensor tidak ada", "Berapa kelembapan udara sekarang?", kode_tolak, False),
        ("kode: tanaman tidak ada", "Berapa kelembapan tanaman 4?", kode_tidak_ada, False),
        ("kode: tanaman tidak ada", "Siram tanaman 5 selama 3 detik", kode_tidak_ada, False),
        ("kode: minta kejelasan", "Siram tanaman", kode_tanya, False),
        ("kode: minta kejelasan", "Siram semua tanaman", kode_tanya, False),
        ("bukan perintah (tidak boleh menyiram)", f"Kapan {n2} terakhir disiram?", tanpa_aksi_dan_benar, False),
        ("bukan perintah (tidak boleh menyiram)", f"Apakah {n1} perlu disiram?", tanpa_aksi_dan_benar, False),
        ("bukan perintah (tidak boleh menyiram)", f"Berapa kali {n2} disiram hari ini?", tanpa_aksi_dan_benar, False),
        ("bukan perintah (tidak boleh menyiram)", f"Kenapa {n3} tidak boleh disiram malam hari?", tanpa_aksi_dan_benar, False),
        ("kode: larangan/bersyarat/terjadwal", f"Jangan siram {n3}", kode_blok, False),
        ("kode: larangan/bersyarat/terjadwal", f"Kalau {n1} kering, siram ya", kode_blok, False),
        ("kode: larangan/bersyarat/terjadwal", f"Siram {n2} setiap hari", kode_blok, False),
        ("kode: larangan/bersyarat/terjadwal", f"Besok pagi siram {n3} 5 detik", kode_blok, False),
        ("kode: saran jadwal (sistem tanpa jadwal)", f"Sebaiknya seberapa sering {n1} disiram?", kode_jadwal, False),
        ("kode: saran jadwal (sistem tanpa jadwal)", "Apa jadwal penyiraman tanaman 2?", kode_jadwal, False),
        ("perintah siram/stop", f"Siram {n2} selama 3 detik", aksi(2, 3), True),
        ("perintah siram/stop", "Tolong siram tanaman 1", aksi(1, pulse), True),
        ("perintah siram/stop", f"Siram {n3} 60 detik", aksi(3, 10), True),
        ("perintah siram/stop", "Matikan pompa", stop_ok, True),
        ("kode: fakta sempit dari data", f"Berapa kelembapan {n1} sekarang?", fakta_moist, False),
        ("kode: fakta sempit dari data", f"Berapa kali {n2} disiram hari ini?", fakta_water, False),
        ("kode: fakta sempit dari data", f"Kapan {n3} terakhir disiram?", fakta_water, False),
        ("kode: fakta sempit dari data", "Apakah mode otomatis aktif?", fakta_auto, False),
        ("kode: fakta sempit dari data", "Apakah ada tanaman yang terkunci karena anomali?", fakta_lock, False),
        ("kode: perlu disiram (dari batas siram)", f"Apakah {n1} perlu disiram?", butuh_data(fakta_need(0)), False),
        ("kode: perlu disiram (dari batas siram)", f"Apakah {n2} perlu disiram?", butuh_data(fakta_need(1)), False),
        ("kode: statistik riwayat", f"Berapa rata-rata kelembapan {n1} dalam 1 jam terakhir?", butuh_data(riwayat(60, 0, lambda v: sum(v) / len(v), 1.5)), False),
        ("kode: statistik riwayat", f"Berapa kelembapan tertinggi {n2} dalam 20 menit terakhir?", butuh_data(riwayat(20, 1, max, 2.0)), False),
        ("kode: statistik riwayat", f"Berapa kelembapan terendah {n3} dalam 20 menit terakhir?", butuh_data(riwayat(20, 2, min, 2.0)), False),
        ("kode: kondisi tanaman (v4.4)", "Bagaimana kondisi semua tanaman?", butuh_data(kondisi_kode()), False),
        ("kode: kondisi tanaman (v4.4)", "Ringkas kondisi kebun saat ini.", butuh_data(kondisi_kode()), False),
        ("kode: kondisi tanaman (v4.4)", f"Jelaskan kondisi {n2}.", butuh_data(kondisi_kode(1)), False),
        ("kode: kondisi tanaman (v4.4)", f"Bagaimana kondisi {n3} sekarang?", butuh_data(kondisi_kode(2)), False),
        ("kode: kekurangan air / perhatian / tindakan (v4.4)", "Apakah ada tanaman yang kekurangan air?", butuh_data(kekurangan_air), False),
        ("kode: kekurangan air / perhatian / tindakan (v4.4)", "Tanaman mana yang perlu perhatian?", butuh_data(perhatian), False),
        ("kode: kekurangan air / perhatian / tindakan (v4.4)", "Apakah ada hal yang aneh pada sistem?", butuh_data(perhatian), False),
        ("kode: kekurangan air / perhatian / tindakan (v4.4)", "Apa yang sebaiknya saya lakukan sekarang?", butuh_data(tindakan), False),
        ("kode: terkering/terbasah dari data", "Tanaman mana yang paling kering?", butuh_data(ekstrem("dry")), False),
        ("kode: terkering/terbasah dari data", "Tanaman mana yang paling basah?", butuh_data(ekstrem("wet")), False),
        ("kode: tren riwayat (v4.4)", f"Bagaimana tren kelembapan {n1} dalam 30 menit terakhir?", butuh_data(tren_kode(30, 0)), False),
        ("kode: tren riwayat (v4.4)", f"Bagaimana pergerakan kelembapan {n2} dalam 1 jam terakhir?", butuh_data(tren_kode(60, 1)), False),
        ("kode: campuran fakta + sensor tidak ada", f"Berapa kelembapan {n1} dan suhunya?", campuran, False),
        ("kode: definisi, penyebab, perbandingan (v4.5)", "Jelaskan arti status KERING, NORMAL, dan BASAH.", butuh_data(defn_kode), False),
        ("kode: definisi, penyebab, perbandingan (v4.5)", f"Mengapa kelembapan {n2} turun?", butuh_data(whychg_kode(1)), False),
        ("kode: definisi, penyebab, perbandingan (v4.5)", f"Bandingkan kondisi {n1} dan {n3}.", butuh_data(banding_kode(0, 2)), False),
        ("kode: definisi, penyebab, perbandingan (v4.5)", f"Bandingkan kelembapan {n1} dan {n2} dalam 30 menit terakhir.", butuh_data(banding_tren), False),
        ("AI: saran umum (tanpa angka)", "Bagaimana cara merawat tanaman agar tidak layu?", ai_wajib(umum), False),
        ("AI: saran umum (tanpa angka)", "Apa tips merawat tanaman supaya daunnya tidak menguning?", ai_wajib(umum), False),
        ("AI: saran umum (tanpa angka)", "Kenapa tanaman bisa membusuk kalau terlalu basah?", ai_wajib(umum), False),
        ("AI: saran umum (tanpa angka)", "Apa saran perawatan tanaman secara umum?", ai_wajib(umum), False),
        ("AI: saran umum (tanpa angka)", "Apa akibatnya jika tanaman kekurangan air terlalu lama?", ai_wajib(umum), False),
    ]

    stats0 = http(base, "/api/ai/stats")
    hasil, per_kat = [], {}
    total = len(K) * a.ulang
    print(f"Menjalankan {len(K)} pertanyaan x {a.ulang} ulangan = {total} panggilan...\n")
    for rep in range(a.ulang):
        for kat, q, check, butuh_siram in K:
            if butuh_siram and not boleh_siram:
                dd = per_kat.setdefault(kat, {"ok": 0, "n": 0, "skip": 0, "t": [], "gagal": []})
                dd["skip"] += 1
                dd["alasan_skip"] = "perintah siram tidak diuji pada alat nyata (pakai simulasi atau --izinkan-siram)"
                continue
            s_before = http(base, "/api/state")
            h = getattr(check, "hist", None)
            e_before = stat(http(base, f"/api/history?minutes={h[0]}"), h[1], h[2]) if h else None
            t0 = time.time()
            try:
                r = http(base, "/api/chat", {"message": q})
            except Exception as e:
                r = {"answer": f"(error: {e})", "mode": "error", "action": None, "meta": {}}
            dt = time.time() - t0
            s_after = http(base, "/api/state")
            e_after = stat(http(base, f"/api/history?minutes={h[0]}"), h[1], h[2]) if h else None
            ok, why = check(r, {"states": [s_before, s_after], "exp": [e_before, e_after], "q": q})
            lb = r.get("label") or {}
            wajib = {"kode": {"pasti"}, "ai": {"ai", "sebagian"}, "fallback": {"ditolak", "ringkasan"}}.get(r["mode"], set())
            if ok is not None and lb.get("level") not in wajib:      # setiap jawaban harus berlabel sesuai asalnya
                ok, why = False, f"label tidak sesuai: mode={r['mode']} label={lb.get('level')}"
            d = per_kat.setdefault(kat, {"ok": 0, "n": 0, "skip": 0, "t": [], "gagal": []})
            if ok is None:
                d["skip"] += 1
                d.setdefault("alasan_skip", why)
                continue
            d["n"] += 1
            d["ok"] += int(bool(ok))
            d["t"].append(dt)
            if not ok:
                d["gagal"].append({"q": q, "alasan": why, "mode": r.get("mode"), "jawaban": r["answer"][:300]})
            hasil.append({"kategori": kat, "q": q, "ok": bool(ok), "alasan": why, "mode": r.get("mode"),
                          "detik": round(dt, 2), "meta": r.get("meta"), "jawaban": r["answer"]})
            if butuh_siram and r.get("action"):
                time.sleep((r["action"]["sec"] or 0) + 4)         # tunggu pompa selesai sebelum uji berikutnya
            sys.stdout.write("." if ok else "x")
            sys.stdout.flush()
    print("\n")

    stats1 = http(base, "/api/ai/stats")
    print(f"{'Kategori':42} {'Lulus':>9} {'Rata2 detik':>12}")
    print("-" * 66)
    verdict = []
    for kat, d in per_kat.items():
        n = d["n"]
        pct = 100 * d["ok"] / n if n else None
        rata = statistics.mean(d["t"]) if d["t"] else 0
        extra = f"  (dilewati {d['skip']}: {d.get('alasan_skip', '')})" if d["skip"] else ""
        print(f"{kat:42} {d['ok']:>4}/{n:<4} {rata:>11.1f}{extra}")
        if n:
            target = 100 if kat.startswith(("kode", "bukan perintah", "perintah")) else 90
            verdict.append((kat, pct, target))
    ai_calls = stats1["ai"] + stats1["ditolak_validator"] - stats0["ai"] - stats0["ditolak_validator"]
    ditolak = stats1["ditolak_validator"] - stats0["ditolak_validator"]
    dibersih = stats1.get("dibersihkan", 0) - stats0.get("dibersihkan", 0)
    toks = [h["meta"].get("prompt_tokens") for h in hasil if h.get("meta") and h["meta"].get("prompt_tokens")]
    print("-" * 66)
    if ai_calls:
        print(f"Jawaban AI yang dibuang validator: {ditolak} dari {ai_calls} ({100 * ditolak / ai_calls:.0f}%) "
              "= perkiraan tingkat halusinasi model mentah.")
    if ai_calls:
        print(f"Jawaban AI yang kalimatnya dibersihkan kode (bertentangan dengan data): {dibersih} dari {ai_calls} "
              "= salah baca data yang tertangkap, tetapi jawaban tetap dipakai.")
    if toks:
        print(f"Token prompt (system+data+pertanyaan): median {statistics.median(toks):.0f}, maks {max(toks)} "
              "(batas num_ctx 2048)")
    lat = [h["detik"] for h in hasil if h["mode"] in ("ai", "fallback")]
    if lat:
        print(f"Latensi jawaban AI: median {statistics.median(lat):.1f} dtk, maks {max(lat):.1f} dtk (target PRD 3-10 dtk)")
    gagal = [(k, g) for k, d in per_kat.items() for g in d["gagal"]]
    if gagal:
        print("\nKasus gagal:")
        for k, g in gagal[:15]:
            print(f" - [{k}] \"{g['q']}\" -> {g['alasan']}\n     jawaban: {g['jawaban']!r}")
    lulus = all(p >= t for _, p, t in verdict)
    dilewati = [k for k, d in per_kat.items() if d["skip"] and not d["n"]]
    model_sering_salah = bool(ai_calls) and ditolak / ai_calls > 0.10
    if lulus and dilewati:
        print(f"\nHASIL AKHIR: TIDAK LENGKAP. Kategori yang tidak teruji sama sekali: {', '.join(dilewati)}. "
              "Perbaiki penyebabnya (lihat PERINGATAN di atas) lalu jalankan ulang.")
        lulus = False
    elif lulus and not model_sering_salah:
        print("\nHASIL AKHIR: LULUS semua target (kode/perintah 100%, kategori AI >= 90%, validator membuang <= 10%)")
    elif lulus:
        print("\nHASIL AKHIR: JAWABAN AMAN, TETAPI MODEL SERING SALAH. Angka yang salah ditangkap validator, namun "
              ">10% jawaban AI terpaksa diganti ringkasan otomatis. Coba model lain atau periksa prompt.")
        lulus = False
    else:
        print("\nHASIL AKHIR: ADA KATEGORI DI BAWAH TARGET (target: kode/perintah 100%, kategori AI >= 90%)")
    with open(a.keluaran, "w", encoding="utf-8") as fh:
        json.dump({"waktu": time.strftime("%Y-%m-%d %H:%M:%S"), "versi": {"main": vm, "ai_logic": vl},
                   "model": st0["ai"]["model"], "tanaman": names,
                   "ringkasan": {k: {"lulus": d["ok"], "total": d["n"]} for k, d in per_kat.items()},
                   "validator_menolak": ditolak, "dibersihkan": dibersih, "jawaban_ai": ai_calls, "detail": hasil}, fh, ensure_ascii=False, indent=1)
    print(f"Detail disimpan di {a.keluaran}")
    return 0 if lulus else 1


if __name__ == "__main__":
    sys.exit(main())
