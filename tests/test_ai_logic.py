"""Uji logika AI (tanpa Ollama, tanpa ESP32).  Jalankan:  python tests/test_ai_logic.py"""
import re
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from ai_logic import (CONTEXT_TOKEN_BUDGET, off_topic, SYSTEM_PROMPT, VERSION, analyze, check_answer, decide, est_tokens,  # noqa: E402
                      clean_answer, fast_answer, hist_stats, looks_like_reasoning, refine_answer, render_context, render_summary, trend_of, water_reply, make_label, reason_text, contradicts_label)

NAMES = ["Kaktus", "Mawar", "Padi"]
DEFAULT_NAMES = ["Tanaman 1", "Tanaman 2", "Tanaman 3"]


def plan(msg, names=NAMES):
    return decide(analyze(msg, names), names, 4, 10)


def facts(names=NAMES, moist=(22.5, 48.0, 61.2), **kw):
    now = time.time()
    zones = [{"i": i + 1, "name": n, "moist": moist[i], "low": 35.0, "target": 60.0, "pump": False,
              "locked": False, "cycle": "", "last_water": now - 3600 if i == 0 else None, "trend": "stabil"}
             for i, n in enumerate(names)]
    f = {"now": now, "age": 2.0, "online": True, "auto": True, "zones": zones,
         "events": [{"ts": now - 60, "kind": "water", "zone": 1, "text": "siram 4 dtk (otomatis) ~60 mL"}],
         "hist": None, "hist_hours": 6.0, "wlog": {"zones": {1: {"n": 3, "ml": 180.0}}, "anomalies": 0},
         "wlog_hours": 24.0}
    f.update(kw)
    return f


class Zona(unittest.TestCase):
    def test_nama_dan_nomor(self):
        self.assertEqual(analyze("siram kaktus", NAMES).zones, [1])
        self.assertEqual(analyze("siram kaktusnya 5 detik", NAMES).zones, [1])
        self.assertEqual(analyze("siram tanaman 2", NAMES).zones, [2])
        self.assertEqual(analyze("siram zona ketiga", NAMES).zones, [3])
        self.assertEqual(analyze("siram tanaman dua", NAMES).zones, [2])

    def test_nama_bawaan(self):
        self.assertEqual(analyze("siram tanaman 2", DEFAULT_NAMES).zones, [2])
        self.assertEqual(analyze("kondisi tanaman 3?", DEFAULT_NAMES).zones, [3])

    def test_di_luar_rentang(self):
        an = analyze("siram tanaman 4 selama 3 detik", NAMES)
        self.assertEqual(an.out_of_range, [4])
        self.assertEqual(an.zones, [])
        self.assertIn("tidak ada", plan("siram tanaman 4").text)

    def test_angka_waktu_bukan_zona(self):
        an = analyze("rata-rata tanaman 1 jam terakhir", NAMES)
        self.assertEqual(an.out_of_range, [])

    def test_nama_ganda_ambigu(self):
        names = ["Mawar Merah", "Mawar Putih", "Padi"]
        an = analyze("siram mawar", names)
        self.assertEqual(an.zones, [])
        self.assertTrue(an.ambiguous)
        self.assertIn("beberapa tanaman", plan("siram mawar", names).text)
        self.assertEqual(analyze("siram mawar putih", names).zones, [2])


class Perintah(unittest.TestCase):
    def test_perintah_langsung(self):
        p = plan("Siram Mawar selama 3 detik")
        self.assertEqual((p.kind, p.zone, p.sec), ("water", 2, 3))
        p = plan("tolong siram tanaman 1")
        self.assertEqual((p.kind, p.zone, p.sec), ("water", 1, 4))        # bawaan = pulse_sec

    def test_batas_durasi(self):
        p = plan("siram padi 60 detik")
        self.assertEqual((p.sec, p.clamped), (10, True))
        p = plan("siram padi 1 menit")
        self.assertEqual((p.sec, p.clamped), (10, True))

    def test_bukan_perintah(self):
        for q in ["Kapan tanaman 2 terakhir disiram?", "Apakah kaktus perlu disiram?",
                  "Jangan siram tanaman 3", "Kalau tanaman 1 kering, siram ya",
                  "siram tanaman 2 besok", "Berapa kali kaktus disiram?", "siram tanaman 2?"]:
            self.assertEqual(plan(q).kind in ("water", "stop"), False, q)

    def test_sopan_dengan_tanda_tanya(self):
        self.assertEqual(plan("Bisa tolong siram tanaman 2?").kind, "water")

    def test_klarifikasi(self):
        self.assertEqual(plan("siram tanaman").kind, "reply")
        self.assertIn("Tanaman mana", plan("siram tanaman").text)
        self.assertIn("satu tanaman", plan("siram semua tanaman").text)
        self.assertIn("satu tanaman", plan("siram kaktus dan mawar").text)

    def test_stop(self):
        p = plan("matikan pompa")
        self.assertEqual((p.kind, p.zones), ("stop", [1, 2, 3]))
        p = plan("stop pompa 2")
        self.assertEqual((p.kind, p.zones), ("stop", [2]))
        self.assertNotEqual(plan("matikan mode otomatis").kind, "stop")
        self.assertNotEqual(plan("kenapa pompa 2 berhenti?").kind, "stop")

    def test_balasan_siram(self):
        self.assertIn("Menyiram Mawar (zona 2) selama 3 detik", water_reply("Mawar", 2, 3, False, True, "ok"))
        self.assertIn("ditolak: pompa lain sedang aktif", water_reply("Mawar", 2, 3, False, False, "pompa lain sedang aktif"))


class SensorTidakAda(unittest.TestCase):
    def test_hanya_tidak_didukung(self):
        for q in ["Berapa suhu di garasi?", "Apakah air di tangki masih banyak?", "Bagaimana cuaca hari ini?",
                  "Berapa pH tanah?", "Berapa kelembapan udara sekarang?", "Berapa lux cahaya?", "kondisi tangki?"]:
            p = plan(q)
            self.assertEqual(p.kind, "reply", q)
            self.assertIn("Data tidak tersedia", p.text, q)

    def test_campuran_ke_ai_dengan_catatan(self):
        p = plan("Berapa kelembapan kaktus dan suhunya?")
        self.assertEqual(p.kind, "llm")
        self.assertTrue(any("sensor suhu" in n for n in p.notes))

    def test_kelembapan_tanah_didukung(self):
        self.assertEqual(plan("berapa kelembapan tanah sekarang?").kind, "llm")

    def test_saran_umum_tidak_dipotong(self):
        self.assertEqual(plan("suhu ideal untuk kaktus sebaiknya berapa?").kind, "llm")


