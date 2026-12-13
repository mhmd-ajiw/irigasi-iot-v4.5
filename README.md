# IoT Otomatis berbasis Ai Models Local

Struktur:
- firmware/irigasi/irigasi.ino  -> kode ESP32 (Arduino IDE / arduino-cli)
- backend/main.py               -> server FastAPI: MQTT, aturan penyiraman, endpoint chat AI
- backend/ai_logic.py           -> logika chat AI (pemahaman perintah, statistik, konteks, validator jawaban)
- backend/static/index.html     -> dashboard web Botanica (HP dan laptop)
- backend/static/kalibrasi.html -> dashboard ringkas & panel kalibrasi sensor
- tests/uji_ai.py               -> uji penerimaan AI chat (jalankan di laptop saat backend aktif)
- tests/                        -> uji logika tanpa Ollama (test_ai_logic.py) dan Ollama tiruan (mock_ollama.py)
- config/mosquitto.conf         -> konfigurasi broker MQTT
- running.fish                 -> menjalankan backend (fish shell)

Pengujian dengan OS : Linux CachyOS + Fishell

Coba tanpa hardware:  ./running.fish simulasi   lalu buka http://localhost:8000
Panel kalibrasi:      http://localhost:8000/kalibrasi.html
Dari HP (WiFi sama):  http://IP-LAPTOP:8000   (cek IP: ip -br a; buka port 8000 di firewall)

## AI chat (versi akurat)
Kode yang memahami pertanyaan, menghitung, dan memeriksa angka; model Ollama hanya merangkai kalimat.
Jawaban AI yang memuat angka atau sensor di luar data otomatis dibuang dan diganti ringkasan dari data;
kalimat yang bertentangan dengan data (mis. "Data tidak tersedia" padahal ada) dibuang dari jawaban.
Setiap jawaban chat berlabel (pasti / AI / ditolak) agar pengguna tahu seberapa jauh bisa dipercaya.
Qwen memakai tag qwen3:4b-instruct: jalankan "ollama pull qwen3:4b-instruct" sebelum memilihnya di dashboard.

**PENTING** saat memperbarui: salin SELURUH folder backend/ (main.py dan ai_logic.py harus satu versi), matikan
backend lama (pkill -f 'uvicorn main:app'), lalu jalankan ulang. uji_ai.py memeriksa versi (harus v4.5) sebelum menguji.

Uji (backend harus sudah jalan, idealnya Ollama + model terpilih juga):
    python3 tests/test_ai_logic.py          # uji logika, tidak butuh Ollama
    python3 tests/uji_ai.py --ulang 3             # uji penerimaan ke backend; simpan hasil_uji_ai.json
