"""Giọng đọc bằng API ai33.pro (nguồn giọng đọc duy nhất của xưởng). Chỉ dùng thư viện chuẩn + ffmpeg.

    python3 -I tools/giong_ai33.py kiem                                   # khoá + credit còn (miễn phí)
    python3 -I tools/giong_ai33.py ds-giong --nha-cung-cap elevenlabs --tim ja   # tìm giọng (miễn phí)
    python3 -I tools/giong_ai33.py thu <voice_id> [--cau "..."] --dong-y  # đọc thử 1 câu (tốn ít credit)
    python3 -I tools/giong_ai33.py doc <thu-muc-video> --bao-gia          # báo giá, chưa đọc
    python3 -I tools/giong_ai33.py doc <thu-muc-video> --dong-y [--giong ID] [--toc-do 1.0]

Khoá: biến môi trường AI33_API_KEY, hoặc dòng AI33_API_KEY=... trong .env ở gốc xưởng (đã nằm trong .gitignore).
Giọng mặc định lấy từ channels/<kenh>/xuong.json → giong {"engine": "ai33", "voice": ..., "speed": ...}.

Cách đọc: mỗi đoạn văn (một dòng của script.txt) là một lần gọi để ngữ điệu và ngắt nghỉ liền mạch; lưu đệm ở
2_giong-doc/_phan/ (chạy lại không tốn thêm). ai33 trả kèm mốc thời gian từng chữ (with_transcript) → SRT chia theo câu,
câu dài chia ở dấu 、 thành cụm ≤ CUE_MAX ký tự, thời điểm lấy từ giọng thật. Ghép → 2_giong-doc/giong.wav (48 kHz mono).
Sổ chi phí: 2_giong-doc/chi_phi.csv.
API (theo client đã chạy thật ở tool revest video/long-tieng): header xi-api-key · POST /v3/text-to-speech (form) →
task_id · GET /v1/task/{id} → metadata.audio_url · GET /v3/voices · GET /v1/credits.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://api.ai33.pro"
VND_PER_CREDIT = 0.2
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) xuong-video"
CHUNK_MAX = 150                        # ký tự tối đa mỗi lần đọc (dài hơn ai33 hay bỏ câu cuối)
GAP_IN = 0.2                           # khoảng lặng giữa hai phần của cùng một đoạn
GAP_PARA = 0.5                         # khoảng lặng thêm giữa hai đoạn văn (giây); trong đoạn để máy tự ngắt
CUE_MAX = 28                           # ký tự tối đa mỗi dòng phụ đề trước khi chia ở 、
_lock = threading.Lock()


class AI33Error(RuntimeError):
    client_error = False


def api_key() -> str:
    k = os.getenv("AI33_API_KEY", "").strip()
    env = ROOT / ".env"
    if not k and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("AI33_API_KEY="):
                k = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not k:
        raise AI33Error(f"chưa có khoá ai33: thêm dòng AI33_API_KEY=... vào {env}")
    return k


def req(method: str, path: str, params: dict | None = None, form: dict | None = None, retries: int = 3):
    url = BASE + path + (("?" + urllib.parse.urlencode(params)) if params else "")
    body, headers = None, {"xi-api-key": api_key(), "Accept": "application/json", "User-Agent": UA}
    if form is not None:
        b = uuid.uuid4().hex
        body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                        for k, v in form.items() if v is not None) + f"--{b}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={b}"
    last, i, full_since = None, 0, None
    while i < retries:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers, method=method), timeout=120) as r:
                data = json.loads(r.read())
            if isinstance(data, dict) and data.get("success") is False:
                e = AI33Error(f"{path}: {json.dumps(data, ensure_ascii=False)[:400]}")
                e.client_error = True
                raise e
            return data
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            if e.code == 429 and "active_task_limit" in text:  # hàng đợi tài khoản đầy: chờ, không tính lần thử
                full_since = full_since or time.time()
                if time.time() - full_since > 1200:
                    raise AI33Error("hàng đợi ai33 đầy quá 20 phút") from None
                time.sleep(10)
                continue
            last = AI33Error(f"{path}: HTTP {e.code} {text[:400]}")
            last.client_error = e.code < 500 and e.code != 429
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = AI33Error(f"{path}: {e}")
        except AI33Error as e:
            last = e
        if getattr(last, "client_error", False):
            raise last
        i += 1
        time.sleep(3 * i)
    raise last or AI33Error(path)


def download(url: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    last = None
    for i in range(3):
        try:
            tmp = path.with_name(path.name + ".part")
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f)
            tmp.replace(path)
            return
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            time.sleep(3 * (i + 1))
    raise AI33Error(f"không tải được audio: {last}")


def tts(text: str, voice: str, speed: float, out: Path, ledger: Path | None, note: str = "", transcript: bool = False) -> dict:
    """Đọc 1 đoạn → out. Link audio lưu ngay (<out>.url.json) để tải lỗi thì chạy lại không phải trả tiền đọc lại."""
    side = out.with_name(out.name + ".url.json")
    if side.exists():
        task = json.loads(side.read_text(encoding="utf-8"))
    else:
        d = req("POST", "/v3/text-to-speech", form={"text": text, "voice_id": voice, "speed": speed, "with_transcript": "true" if transcript else "false"})
        t0 = time.time()
        while True:
            task = req("GET", f"/v1/task/{d['task_id']}")
            if task.get("status") == "done":
                break
            if task.get("status") == "error":
                raise AI33Error(f"task lỗi: {task.get('error_message')}")
            if time.time() - t0 > 900:
                raise AI33Error("task quá 15 phút")
            time.sleep(1.5)
        if ledger is not None and task.get("credit_cost") is not None:
            with _lock:
                new = not ledger.exists()
                ledger.parent.mkdir(parents=True, exist_ok=True)
                with open(ledger, "a", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    if new:
                        w.writerow(["thoi_gian", "ky_tu", "credit", "vnd", "ghi_chu"])
                    c = float(task["credit_cost"])
                    w.writerow([dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), len(text), c, round(c * VND_PER_CREDIT), note])
        side.parent.mkdir(parents=True, exist_ok=True)
        md = task.get("metadata") or {}
        side.write_text(json.dumps({"credit_cost": task.get("credit_cost"),
                                    "metadata": {"audio_url": md.get("audio_url"), "json_url": md.get("json_url")}}), encoding="utf-8")
    url = (task.get("metadata") or {}).get("audio_url")
    if not url:
        side.unlink(missing_ok=True)
        raise AI33Error(f"không có audio_url: {task.get('metadata')}")
    if transcript:
        ju = (task.get("metadata") or {}).get("json_url")
        if not ju:
            side.unlink(missing_ok=True)
            raise AI33Error("không có json_url (mốc thời gian)")
        download(ju, out.with_suffix(".json"))
    download(url, out)
    side.unlink(missing_ok=True)
    return task


def duration(p: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(p)],
                       capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


# ------------------------------------------------------------------ chia lời

def sentences(script: str) -> list[dict]:
    """[{text, para}] — mỗi câu kết thúc ở 。？！ (giữ dấu), theo từng đoạn (dòng) của script.txt."""
    out = []
    for pi, para in enumerate(p.strip() for p in script.splitlines()):
        if not para:
            continue
        for s in re.findall(r"[^。？！?!]+[。？！?!]*", para):
            if s.strip():
                out.append({"text": s.strip(), "para": pi})
    return out


def sub_cues(text: str) -> list[str]:
    """Chia một câu thành các dòng phụ đề ≤ CUE_MAX ký tự, ngắt sau dấu 、 gần nhất."""
    if len(text) <= CUE_MAX:
        return [text]
    pieces = re.findall(r"[^、]+、?", text)
    out, cur = [], ""
    for p in pieces:
        if cur and len(cur) + len(p) > CUE_MAX:
            out.append(cur)
            cur = ""
        cur += p
    if cur:
        out.append(cur)
    return out


def ts(x: float) -> str:
    ms = round(x * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def channel_voice(vdir: Path) -> dict:
    x = vdir.parents[1] / "xuong.json"
    g = (json.loads(x.read_text(encoding="utf-8")) if x.exists() else {}).get("giong") or {}
    return g


# ------------------------------------------------------------------ lệnh

def cmd_kiem(a) -> int:
    print(json.dumps(req("GET", "/v1/credits"), ensure_ascii=False))
    return 0


def cmd_ds_giong(a) -> int:
    allv, page = [], 1
    while True:
        d = req("GET", "/v3/voices", params={"provider": a.nha_cung_cap, "page": page, "page_size": 100})
        items = d.get("voices") or d.get("data") or d.get("items") or (d if isinstance(d, list) else [])
        allv += items
        if len(items) < 100 or page >= 20:
            break
        page += 1
    if a.tim:
        q = a.tim.lower()
        allv = [v for v in allv if q in json.dumps(v, ensure_ascii=False).lower()]
    out = Path(a.ra) if a.ra else ROOT / "app" / "ai33_giong.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(allv, ensure_ascii=False, indent=1), encoding="utf-8")
    for i, v in enumerate(allv, 1):
        vid = v.get("voice_id") or v.get("id")
        info = {k: v.get(k) for k in ("gender", "locale", "language", "accent", "age", "category", "description") if v.get(k)}
        print(f"{i:>3}. {vid}  {v.get('name', '')}  {json.dumps(info, ensure_ascii=False)[:160]}")
    print(f"\n{len(allv)} giọng → {out}")
    return 0


def cmd_thu(a) -> int:
    text = a.cau or "こんにちは。今日は、ある会社の知られざる物語をお話しします。"
    if not a.dong_y:
        print(f"Đọc thử {len(text)} ký tự bằng {a.giong}. Thêm --dong-y để đọc thật (tốn credit).")
        return 0
    out = Path(a.ra) if a.ra else ROOT / "app" / "ai33_thu" / f"{re.sub(r'[^A-Za-z0-9_-]+', '_', a.giong)}.mp3"
    t = tts(text, a.giong, a.toc_do, out, ROOT / "app" / "ai33_thu" / "chi_phi.csv", f"thử {a.giong}")
    d = duration(out)
    print(f"✓ {out}: {d:.1f}s, {len(text) / max(d, .1):.1f} ký tự/giây, {t.get('credit_cost')} credit")
    return 0


NOPUNCT = re.compile(r"[\s、。，,．.！？!?「」『』（）()・：:…ー〜]")


def char_times(text: str, tr_path: Path, dur: float) -> list[tuple[float, float]]:
    """(start, end) cho từng ký tự của `text`, căn theo mốc thời gian từng chữ của ai33 (ASR trên audio vừa đọc).
    Ký tự không khớp (dấu câu, chữ ASR viết khác) được nội suy từ hai bên."""
    import difflib
    words = []
    if tr_path.exists():
        for seg in json.loads(tr_path.read_text(encoding="utf-8")):
            words += [w for w in seg.get("words", []) if w.get("type", "word") == "word"]
    a_idx = [i for i, ch in enumerate(text) if not NOPUNCT.match(ch)]
    a = [text[i] for i in a_idx]
    b, bt = [], []
    for w in words:
        cs = [ch for ch in w["text"] if not NOPUNCT.match(ch)]
        for k, ch in enumerate(cs):
            s = w["start"] + (w["end"] - w["start"]) * k / max(1, len(cs))
            e = w["start"] + (w["end"] - w["start"]) * (k + 1) / max(1, len(cs))
            b.append(ch); bt.append((s, e))
    known = {}
    if b:
        for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
            for k in range(m.size):
                known[a_idx[m.a + k]] = bt[m.b + k]
    lo = words[0]["start"] if words else 0.0
    hi = words[-1]["end"] if words else dur
    ks = sorted(known)
    out = []
    for i in range(len(text)):
        if i in known:
            out.append(known[i]); continue
        prev = max((k for k in ks if k < i), default=None)
        nxt = min((k for k in ks if k > i), default=None)
        p_t, p_i = (known[prev][1], prev) if prev is not None else (lo, -1)
        n_t, n_i = (known[nxt][0], nxt) if nxt is not None else (hi, len(text))
        x = p_t + (n_t - p_t) * (i - p_i) / max(1, n_i - p_i)
        out.append((x, x))
    cover = len(known) / max(1, len(a))
    return out, cover


def cmd_doc(a) -> int:
    vdir = Path(a.video).resolve()
    script = vdir / "1_kich-ban" / "script.txt"
    gd = vdir / "2_giong-doc"
    g = channel_voice(vdir)
    voice = a.giong or g.get("voice")
    speed = a.toc_do or float(g.get("speed") or 1.0)
    if not voice:
        raise AI33Error("chưa có voice_id: đặt giong.voice trong xuong.json của kênh hoặc truyền --giong")
    # mỗi đoạn văn (một dòng của script.txt) là một lần đọc → ngữ điệu liền mạch trong đoạn
    # đoạn dài hơn CHUNK_MAX bị ai33 đọc cụt đuôi → tách ở cuối câu thành nhiều lần đọc
    paras = [p.strip() for p in script.read_text(encoding="utf-8").splitlines() if p.strip()]
    chunks = []
    for pi, p in enumerate(paras):
        parts, cur = [], ""
        for s in re.findall(r"[^。？！?!]+[。？！?!]*", p):
            if cur and len(cur) + len(s) > CHUNK_MAX:
                parts.append(cur); cur = ""
            cur += s
        parts.append(cur)
        for x in parts:
            h = hashlib.sha1(f"v2|{voice}|{speed}|{x}".encode()).hexdigest()[:16]
            chunks.append({"text": x, "para": pi, "file": gd / "_phan" / f"{h}.mp3"})
    if a.doan:
        # đọc lại đúng những đoạn chỉ định (số thứ tự như trong cảnh báo); bản cũ cất vào _phan/_cu/, đoạn khác giữ nguyên
        try:
            pick = sorted({int(x) for x in re.split(r"[,\s]+", a.doan.strip()) if x})
        except ValueError:
            raise AI33Error("--doan phải là các số, vd. 4,29,124")
        bad = [n for n in pick if not 1 <= n <= len(chunks)]
        if bad:
            raise AI33Error(f"không có đoạn {bad} (kịch bản có {len(chunks)} đoạn)")
        if not a.bao_gia and a.dong_y:
            bk = gd / "_phan" / "_cu" / dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            for n in pick:
                for f in (chunks[n - 1]["file"], chunks[n - 1]["file"].with_suffix(".json")):
                    if f.exists():
                        bk.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(f), str(bk / f"d{n:03d}_{f.name}"))
        print(f"Đọc lại {len(pick)} đoạn: {', '.join(map(str, pick))}", flush=True)
    todo = [c for c in chunks if not (c["file"].exists() and c["file"].with_suffix(".json").exists())]
    if a.doan and a.bao_gia:
        todo = [chunks[n - 1] for n in pick]
    chars = sum(len(c["text"]) for c in todo)
    ledger = gd / "chi_phi.csv"
    rows = list(csv.DictReader(open(ledger, encoding="utf-8"))) if ledger.exists() else []
    rate = (sum(float(r["credit"]) for r in rows) / max(1, sum(int(r["ky_tu"]) for r in rows))) if rows else 1.2
    est = f"{rate * chars * VND_PER_CREDIT:,.0f}".replace(",", ".")
    print(f"Giọng {voice} · tốc độ {speed} · {len(chunks)} đoạn, còn {len(todo)} đoạn chưa đọc ({chars} ký tự): ước tính ~{est}đ", flush=True)
    if a.bao_gia or (todo and not a.dong_y):
        if not a.bao_gia:
            print("Thêm --dong-y để đọc thật (tốn credit ai33).")
        return 0
    # đoạn đọc xong được lưu ngay vào _phan/ (không bao giờ đọc lại); đoạn lỗi tự thử lại vài vòng, chỉ đoạn lỗi
    total_n, done_n, lan = len(todo), 0, 0
    while todo:
        failed = []
        with ThreadPoolExecutor(max_workers=a.luong if lan == 0 else 1) as ex:
            futs = {ex.submit(tts, c["text"], voice, speed, c["file"], ledger, f"đoạn {chunks.index(c) + 1}", True): c for c in todo}
            for f in as_completed(futs):
                try:
                    f.result()
                    done_n += 1
                except AI33Error as e:
                    failed.append(futs[f])
                    print(f"  ✗ đoạn {chunks.index(futs[f]) + 1}: {str(e)[:200]}", flush=True)
                print(f"TIEN_DO {done_n}/{total_n}", flush=True)
        todo = failed
        if todo:
            lan += 1
            if lan > 3:
                print(f"{len(todo)} đoạn vẫn lỗi: {', '.join(str(chunks.index(c) + 1) for c in todo)}. "
                      "Bấm tạo giọng lại: chỉ các đoạn này được đọc, đoạn đã đọc giữ nguyên.", flush=True)
                return 1
            cho = 30 * 2 ** (lan - 1)
            print(f"Thử lại {len(todo)} đoạn lỗi sau {cho} giây (vòng {lan}/3)…", flush=True)
            time.sleep(cho)
    print("Đang ghép audio và dựng SRT…", flush=True)
    # giải mã từng phần ra PCM rồi tự nối: thời lượng tính theo số mẫu thật (ffprobe đo mp3 dài hơn ~12 ms/phần,
    # cộng dồn 112 phần sẽ làm phụ đề trôi > 1 s)
    SR = 48000
    t, cues, warn, warn_n, pcm = 0.0, [], [], [], bytearray()
    for i, c in enumerate(chunks):
        gap = 0.0 if i == 0 else (GAP_PARA if c["para"] != chunks[i - 1]["para"] else GAP_IN)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(c["file"]), "-ar", str(SR), "-ac", "1", "-f", "s16le", "-"],
                             capture_output=True, check=True).stdout
        d = len(raw) / 2 / SR
        cps = len(c["text"]) / max(d, 0.1)
        times, cover = char_times(c["text"], c["file"].with_suffix(".json"), d)
        tr = json.loads(c["file"].with_suffix(".json").read_text(encoding="utf-8"))
        last = max((w["end"] for s_ in tr for w in s_.get("words", [])), default=d)
        tail_ok = times[len(c["text"].rstrip("。？！?!")) - 1][1] <= last + 0.3 and d - last < 1.5
        if not 3.5 <= cps <= 6.5 or cover < 0.75 or not tail_ok:
            warn.append(f"đoạn {i + 1}: {cps:.1f} ký tự/giây, khớp chữ {cover:.0%}")
            warn_n.append(i + 1)
        t += gap
        pos = 0
        for s in re.findall(r"[^。？！?!]+[。？！?!]*", c["text"]):
            for piece in sub_cues(s.strip()):
                j = c["text"].index(piece, pos)
                pos = j + len(piece)
                cues.append([t + times[j][0], t + times[pos - 1][1], piece])
        t += d
        pcm += b"\x00\x00" * int(round(gap * SR)) + raw
    # nối cue liền nhau trong cùng câu, cue cuối câu kéo thêm 0,25 s nhưng không chồng cue sau
    for k in range(len(cues)):
        nxt = cues[k + 1][0] if k + 1 < len(cues) else t
        cues[k][1] = min(max(cues[k][1] + 0.25, cues[k][0] + 0.3), nxt) if cues[k][2][-1] in "。？！?!" else nxt
    tmpdir = gd / "_tam"
    tmpdir.mkdir(parents=True, exist_ok=True)
    wav_tmp, srt_tmp = tmpdir / "giong.wav", tmpdir / "giong.srt"
    import wave
    with wave.open(str(wav_tmp), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(bytes(pcm))
    total = len(pcm) / 2 / SR
    srt_tmp.write_text("".join(f"{n}\n{ts(a_)} --> {ts(b_)}\n{txt}\n\n" for n, (a_, b_, txt) in enumerate(cues, 1)), encoding="utf-8")
    old = [f for f in ("giong.wav", "giong.srt", "giong.json") if (gd / f).exists()]
    if old:
        bk = gd / "_cu" / dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        bk.mkdir(parents=True)
        for f in old:
            shutil.move(str(gd / f), str(bk / f))
    shutil.move(str(wav_tmp), str(gd / "giong.wav"))
    shutil.move(str(srt_tmp), str(gd / "giong.srt"))
    shutil.rmtree(tmpdir, ignore_errors=True)
    rows = list(csv.DictReader(open(ledger, encoding="utf-8"))) if ledger.exists() else []
    vnd = sum(float(r["vnd"]) for r in rows)
    (gd / "giong.json").write_text(json.dumps({
        "engine": "ai33", "voice": voice, "voice_name": g.get("voice_name") or voice, "speed": speed,
        "duration": round(total, 3), "doan": len(chunks), "cue": len(cues), "vnd": round(vnd), "canh_bao": warn_n,
        "created": dt.datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False, indent=1), encoding="utf-8")
    if total > 25 * 60:
        print(f"CẢNH BÁO: video dài {total / 60:.1f} phút, quá giới hạn 25 phút của xưởng. "
              "Nên cắt kịch bản rồi đọc lại (chỉ đoạn sửa mới tốn tiền).", flush=True)
    print(f"✓ giong.wav {total / 60:.1f} phút · {len(cues)} cue · chi phí ~{vnd:,.0f}đ".replace(",", "."), flush=True)
    if warn:
        print("CẢNH BÁO (có thể đọc sót/lặp, nên nghe lại): " + "; ".join(warn[:20]), flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="lenh", required=True)
    sub.add_parser("kiem")
    p = sub.add_parser("ds-giong")
    p.add_argument("--nha-cung-cap", default="elevenlabs")
    p.add_argument("--tim")
    p.add_argument("--ra", help="file JSON đầu ra (mặc định app/ai33_giong.json)")
    p = sub.add_parser("thu")
    p.add_argument("giong")
    p.add_argument("--cau")
    p.add_argument("--ra", help="file mp3 đầu ra")
    p.add_argument("--toc-do", type=float, default=1.0)
    p.add_argument("--dong-y", action="store_true")
    p = sub.add_parser("doc")
    p.add_argument("video")
    p.add_argument("--giong")
    p.add_argument("--toc-do", type=float)
    p.add_argument("--luong", type=int, default=3)
    p.add_argument("--bao-gia", action="store_true")
    p.add_argument("--dong-y", action="store_true")
    p.add_argument("--doan", help="chỉ đọc lại các đoạn này (số thứ tự trong cảnh báo), vd. 4,29,124")
    a = ap.parse_args()
    try:
        return {"kiem": cmd_kiem, "ds-giong": cmd_ds_giong, "thu": cmd_thu, "doc": cmd_doc}[a.lenh](a)
    except AI33Error as e:
        print(f"LỖI ai33: {e}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