class Riwayat(unittest.TestCase):
    def test_deteksi_dan_periode(self):
        an = analyze("Berapa rata-rata kelembapan kaktus 2 jam terakhir?", NAMES)
        self.assertTrue(an.want_hist)
        self.assertAlmostEqual(an.hist_h, 2.0)
        self.assertEqual(an.zones, [1])
        an = analyze("tertinggi 30 menit terakhir", NAMES)
        self.assertAlmostEqual(an.hist_h, 0.5)
        self.assertTrue(analyze("riwayat kelembapan", NAMES).want_hist)
        self.assertFalse(analyze("berapa kelembapan kaktus sekarang?", NAMES).want_hist)

    def test_batas_7_hari(self):
        an = analyze("rata-rata 30 hari terakhir", NAMES)
        self.assertEqual(an.hist_h, 168.0)
        self.assertIn("7 hari", an.hist_note)
        self.assertTrue(any("7 hari" in n for n in plan("rata-rata 30 hari terakhir").notes))

    def test_statistik(self):
        now = time.time()
        rows = [(now - 300 + i * 60, 10.0 + i, 50.0, None) for i in range(5)]   # 10,11,12,13,14
        h = hist_stats(rows)
        z = h["zones"][1]
        self.assertEqual((z["n"], z["min"], z["max"], z["avg"], z["first"], z["last"]), (5, 10.0, 14.0, 12.0, 10.0, 14.0))
        self.assertEqual(h["zones"][3]["n"], 0)
        self.assertEqual(hist_stats([])["n"], 0)

    def test_tren(self):
        now = time.time()
        naik = [(now - 600 + i * 60, 20.0 + i * 1.5, 0, 0) for i in range(10)]
        self.assertEqual(trend_of(naik, 0), "naik")
        flat = [(now - 600 + i * 60, 30.0, 0, 0) for i in range(10)]
        self.assertEqual(trend_of(flat, 0), "stabil")
        self.assertEqual(trend_of(naik[:3], 0), "belum cukup data")

    def test_konteks_memuat_riwayat(self):
        now = time.time()
        rows = [(now - 3600 + i * 60, 30.0 + (i % 5), 50.0, 70.0) for i in range(60)]
        an = analyze("rata-rata kelembapan kaktus 1 jam terakhir", NAMES, now)
        f = facts(hist=hist_stats(rows), hist_hours=1.0)
        ctx = render_context(f, an, [])
        self.assertIn("[RIWAYAT 1 jam terakhir]", ctx)
        self.assertIn("Z1 Kaktus: awal 30.0%", ctx)
        self.assertNotIn("Z2 Mawar: awal", ctx)                 # hanya tanaman yang ditanyakan


class Konteks(unittest.TestCase):
    def test_isi_dan_label(self):
        ctx = render_context(facts(), analyze("bagaimana kondisi tanaman?", NAMES), [])
        self.assertIn("Z1 Kaktus: 22.5% KERING; batas siram ≤35%, target 60%", ctx)
        self.assertIn("Z2 Mawar: 48.0% NORMAL", ctx)
        self.assertIn("Z3 Padi: 61.2% BASAH", ctx)
        self.assertIn("Terkering saat ini: Z1 Kaktus (22.5%)", ctx)

    def test_offline_dan_terkunci(self):
        f = facts(online=False, age=300.0)
        f["zones"][2]["locked"] = True
        ctx = render_context(f, analyze("kondisi", NAMES), [])
        self.assertIn("OFFLINE", ctx)
        self.assertIn("kondisi sekarang tidak diketahui", ctx)
        self.assertIn("TERKUNCI", ctx)

    def test_tanpa_data(self):
        f = facts(moist=(None, None, None))
        ctx = render_context(f, analyze("kondisi", NAMES), [])
        self.assertIn("TIDAK ADA DATA", ctx)

    def test_anggaran_token(self):
        # kasus terburuk: nama 24 karakter, riwayat 3 tanaman, kejadian penuh, catatan
        long = ["Tanaman Hias Panjang Nama", "Tanaman Hias Panjang Nama2", "Tanaman Hias Panjang Nama3"]
        long = [n[:24] for n in long]
        now = time.time()
        rows = [(now - 3600 + i * 60, 30.0 + (i % 7), 40.0 + (i % 5), 50.0 + (i % 3)) for i in range(120)]
        f = facts(names=long, hist=hist_stats(rows), hist_hours=1.0)
        f["events"] = [{"ts": now - i, "kind": "water", "zone": 1, "text": "siram 4 dtk (otomatis) ~60 mL"} for i in range(5)]
        f["zones"][0]["locked"] = True
        an = analyze("rata-rata semua tanaman 1 jam terakhir dan berapa kali disiram", long)
        notes = ["Sistem TIDAK punya sensor suhu. Untuk bagian itu jawab 'Data tidak tersedia'."]
        ctx = render_context(f, an, notes)
        self.assertLessEqual(est_tokens(ctx), CONTEXT_TOKEN_BUDGET, est_tokens(ctx))
        self.assertIn("[TANAMAN]", ctx)                         # bagian wajib tidak pernah dibuang

    def test_ringkasan_tanpa_ai(self):
        s = render_summary(facts(), analyze("kondisi", NAMES), [])
        self.assertIn("Kondisi tanaman:", s)
        self.assertIn("22.5%", s)


