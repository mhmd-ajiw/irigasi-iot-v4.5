#!/usr/bin/env fish
# Menjalankan backend + dashboard (fish shell).
# Pemakaian:  ./jalankan.fish           -> mode nyata (butuh ESP32 + Mosquitto)
#             ./jalankan.fish simulasi  -> mode demo tanpa hardware
cd (dirname (status filename))/backend
test -d .venv; or python -m venv .venv
source .venv/bin/activate.fish
pip install -q -r requirements.txt

set -gx OLLAMA_MODEL_KEY qwen        # pilihan awal: qwen | llama | gemma (bisa diganti dari dashboard)
set -gx MQTT_USER iot
# set -gx MQTT_PASS "password-mqtt-anda"      # <- isi, atau export sebelum menjalankan skrip

if test "$argv[1]" = simulasi
    set -gx SIMULATE 1
    # set -gx SIM_FAULT_ZONE 3                 # <- aktifkan untuk mendemokan deteksi anomali
end

uvicorn main:app --host 0.0.0.0 --port 8000
