"""Ollama PALSU untuk menguji alur backend tanpa model asli (BUKAN untuk menilai kualitas AI).
Jalankan:  MOCK_MODE=baik python tests/mock_ollama.py 11500
  baik       -> jawaban selalu bersumber dari blok DATA (angka sama persis)
  halusinasi -> jawaban selalu memuat angka dan sensor karangan
  campur     -> bergantian baik / halusinasi
  tidaktersedia -> jawaban baik + kalimat penutup "Data tidak tersedia..." yang salah (kebiasaan Gemma pada uji nyata)
  maknasalah -> jawaban baik + kesimpulan salah ("Tanaman 1 sangat basah", "Tanaman 2 kekeringan sedang", klaim batas siram
                keliru) dan angka saran "15 menit"
  inggris    -> penalaran bahasa Inggris tanpa jawaban (pola Qwen3 hasil uji nyata)
  thinktag   -> penalaran Inggris + </think> + jawaban Indonesia yang benar
"""
import os
import re
import sys

import uvicorn
from fastapi import FastAPI, Request

MODE = os.getenv("MOCK_MODE", "baik")
app = FastAPI()
count = {"n": 0}
TAGS = ["qwen3:4b-instruct", "llama3.2:3b", "gemma3:4b"]


@app.get("/api/tags")
def tags():
    return {"models": [{"name": t} for t in TAGS]}


@app.get("/api/ps")
def ps():
    return {"models": [{"name": TAGS[0]}]}


@app.post("/api/generate")
async def generate(req: Request):
    return {"done": True}


def grounded(data: str, question: str) -> str:
    if "[RIWAYAT" in data:
        block = data.split("[RIWAYAT", 1)[1].split("\n[", 1)[0]
        period = block.split("]", 1)[0].strip()                      # mis. "30 menit terakhir"
        lines = [ln for ln in block.split("\n")[1:] if ln.startswith("Z")]
        return f"Periode data: {period}. " + ". ".join(lines[:3]) + "."
    zl = re.findall(r"^Z\d [^\n]+?: [\d.]+% [A-Z ]+", data, flags=re.M)
    prefix = "Data tidak tersedia untuk bagian itu. " if "TIDAK punya" in data else ""
    return prefix + ". ".join(zl[:3]) + "."


@app.post("/api/chat")
async def chat(req: Request):
    body = await req.json()
    user = body["messages"][-1]["content"]
    data = user.split("DATA:\n", 1)[1].split("\n\nPERTANYAAN:", 1)[0]
    q = user.split("PERTANYAAN:", 1)[1].split("\n\nJAWABAN:", 1)[0].strip()
    count["n"] += 1
    bad = MODE == "halusinasi" or (MODE == "campur" and count["n"] % 2 == 0)
    umum = data.startswith("[CATATAN] Pertanyaan umum")      # v4.4: saran umum tanpa data sensor
    if umum:
        ans = ("Saran umum: Siram secukupnya dan jangan sampai tergenang. Periksa kondisi tanah secara berkala."
               if not bad else "Saran umum: Tanaman 3 sangat basah dengan 98.9% dan perlu disiram setiap 2 hari.")
    else:
        ans = "Kelembapan tanaman 77%, suhu ruangan 28 derajat, tangki penuh." if bad else grounded(data, q)
    if MODE == "tidaktersedia" and "TIDAK punya" not in data:
        ans += " Data tidak tersedia. Sistem ini hanya memiliki sensor kelembapan tanah untuk 3 tanaman."
    if MODE == "maknasalah" and "TIDAK punya" not in data:
        ans += " Tanaman 1 sangat basah. Ya, ada tanaman yang kekurangan air. Tanaman 2 di bawah batas siram 35%. Tanaman 2 mengalami kekeringan sedang. Jangan biarkan tanaman kering lebih dari 15 menit."
    if MODE == "inggris":
        ans = "Okay, let's tackle this question. The user is asking about the plants. I need to look at the DATA provided."
    elif MODE == "thinktag":
        ans = "Okay, the user asks something. Let me check the DATA.\n</think>\n\n" + grounded(data, q)
    return {"message": {"role": "assistant", "content": ans},
            "prompt_eval_count": len(user) // 3, "eval_count": len(ans) // 3}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 11500, log_level="warning")