class Validator(unittest.TestCase):
    def ctx(self):
        return render_context(facts(), analyze("bagaimana kondisi tanaman?", NAMES), [])

    def test_jawaban_benar_lolos(self):
        c = self.ctx()
        a = "Kaktus berada di 22,5% dan sudah di bawah batas siram 35%. Mawar 48.0%, Padi 61.2%."
        self.assertTrue(check_answer(a, c, "kondisi?").ok)

    def test_pembulatan_wajar(self):
        self.assertTrue(check_answer("Kaktus sekitar 23% kelembapannya.", self.ctx(), "kondisi?").ok)

    def test_angka_karangan_ditolak(self):
        g = check_answer("Kaktus 27% dan Mawar 48.0%.", self.ctx(), "kondisi?")
        self.assertFalse(g.ok)
        self.assertEqual(g.bad_numbers, [27.0])

    def test_angka_non_persen_ditolak(self):
        g = check_answer("Kaktus sudah disiram 97 kali hari ini.", self.ctx(), "kondisi?")
        self.assertFalse(g.ok)

    def test_zona_dan_waktu_boleh(self):
        c = self.ctx()
        self.assertTrue(check_answer("Tanaman 2 (Mawar) normal. Terakhir disiram pukul "
                                     + time.strftime("%H:%M", time.localtime(time.time() - 3600)) + ".", c, "x").ok)

    def test_klaim_sensor_tidak_ada(self):
        self.assertFalse(check_answer("Suhu ruangan sedang panas.", self.ctx(), "x").ok)
        self.assertFalse(check_answer("Tangki air masih penuh.", self.ctx(), "x").ok)
        self.assertTrue(check_answer("Data tidak tersedia. Sistem tidak memiliki sensor suhu.", self.ctx(), "x").ok)

    def test_mode_saran_umum(self):
        a = "Saran umum: kaktus cukup disiram 1 kali seminggu."
        self.assertTrue(check_answer(a, self.ctx(), "x", strict=True).ok)        # angka 1 termasuk angka dasar
        self.assertTrue(check_answer("Saran umum: siram 7 hari sekali.", self.ctx(), "x", strict=False).ok)
        self.assertFalse(check_answer("Saran umum: jaga di 80% kelembapan.", self.ctx(), "x", strict=False).ok)


class FaktaCepat(unittest.TestCase):
    def fast(self, q, names=NAMES):
        return analyze(q, names).fast

    def test_deteksi(self):
        self.assertEqual(self.fast("Berapa kelembapan Kaktus sekarang?"), "moist")
        self.assertEqual(self.fast("Berapa kali Mawar disiram hari ini?"), "water")
        self.assertEqual(self.fast("Kapan Padi terakhir disiram?"), "water")
        self.assertEqual(self.fast("Apakah mode otomatis aktif?"), "auto")
        self.assertEqual(self.fast("Apakah ada tanaman yang terkunci karena anomali?"), "lock")

    def test_bukan_fakta_cepat(self):
        for q in ["Tanaman mana yang paling kering dan paling basah?",
                  "Kenapa kelembapan Kaktus turun dalam 1 jam terakhir?",
                  "Sebaiknya seberapa sering Kaktus disiram?", "Berapa kelembapan Kaktus dan kapan terakhir disiram?"]:
            self.assertIsNone(self.fast(q), q)

    def test_jawaban(self):
        f = facts()
        a = fast_answer(f, analyze("Berapa kelembapan Kaktus sekarang?", NAMES))
        self.assertIn("Kaktus: 22.5% (KERING; batas siram ≤35%, target 60%)", a)
        self.assertNotIn("Mawar", a)
        a = fast_answer(f, analyze("Berapa kali Kaktus disiram hari ini?", NAMES))
        self.assertIn("Kaktus: 3x disiram (180 mL) hari ini", a)
        a = fast_answer(f, analyze("Apakah mode otomatis aktif?", NAMES))
        self.assertEqual(a, "Mode otomatis AKTIF.")
        a = fast_answer(f, analyze("Apakah ada yang terkunci karena anomali?", NAMES))
        self.assertIn("Tidak ada tanaman yang terkunci", a)

    def test_offline_tanpa_data(self):
        f = facts(moist=(None, None, None), online=False, age=None)
        a = fast_answer(f, analyze("Berapa kelembapan Kaktus sekarang?", NAMES))
        self.assertIn("Belum ada data", a)
        a = fast_answer(f, analyze("Apakah mode otomatis aktif?", NAMES))
        self.assertIn("OFFLINE", a)
        ctx = render_context(f, analyze("kondisi", NAMES), [])
        self.assertIn("belum ada data sensor sejak server dinyalakan", ctx)
        self.assertNotIn("tidak diketahui lalu", ctx)

    def test_prompt_tidak_punya_contoh_yang_bisa_disalin(self):
        # Hasil uji nyata: Gemma menyalin angka dan kalimat dari contoh di prompt. Prompt tidak boleh memuat keduanya.
        self.assertNotIn("%", SYSTEM_PROMPT)
        self.assertIsNone(re.search(r"\d+[.,]\d+", SYSTEM_PROMPT))               # tanpa contoh angka desimal
        self.assertNotIn("hanya memiliki sensor kelembapan tanah untuk 3 tanaman", SYSTEM_PROMPT)


# ====================================================================== v4 (perbaikan dari hasil uji nyata v3)
def hist_facts(rows, hours=1.0, **kw):
    f = facts(**kw)
    f["hist"], f["hist_hours"] = hist_stats(rows), hours
    return f


class PerintahBersyaratDanJadwal(unittest.TestCase):
    """Hasil uji v3: 'Jangan siram X' dan 'Kalau X kering, siram ya' dijawab AI dengan 'Data tidak tersedia' / tanpa
    menyatakan bahwa tidak ada yang dijalankan. Kini dijawab pasti oleh kode."""

    def test_larangan(self):
        p = plan("Jangan siram Mawar")
        self.assertEqual(p.kind, "reply")
        self.assertIn("Tidak ada penyiraman yang dijalankan", p.text)
        self.assertIn("Mode Penyiraman Otomatis", p.text)              # chat tidak bisa menahan siram otomatis

    def test_bersyarat_dan_terjadwal(self):
        for q in ["Kalau Kaktus kering, siram ya", "Siram Mawar setiap hari", "Besok pagi siram Padi", "Siram Kaktus nanti sore"]:
            p = plan(q)
            self.assertEqual(p.kind, "reply", q)
            self.assertIn("tidak ada penyiraman yang dijalankan", p.text, q)

    def test_pertanyaan_tetap_ke_ai(self):
        for q in ["Kenapa jangan siram Kaktus?", "Kapan Mawar terakhir disiram?"]:
            self.assertEqual(plan(q).kind, "llm", q)

    def test_perintah_langsung_tidak_terganggu(self):
        self.assertEqual(plan("Siram Mawar 5 detik").kind, "water")
        self.assertEqual(plan("Tolong siram Kaktus").kind, "water")

    def test_saran_jadwal(self):
        for q in ["Sebaiknya seberapa sering Kaktus disiram?", "Idealnya berapa kali seminggu Mawar disiram?",
                  "Apa jadwal penyiraman Padi?"]:
            an = analyze(q, NAMES)
            self.assertTrue(an.sched, q)
            p = decide(an, NAMES, 4, 10, [(35, 60), (30, 55), (40, 70)])
            self.assertEqual(p.kind, "reply", q)
            self.assertIn("tidak memakai jadwal tetap", p.text)
            self.assertIn("Mawar siram ≤30%, target 55%", p.text)

    def test_seberapa_sering_tanpa_saran_bukan_jadwal(self):
        self.assertEqual(plan("Seberapa sering Kaktus disiram?").kind, "llm")


class FaktaCepatV4(unittest.TestCase):
    def test_deteksi(self):
        self.assertEqual(analyze("Apakah Kaktus perlu disiram?", NAMES).fast, "need")
        a = analyze("Berapa rata-rata kelembapan Kaktus dalam 1 jam terakhir?", NAMES)
        self.assertEqual((a.fast, a.hist_kinds), ("hist", ["avg"]))
        a = analyze("Berapa kelembapan terendah dan tertinggi Mawar dalam 20 menit terakhir?", NAMES)
        self.assertEqual((a.fast, sorted(a.hist_kinds)), ("hist", ["max", "min"]))
        self.assertEqual(analyze("Bagaimana tren kelembapan Kaktus 30 menit terakhir?", NAMES).fast, "trend")
        self.assertIsNone(analyze("Berapa rata-rata kelembapan Kaktus dan suhunya?", NAMES).fast)

    def test_perlu_disiram(self):
        f = facts()                                              # Kaktus 22.5 (kering), Mawar 48.0, Padi 61.2
        a = fast_answer(f, analyze("Apakah Kaktus perlu disiram?", NAMES))
        self.assertIn("Kaktus: YA, perlu disiram (22.5% KERING", a)
        self.assertIn("akan disiram otomatis", a)
        a = fast_answer(f, analyze("Apakah Mawar perlu disiram?", NAMES))
        self.assertIn("Mawar: belum perlu (48.0% NORMAL", a)
        self.assertNotIn("otomatis", a)
        a = fast_answer(facts(auto=False), analyze("Apakah Kaktus perlu disiram?", NAMES))
        self.assertIn("Mode otomatis MATI", a)
        a = fast_answer(facts(moist=(None, None, None), online=False, age=None), analyze("Apakah Kaktus perlu disiram?", NAMES))
        self.assertIn("tidak diketahui", a)

    def test_statistik_riwayat_dari_kode(self):
        t0 = time.time() - 600
        rows = [(t0 + i * 60, 30.0 + i, 50.0, 40.0 - i) for i in range(11)]       # Kaktus naik 30..40, Padi turun 40..30
        f = hist_facts(rows, hours=20 / 60)
        a = fast_answer(f, analyze("Berapa rata-rata kelembapan Kaktus dalam 20 menit terakhir?", NAMES))
        self.assertIn("Kaktus: rata-rata 35.0%", a)
        self.assertIn("11 data", a)
        a = fast_answer(f, analyze("Berapa kelembapan terendah Padi dalam 20 menit terakhir?", NAMES))
        self.assertIn("Padi: terendah 30.0%", a)
        a = fast_answer(f, analyze("Berapa kelembapan tertinggi dan terendah Kaktus dalam 20 menit terakhir?", NAMES))
        self.assertIn("tertinggi 40.0%", a)
        self.assertIn("terendah 30.0%", a)

    def test_riwayat_kosong(self):
        f = hist_facts([], hours=1.0)
        a = fast_answer(f, analyze("Berapa rata-rata kelembapan Kaktus dalam 1 jam terakhir?", NAMES))
        self.assertIn("Tidak ada data kelembapan tersimpan", a)


class BersihkanJawaban(unittest.TestCase):
    """Kalimat yang bertentangan dengan data dibuang; kalimat benar dibiarkan (pola nyata dari hasil uji Gemma)."""

    def refine(self, ans, q="Apakah Kaktus perlu disiram?", **kw):
        return refine_answer(ans, facts(**kw), analyze(q, NAMES))

    def test_data_tidak_tersedia_palsu_dibuang(self):
        out, dropped = self.refine("Kaktus berada di 22.5% KERING, di bawah batas siram 35%. Data tidak tersedia.")
        self.assertEqual(out, "Kaktus berada di 22.5% KERING, di bawah batas siram 35%.")
        self.assertEqual(len(dropped), 1)

    def test_kebiasaan_sensor_dibuang_seluruhnya(self):
        out, dropped = self.refine("Data tidak tersedia. Sistem ini hanya memiliki sensor kelembapan tanah untuk 3 tanaman.",
                                   q="Apakah mode otomatis aktif?")
        self.assertEqual(out, "")
        self.assertEqual(len(dropped), 2)

    def test_boleh_bila_sensor_memang_tidak_ada(self):
        ans = "Kelembapan Kaktus 22.5%. Data suhu tidak tersedia."
        out, dropped = self.refine(ans, q="Berapa kelembapan Kaktus dan suhunya?")
        self.assertEqual((out, dropped), (ans, []))

    def test_boleh_bila_data_memang_kosong(self):
        ans = "Data tidak tersedia."
        out, _ = self.refine(ans, moist=(None, None, None), online=False, age=None)
        self.assertEqual(out, ans)
        f = hist_facts([], hours=1.0)
        out, _ = refine_answer(ans, f, analyze("Berapa rata-rata Kaktus 1 jam terakhir?", NAMES))
        self.assertEqual(out, ans)

    def test_desimal_tidak_memecah_kalimat(self):
        out, dropped = self.refine("Kaktus 22.5% KERING. Mawar 48.0% NORMAL.")
        self.assertEqual((out, dropped), ("Kaktus 22.5% KERING. Mawar 48.0% NORMAL.", []))

    def test_saran_jadwal_berangka_dibuang(self):
        q = "Sebaiknya Kaktus diapakan?"
        out, dropped = self.refine("Kaktus 22.5% KERING. Saran umum: Pertimbangkan menyiram Kaktus setiap 15 menit, "
                                   "dengan volume sekitar 30 mL.", q=q)
        self.assertEqual(out, "Kaktus 22.5% KERING.")
        self.assertEqual(len(dropped), 1)

    def test_saran_tanpa_angka_dibiarkan(self):
        ans = "Saran umum: siram saat permukaan tanah mulai kering dan pastikan drainase baik."
        self.assertEqual(self.refine(ans, q="Bagaimana cara merawat kaktus agar tidak layu?")[1], [])

    def test_klaim_belum_disiram_palsu(self):
        # Kaktus punya catatan siram (last_water) pada fixture facts()
        out, dropped = self.refine("Kaktus 22.5% KERING. Data terakhir menunjukkan ketiga tanaman belum disiram.",
                                   q="Bagaimana kondisi semua tanaman?")
        self.assertEqual(out, "Kaktus 22.5% KERING.")
        out, dropped = self.refine("Mawar belum pernah disiram.", q="Kapan Mawar dan Padi disiram?")   # Mawar memang tanpa catatan
        self.assertEqual(dropped, [])


class HasilUjiQwen(unittest.TestCase):
    """Hasil uji nyata Qwen3 4B: penalaran Inggris bocor ke content, diakhiri </think>; think:false tidak berpengaruh."""

    def test_ambil_jawaban_setelah_tag_penutup(self):
        raw = "Okay, the user asked about fruits. Let me think...\nSo the answer is.\n</think>\n\nDua contoh buah adalah apel dan jeruk."
        self.assertEqual(clean_answer(raw), "Dua contoh buah adalah apel dan jeruk.")
        self.assertFalse(looks_like_reasoning(clean_answer(raw)))

    def test_penalaran_terpotong_terdeteksi(self):
        raw = ("Okay, let's tackle this question. The user is asking about the condition of all plants. "
               "I need to look at the DATA provided.")
        self.assertTrue(looks_like_reasoning(clean_answer(raw)))

    def test_bahasa_inggris_tanpa_penanda(self):
        self.assertTrue(looks_like_reasoning("The plant is dry and it needs water because the soil is not wet at all today."))

    def test_jawaban_indonesia_lolos(self):
        for a in ["Kaktus: 22.5% KERING; batas siram ≤35%.", "Z2 Mawar paling kering (48.0%) dengan tren turun.",
                  "Kelembapan Tanaman 1 adalah 63.1% BASAH. Data suhu tidak tersedia."]:
            self.assertFalse(looks_like_reasoning(a), a)


class CampuranFaktaDanSensor(unittest.TestCase):
    """Hasil uji Gemma: 'kelembapan dan suhunya' dijawab hanya 'Data tidak tersedia.' Kini bagian kelembapan dijawab kode."""

    def test_deteksi_dan_jawaban(self):
        an = analyze("Berapa kelembapan Kaktus dan suhunya?", NAMES)
        self.assertEqual((an.fast, an.fast_mixed), ("moist", True))
        a = fast_answer(facts(), an)
        self.assertIn("Kaktus: 22.5%", a)
        self.assertIn("Data tidak tersedia: sistem tidak memiliki sensor suhu.", a)
        self.assertNotIn("Mawar", a)

    def test_tanpa_bagian_didukung_tetap_balasan_kode(self):
        self.assertEqual(plan("Berapa suhu di garasi?").kind, "reply")

    def test_bukan_campuran(self):
        self.assertFalse(analyze("Berapa kelembapan Kaktus sekarang?", NAMES).fast_mixed)


class LabelSaranUmum(unittest.TestCase):
    def test_label_dibuang_bila_bukan_pertanyaan_saran(self):
        out, _ = refine_answer("Saran umum: Tren naik dari 27.9% ke 63.2%.", facts(), analyze("Bagaimana tren kelembapan Kaktus?", NAMES))
        self.assertEqual(out, "Tren naik dari 27.9% ke 63.2%.")

    def test_label_dipertahankan_pada_pertanyaan_saran(self):
        out, _ = refine_answer("Saran umum: siram saat tanah kering.", facts(), analyze("Bagaimana cara merawat kaktus agar tidak layu?", NAMES))
        self.assertTrue(out.startswith("Saran umum:"))


class TerkeringTerbasah(unittest.TestCase):
    """Hasil uji Llama: 'paling kering' dijawab dengan tanaman TERBASAH dan lolos validator (angkanya ada di data).
    Kini dijawab kode, jadi tidak bergantung pada model."""

    def test_deteksi(self):
        self.assertEqual(analyze("Tanaman mana yang paling kering?", NAMES).fast, "dry")
        self.assertEqual(analyze("Tanaman mana yang paling basah?", NAMES).fast, "wet")
        self.assertEqual(analyze("Siapa tanaman terkering?", NAMES).fast, "dry")
        self.assertIsNone(analyze("Mana yang paling kering dan paling basah?", NAMES).fast)

    def test_jawaban(self):
        f = facts()                                              # 22.5 / 48.0 / 61.2
        a = fast_answer(f, analyze("Tanaman mana yang paling kering?", NAMES))
        self.assertIn("Terkering saat ini: Kaktus (zona 1) 22.5%", a)
        a = fast_answer(f, analyze("Tanaman mana yang paling basah?", NAMES))
        self.assertIn("Terbasah saat ini: Padi (zona 3) 61.2%", a)

    def test_abaikan_zona_tanpa_data(self):
        a = fast_answer(facts(moist=(None, 48.0, None)), analyze("Tanaman mana yang paling basah?", NAMES))
        self.assertIn("Mawar", a)
        a = fast_answer(facts(moist=(None, None, None), online=False, age=None), analyze("Tanaman mana yang paling kering?", NAMES))
        self.assertIn("Belum ada data", a)


class KlaimMaknaSalah(unittest.TestCase):
    """Hasil uji Gemma v4.2: '52.4% tergolong kering' dan 'kekeringan sedang' padahal status zona NORMAL; Qwen: angka
    saran '15 menit' tanpa dasar data."""
    N3 = ["Tanaman 1", "Tanaman 2", "Tanaman 3"]

    def f(self):
        return facts(names=self.N3, moist=(52.4, 48.0, 99.1))          # NORMAL, NORMAL, BASAH (batas 35 / target 60)

    def test_bertentangan(self):
        f = self.f()
        for s in ["Tanaman 1 (Z1) memiliki kelembapan tanah 52.4% yang tergolong kering.",
                  "Tanaman 1 mengalami kekeringan sedang, sedangkan Tanaman 3 sangat basah.",
                  "Tanaman 2 normal; Tanaman 3 kering.", "Tanaman 2 sangat basah."]:
            self.assertTrue(contradicts_label(s, f), s)

    def test_benar_tidak_dibuang(self):
        f = self.f()
        for s in ["Z1 Tanaman 1 paling terkering dengan 52.4%.", "Z1 Tanaman 1: 52.4% NORMAL, terkering.",
                  "Z3 Tanaman 3: 99.1% BASAH.", "Tanaman 3 sangat basah dengan 99.1%.", "Tanaman 1 tidak kering.",
                  "Z2 Tanaman 2 memiliki 48.0% yang berada di bawah target 60%.",
                  "Tanaman 2 dan 3 memiliki kelembapan yang lebih tinggi."]:
            self.assertFalse(contradicts_label(s, f), s)

    def test_zona_kering_asli_tidak_dibuang(self):
        f = facts(names=self.N3, moist=(22.5, 48.0, 61.2))
        self.assertFalse(contradicts_label("Tanaman 1 kering (22.5%) dan perlu disiram.", f))

    def test_refine_membuang_kalimat_salah_saja(self):
        ans = ("Tanaman 1 memiliki kelembapan 52.4% yang tergolong kering. "
               "Tanaman 3 memiliki 99.1% BASAH. Tanaman 2 mengalami kekeringan sedang.")
        out, dropped = refine_answer(ans, self.f(), analyze("Ringkas kondisi kebun saat ini.", self.N3))
        self.assertEqual(out, "Tanaman 3 memiliki 99.1% BASAH.")
        self.assertEqual(len(dropped), 2)

    def test_angka_saran_tanpa_tanaman_dibuang(self):
        ans = ("Saran umum: Pastikan tanah tetap lembap. Jangan biarkan tanaman kering lebih dari 15 menit tanpa penyiraman. "
               "Tanaman 1 disiram 3x dalam 24 jam terakhir.")
        out, dropped = refine_answer(ans, self.f(), analyze("Apa saran perawatan tanaman sekarang?", self.N3))
        self.assertNotIn("15 menit", out)
        self.assertIn("Tanaman 1 disiram 3x", out)                    # angka dari data (menyebut tanaman) tetap
        self.assertEqual(len(dropped), 1)


class LabelKeandalan(unittest.TestCase):
    def test_tingkat(self):
        self.assertEqual(make_label("kode", "Gemma 3 4B")["level"], "pasti")
        self.assertEqual(make_label("ai", "Gemma 3 4B")["level"], "ai")
        self.assertEqual(make_label("ai", "Gemma 3 4B", dropped=2)["level"], "sebagian")
        self.assertEqual(make_label("fallback", "", ai_off=True)["level"], "ringkasan")
        lb = make_label("fallback", "Llama 3.2 3B", reason="memuat angka yang tidak ada di data sistem")
        self.assertEqual(lb["level"], "ditolak")
        self.assertIn("DITOLAK", lb["teks"])
        self.assertIn("Llama 3.2 3B", lb["teks"])

    def test_label_ai_tidak_menjanjikan_kebenaran(self):
        t = make_label("ai", "Gemma 3 4B")["teks"]
        self.assertIn("bisa keliru", t)
        self.assertNotIn("akurat", t.lower().replace("tidak akurat", ""))

    def test_peringatan_model(self):
        self.assertIn("jangan jadikan", make_label("ai", "Llama", warn="Model kecil; jangan jadikan dasar keputusan.")["teks"])

    def test_alasan(self):
        self.assertIn("angka", reason_text([99.0], []))
        self.assertIn("penalaran", reason_text([], ["jawaban berisi penalaran internal atau bahasa Inggris"]))
        self.assertIn("bertentangan", reason_text([], ["seluruh jawaban bertentangan dengan data"]))
        self.assertIn("tidak dimiliki", reason_text([], ["suhu"]))
        self.assertTrue(reason_text([], []))


class PenilaianOlehKodeV44(unittest.TestCase):
    """Hasil uji nyata v4.3: pertanyaan penilaian dijawab AI dengan makna salah (Qwen 18-24%, Gemma 16%)."""
    N = DEFAULT_NAMES

    def fast(self, q):
        return analyze(q, self.N).fast

    def ans(self, q, moist=(46.6, 47.3, 99.4), **kw):
        an = analyze(q, self.N)
        return fast_answer(facts(names=self.N, moist=moist, **kw), an)

    def test_routing(self):
        casos = {"Apakah ada tanaman yang kekurangan air?": "thirst",
                 "Tanaman mana yang perlu perhatian?": "attn",
                 "Apakah ada hal yang aneh pada sistem?": "attn",
                 "Bagaimana kondisi Tanaman 3 sekarang?": "cond",
                 "Jelaskan kondisi Tanaman 2.": "cond",
                 "Ringkas kondisi kebun saat ini.": "cond",
                 "Bagaimana kondisi semua tanaman?": "cond",
                 "Apa yang sebaiknya saya lakukan sekarang?": "todo",
                 "Apa yang harus saya lakukan?": "todo",
                 "Bagaimana pergerakan kelembapan Tanaman 2 dalam 1 jam terakhir?": "trend",
                 "Bagaimana tren kelembapan Tanaman 1 dalam 30 menit terakhir?": "trend",
                 "Apakah penyiraman otomatis berjalan dengan baik?": "auto",
                 "Apakah Tanaman 2 perlu disiram?": "need",
                 "Berapa kali Tanaman 1 disiram selama 24 jam?": "water"}
        for q, k in casos.items():
            self.assertEqual(self.fast(q), k, q)

    def test_tetap_ke_ai(self):
        for q in ["Bagaimana cara merawat tanaman agar tidak layu?", "Apa akibatnya jika tanaman kekurangan air terlalu lama?",
                  "Kenapa tanaman bisa membusuk kalau terlalu basah?", "Bandingkan Tanaman 1 dengan semua tanaman."]:
            self.assertIsNone(self.fast(q), q)

    def test_generic_konsep(self):
        for q in ["Kenapa tanaman bisa membusuk kalau terlalu basah?", "Apa akibatnya jika tanaman kekurangan air terlalu lama?",
                  "Apa tips merawat tanaman supaya daunnya tidak menguning?"]:
            self.assertTrue(analyze(q, self.N).generic_advice, q)
        for q in ["Mengapa kelembapan Tanaman 2 turun?", "Apakah pompa mati?", "Jelaskan arti status KERING, NORMAL, dan BASAH.", "Bandingkan kondisi Tanaman 1 dan Tanaman 3.",
                  "Bagaimana kondisi tanaman yang layu sekarang?"]:
            self.assertFalse(analyze(q, self.N).generic_advice, q)

    def test_generic_advice(self):
        self.assertTrue(analyze("Bagaimana cara merawat tanaman agar tidak layu?", self.N).generic_advice)
        self.assertFalse(analyze("Apa saran perawatan Tanaman 2 sekarang?", self.N).generic_advice)
        self.assertFalse(analyze("Apa yang sebaiknya saya lakukan sekarang?", self.N).generic_advice)

    def test_kekurangan_air_tidak_ada(self):
        a = self.ans("Apakah ada tanaman yang kekurangan air?")
        self.assertTrue(a.startswith("Tidak ada tanaman yang kekurangan air"), a)
        self.assertIn("Terkering: Tanaman 1 46.6%", a)
        self.assertNotIn("Ya,", a)

    def test_kekurangan_air_ada(self):
        a = self.ans("Apakah ada tanaman yang kekurangan air?", moist=(30.0, 47.3, 99.4))
        self.assertTrue(a.startswith("Ya, ada yang kekurangan air"), a)
        self.assertIn("Tanaman 1 30.0%", a)
        a2 = self.ans("Apakah ada tanaman yang kekurangan air?", moist=(30.0, 47.3, 99.4), auto=False)
        self.assertIn("Mode otomatis MATI", a2)

    def test_perlu_perhatian(self):
        a = self.ans("Tanaman mana yang perlu perhatian?")
        self.assertTrue(a.startswith("Tidak ada masalah terdeteksi"), a)
        self.assertIn("Tanaman 3 berstatus BASAH", a)
        b = self.ans("Tanaman mana yang perlu perhatian?", moist=(20.0, 47.3, 70.0))
        self.assertIn("Tanaman 1 20.0% KERING", b)
        c = self.ans("Apakah ada hal yang aneh pada sistem?", online=False)
        self.assertIn("OFFLINE", c)
        d = self.ans("Apakah ada hal yang aneh pada sistem?", auto=False)
        self.assertIn("mode otomatis MATI", d)

    def test_tindakan(self):
        a = self.ans("Apa yang sebaiknya saya lakukan sekarang?")
        self.assertTrue(a.startswith("Tidak ada tindakan yang diperlukan"), a)
        b = self.ans("Apa yang sebaiknya saya lakukan sekarang?", moist=(20.0, 47.3, 70.0))
        self.assertIn("akan disiram otomatis", b)
        c = self.ans("Apa yang sebaiknya saya lakukan sekarang?", moist=(20.0, 47.3, 70.0), auto=False)
        self.assertIn("siram manual", c)

    def test_kondisi(self):
        a = self.ans("Bagaimana kondisi Tanaman 3 sekarang?")
        self.assertIn("Tanaman 3 (zona 3): 99.4% BASAH", a)
        self.assertNotIn("Tanaman 1 (zona 1)", a)
        b = self.ans("Bagaimana kondisi semua tanaman?")
        for n in ("Tanaman 1", "Tanaman 2", "Tanaman 3"):
            self.assertIn(n, b)
        self.assertIn("Terkering: Tanaman 1 46.6%", b)

    def test_tren_dihitung_kode(self):
        t0 = time.time() - 1800
        st = lambda a, b, mn, mx: {"n": 5, "first": a, "last": b, "min": mn, "max": mx, "avg": (a + b) / 2,
                                    "min_ts": t0, "max_ts": t0 + 60}
        h = {"n": 5, "first_ts": t0, "last_ts": t0 + 1800,
             "zones": {1: st(27.9, 60.6, 27.9, 62.8), 2: st(54.9, 45.0, 44.0, 54.9), 3: st(80.0, 81.0, 79.0, 82.0)}}
        a = self.ans("Bagaimana tren kelembapan Tanaman 1 dalam 30 menit terakhir?", hist=h, hist_hours=0.5)
        self.assertIn("Tanaman 1: naik (27.9% → 60.6%, +32.7 poin)", a)
        self.assertIn("pernah menyentuh batas siram", a)  # min 27.9 <= 35
        b = self.ans("Bagaimana pergerakan kelembapan Tanaman 2 dalam 1 jam terakhir?", hist=h, hist_hours=1.0)
        self.assertIn("Tanaman 2: turun (54.9% → 45.0%, -9.9 poin)", b)
        self.assertNotIn("Tanaman 1:", b)
        c = self.ans("Bagaimana tren kelembapan semua tanaman 30 menit terakhir?", hist=h, hist_hours=0.5)
        self.assertIn("Tanaman 3: stabil", c)
        d = self.ans("Bagaimana tren kelembapan Tanaman 1 30 menit terakhir?", hist=None, hist_hours=0.5)
        self.assertIn("Tidak ada data", d)


class KlaimBatasSalahV44(unittest.TestCase):
    """Kalimat nyata dari jawaban Qwen/Gemma pada uji v4.3 yang lolos padahal salah."""
    N = DEFAULT_NAMES

    def f(self):
        return facts(names=self.N, moist=(46.0, 45.8, 98.6))

    def drop(self, sentence, q="Ringkas kondisi kebun saat ini."):
        out, dropped = refine_answer(sentence, self.f(), analyze(q, self.N))
        return not out and len(dropped) == 1

    def test_dibuang(self):
        for s in ["Ya, ada tanaman yang kekurangan air. Tanaman 2 (Z2) memiliki kelembapan 45.8% yang masih di bawah target 60% dan di bawah batas siram 35%.".split(". ", 1)[1],
                  "Tanaman 2 memiliki 45.8% di bawah batas siram 35%.",
                  "Ya, ada tanaman yang kekurangan air.",
                  "Tanaman 1 dan 2 masih di bawah batas kelembapan normal.",
                  "Pompa semua tanaman mati, padahal sistem seharusnya menyiram saat kelembapan turun di bawah batas 35%.",
                  "Z1 Tanaman 1 dan Z2 Tanaman 2 juga perlu diperhatikan karena kelembapannya melebihi batas siram 35%.",
                  "Tanaman 3 terlalu basah dengan 98.1% NORMAL.",
                  "Tanaman 1 (Z1) sedang dalam mode mati setelah penyiraman 4 detik."]:
            self.assertTrue(self.drop(s), s)

    def test_dipertahankan(self):
        f = self.f()
        for s in ["Tanaman 2 memiliki kelembapan 45.8%, di atas batas siram 35%.",
                  "Tanaman 2 tidak kekurangan air.",
                  "Tanaman 2 belum perlu disiram karena di atas batas siram 35%.",
                  "Tanaman 3 98.6% BASAH, melebihi target 60%.",
                  "Tanaman 2 (Z2) 45.8% NORMAL, terkering saat ini.",
                  "Tanaman 2 memiliki kelembapan tanah sebesar 45,6% yang termasuk dalam kategori NORMAL."]:
            out, dropped = refine_answer(s, f, analyze("Ringkas kondisi kebun saat ini.", self.N))
            self.assertEqual(dropped, [], s)

    def test_ada_yang_kering_maka_klaim_benar(self):
        f = facts(names=self.N, moist=(30.0, 45.8, 98.6))
        out, dropped = refine_answer("Tanaman 1 30.0% di bawah batas siram 35%.", f, analyze("Jelaskan Tanaman 1", self.N))
        self.assertEqual(dropped, [])

    def test_saran_umum_tanpa_angka_dan_data(self):
        an = analyze("Bagaimana cara merawat tanaman agar tidak layu?", self.N)
        ans = ("Saran umum: Siram secukupnya dan jangan sampai tergenang. "
               "Tanaman 3 (Z3) saat ini sangat basah dengan 98.9% kelembapan tanah. "
               "Periksa kondisi tanah secara berkala, misalnya setiap 2 hari.")
        out, dropped = refine_answer(ans, self.f(), an)
        self.assertEqual(out, "Saran umum: Siram secukupnya dan jangan sampai tergenang.")
        self.assertEqual(len(dropped), 2)

    def test_konteks_saran_umum_tanpa_angka_sensor(self):
        import re as _re
        main_src = (Path(__file__).resolve().parent.parent / "backend" / "main.py").read_text(encoding="utf-8")
        self.assertIn("GENERIC_ADVICE_CTX if an.generic_advice", main_src)
        m = _re.search(r'GENERIC_ADVICE_CTX = \((.*?)\)\n', main_src, _re.S)
        self.assertIsNotNone(m)
        self.assertNotRegex(m.group(1), r"\d")


class DefinisiPenyebabPerbandinganV45(unittest.TestCase):
    """Hasil uji nyata v4.4: Gemma/Llama menjawab 'Data tidak tersedia' untuk definisi/penyebab/perbandingan;
    jawaban umum yang tidak membahas tanaman yang ditanyakan lolos; 'cahaya' pada saran umum menolak jawaban sah."""
    N = DEFAULT_NAMES

    def ans(self, q, moist=(46.6, 47.3, 99.4)):
        return fast_answer(facts(names=self.N, moist=moist), analyze(q, self.N))

    def test_definisi(self):
        a = self.ans("Jelaskan arti status KERING, NORMAL, dan BASAH.")
        self.assertIn("KERING: kelembapan sama dengan atau di bawah batas siram", a)
        self.assertIn("Tanaman 1 ≤35% / 60%", a)

    def test_penyebab_jujur(self):
        a = self.ans("Mengapa kelembapan Tanaman 2 turun?")
        self.assertIn("bukan penyebab perubahannya", a)
        self.assertIn("Tanaman 2 (zona 2): 47.3%", a)
        self.assertNotIn("Tanaman 1 (zona 1)", a)

    def test_banding(self):
        a = self.ans("Bandingkan kondisi Tanaman 1 dan Tanaman 3.")
        self.assertIn("Perbandingan: Tanaman 1 (46.6%) lebih kering daripada Tanaman 3 (99.4%)", a)
        self.assertNotIn("Tanaman 2 (zona 2)", a)

    def test_pengandaian_tidak_dijawab_kode(self):
        an = analyze("Apa akibatnya jika tanaman kekurangan air terlalu lama?", self.N)
        self.assertIsNone(an.fast)
        self.assertTrue(an.generic_advice)

    def test_off_topic(self):
        f = facts(names=self.N)
        an = analyze("Bandingkan kelembapan Tanaman 1 dan Tanaman 2 secara singkat?", self.N)
        self.assertTrue(off_topic("Kelembapan tanah adalah faktor penting untuk pertumbuhan tanaman.", f, an))
        self.assertFalse(off_topic("Tanaman 1 lebih kering daripada Tanaman 2.", f, an))
        self.assertFalse(off_topic("Z1 lebih kering.", f, an))

    def test_saran_umum_boleh_menyebut_cahaya_tapi_bukan_klaim_sensor(self):
        g = check_answer("Saran umum: Pastikan tanaman mendapat cahaya matahari yang cukup.", "[CATATAN]", "cara merawat?", strict=False, generic=True)
        self.assertTrue(g.ok, g)
        g2 = check_answer("Sistem memantau cahaya tanaman.", "[CATATAN]", "cara merawat?", strict=False, generic=True)
        self.assertFalse(g2.ok)
        g3 = check_answer("Pastikan tanaman mendapat cahaya.", "[CATATAN]", "tips?", strict=False, generic=False)
        self.assertFalse(g3.ok)                                  # di luar mode umum tetap ketat

    def test_definisi_kering_tidak_dibuang_pada_mode_umum(self):
        f = facts(names=self.N, moist=(46.6, 47.3, 99.4))
        an = analyze("Apa akibatnya jika tanaman kekurangan air terlalu lama?", self.N)
        out, dropped = refine_answer("Tanaman yang kekurangan air akan layu. Tanah di bawah batas wajar membuat akar kering.", f, an)
        self.assertEqual(dropped, [])


class VersiBerkas(unittest.TestCase):
    def test_versi(self):
        self.assertEqual(VERSION, "4.5")
        main_src = (Path(__file__).resolve().parent.parent / "backend" / "main.py").read_text(encoding="utf-8")
        self.assertIn(f'MAIN_VERSION = "{VERSION}"', main_src)         # main.py dan ai_logic.py harus satu paket
        self.assertIn("if an.fast:", main_src)


if __name__ == "__main__":
    unittest.main(verbosity=1)
