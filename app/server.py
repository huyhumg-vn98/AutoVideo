"""Xưởng Video — bảng điều khiển chạy trên máy (giai đoạn 1).

Chạy:  nhấp đúp "Mo Xuong Video.command" (hoặc: uv run python app/server.py tại thư mục xưởng)
Mở:    http://127.0.0.1:7880

- Đọc trạng thái từ file thật trong channels/ (không có cơ sở dữ liệu riêng).
- Tạo giọng: đọc 1_kich-ban/script.txt bằng API ai33.pro (tools/giong_ai33.py), WAV + SRT về 2_giong-doc/.
- Dựng: chạy tools/render.py (có resume) và theo dõi tiến độ.
"""
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
sys.path.insert(0, TOOLS)
import xuong  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import phien  # noqa: E402

CHANNELS = xuong.CHANNELS
WEB = os.path.join(ROOT, "app", "web")
# đường dẫn tool trên máy này: tools/quet_may.py ghi vào may.json (máy mới → nhấp đúp "Mo Xuong Video.command")
try:
    MAY = json.load(open(os.path.join(ROOT, "may.json"), encoding="utf-8"))
except (OSError, ValueError):
    MAY = {}
MUSE_APP = MAY.get("muse") or os.path.expanduser("~/MuseVideoParallelStudio")
SAFE = re.compile(r"^[\w\-]+$")

app = FastAPI()
jobs: dict[str, dict] = {}
_lock = threading.Lock()


# ---------------------------------------------------------------- tiện ích
def jload(p, default=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def jsave(p, data):
    tmp = p + ".tmp"
    json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def vdir(kenh: str, ma: str) -> str:
    if not (SAFE.match(kenh) and SAFE.match(ma)):
        raise HTTPException(400, "Tên kênh/video không hợp lệ")
    d = os.path.join(CHANNELS, kenh, "videos", ma)
    if not os.path.exists(os.path.join(d, "status.json")):
        raise HTTPException(404, "Không có video này")
    return d


def cdir(kenh: str) -> str:
    if not SAFE.match(kenh):
        raise HTTPException(400, "Tên kênh không hợp lệ")
    d = os.path.join(CHANNELS, kenh)
    if not os.path.exists(os.path.join(d, "state.json")):
        raise HTTPException(404, "Không có kênh này")
    return d


def rel_to(d, p):
    return p if os.path.isabs(p) else os.path.join(d, p)


def finfo(d, rel):
    p = os.path.join(d, rel)
    if not os.path.exists(p):
        return None
    st = os.stat(p)
    return {"path": rel, "size": st.st_size, "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="minutes")}


def active_job(kenh, ma, kind):
    for j in jobs.values():
        if j["kenh"] == kenh and j["ma"] == ma and j["kind"] == kind and j["status"] in ("queued", "running"):
            return j
    return None


LANES = {"giong": 2, "nang": 1, "anh": 1}   # giọng ai33: 2 bài song song; nặng CPU (dựng, rea-video): 1 việc một lúc; ảnh Muse: 1
KIND_LANE = {"giong": "giong", "dung": "nang", "rea": "nang", "thumb": "anh"}
QUEUE_FILE = os.path.join(ROOT, "app", "hang_doi.json")


def new_job(kind, kenh, ma, label, fn=None, args=(), spec=None):
    """Tạo việc ở trạng thái chờ; bộ lập lịch sẽ chạy khi làn còn chỗ."""
    j = {"id": uuid.uuid4().hex[:10], "kind": kind, "kenh": kenh, "ma": ma, "label": label,
         "status": "queued", "progress": None, "msg": "Đang chờ trong hàng đợi", "log": [], "error": None,
         "created": time.time(), "started": time.time(), "finished": None, "lane": KIND_LANE.get(kind, kind),
         "_run": (fn, args), "spec": spec}
    with _lock:
        jobs[j["id"]] = j
    save_queue()
    return j


SHUTTING_DOWN = False


def save_queue():
    if SHUTTING_DOWN:   # đang tắt: giữ nguyên file hàng đợi để lần sau làm tiếp
        return
    keep = [j["spec"] for j in jobs.values() if j.get("spec") and j["status"] in ("queued", "running")]
    try:
        jsave(QUEUE_FILE, keep)
    except OSError:
        pass


def notify(title, msg):
    """Thông báo góc màn hình macOS (truyền chữ qua argv, không ghép vào script)."""
    try:
        subprocess.Popen(["osascript", "-e", "on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run",
                          title, msg[:200]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def _job_thread(j):
    fn, args = j["_run"]
    try:
        fn(j, *args)
    except Exception as e:  # noqa: BLE001
        j.update(status="error", error=str(e), msg="Lỗi", finished=time.time())
    if j["status"] == "running":   # hàm quên đặt trạng thái
        j.update(status="done", finished=time.time())
    if j["status"] in ("done", "error"):
        notify("Xưởng Video", ("✅ " if j["status"] == "done" else "❌ ") + j["label"] + " — " + (j.get("msg") or ""))
    save_queue()


def scheduler():
    while True:
        try:
            with _lock:
                for lane, cap in LANES.items():
                    running_n = sum(1 for j in jobs.values() if j["lane"] == lane and j["status"] == "running")
                    queued = sorted((j for j in jobs.values() if j["lane"] == lane and j["status"] == "queued"),
                                    key=lambda x: x["created"])
                    for j in queued[:max(0, cap - running_n)]:
                        j.update(status="running", msg="Đang bắt đầu…", started=time.time())
                        threading.Thread(target=_job_thread, args=(j,), daemon=True).start()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1)


def job_log(j, line):
    j["log"].append(line)
    del j["log"][:-300]


def pub(j):
    return {k: v for k, v in j.items() if k not in ("proc", "_run", "spec")}


# ---------------------------------------------------------------- trạng thái video
def video_detail(kenh, ma):
    d = vdir(kenh, ma)
    st, s = xuong.stage_status(d)
    r = {**{"canh": "3_prompt/canh.csv", "clips": "4_clips/video/prompt_muse",
            "audio": "2_giong-doc/giong.wav", "srt": "2_giong-doc/giong.srt"}, **(st.get("render") or {})}
    n_canh = xuong.count_rows(rel_to(d, r["canh"]))
    clips_dir = rel_to(d, r["clips"])
    have = set()
    if os.path.isdir(clips_dir):
        have = {int(f[:3]) for f in os.listdir(clips_dir) if f.endswith(".mp4") and f[:3].isdigit()}
    missing = [i for i in range(1, n_canh + 1) if i not in have]

    def render_info(sfx):
        w = os.path.join(d, "5_dung", "_work" + sfx)
        stt = jload(os.path.join(w, "state.json"), {})
        ok = sum(1 for k, v in stt.items() if k.isdigit() and v.get("ok"))
        bad = [k for k, v in stt.items() if k.isdigit() and not v.get("ok")]
        return {"done": ok, "failed": len(bad)}

    kb_files = sorted(f for f in os.listdir(os.path.join(d, "1_kich-ban")) if not f.startswith(".")) \
        if os.path.isdir(os.path.join(d, "1_kich-ban")) else []
    script = os.path.join(d, "1_kich-ban", "script.txt")
    giong_meta = jload(os.path.join(d, "2_giong-doc", "giong.json"), {})
    dang = os.path.join(d, "6_dang")
    thumbs = []
    if os.path.isdir(os.path.join(dang, "thumb")):
        tdir = os.path.join(dang, "thumb")
        thumbs = sorted(f"thumb/{f}" for f in os.listdir(tdir)
                        if re.search(r"final|thumbnail", f, re.I) and f.lower().endswith((".jpg", ".png", ".webp")))
        # ảnh Muse vẽ: thumb/image/<lô>/NNN.png
        for root, dirs, files in os.walk(os.path.join(tdir, "image")):
            dirs[:] = sorted(x for x in dirs if x != "can_kiem_tra")   # bỏ ảnh nghi vấn/thừa
            thumbs += sorted(os.path.relpath(os.path.join(root, f), dang) for f in files
                             if f.lower().endswith((".jpg", ".png", ".webp")))
    jobs_here = [pub(j) for j in jobs.values() if j["kenh"] == kenh and j["ma"] == ma]
    return {
        "kenh": kenh, "ma": ma, "so": st.get("so"), "tieu_de": st.get("tieu_de"), "ngon_ngu": st.get("ngon_ngu"),
        "dir": d, "ghi_chu": st.get("ghi_chu", []),
        "steps": {
            "kich_ban": {"ok": s["kich_ban"], "files": kb_files,
                         "chars": len(open(script, encoding="utf-8").read()) if os.path.exists(script) else 0},
            "giong": {"ok": s["giong"], "wav": finfo(d, r["audio"]), "srt": finfo(d, r["srt"]),
                      "duration": giong_meta.get("duration"), "voice": giong_meta.get("voice_name"),
                      "canh_bao": giong_meta.get("canh_bao") or [],
                      "srt_lines": sum(1 for _ in open(rel_to(d, r["srt"]), encoding="utf-8-sig")
                                       if _.strip().isdigit()) if os.path.exists(rel_to(d, r["srt"])) else 0},
            "prompt": {"ok": s["prompt"], "canh": n_canh,
                       "files": [f for f in ("prompt.txt", "canh.csv", "prompt_muse.txt") if os.path.exists(os.path.join(d, "3_prompt", f))]},
            "clip": {"ok": s["clip_ok"], "have": len(have), "need": n_canh, "missing": missing[:60],
                     "missing_count": len(missing), "linked": os.path.islink(os.path.join(d, "4_clips")),
                     "muse_prompt": os.path.exists(os.path.join(d, "4_clips", "promt_video", os.path.basename(r["clips"].rstrip("/")) + ".txt"))},
            "dung": {"ok": s["dung"], "final": finfo(d, "5_dung/final.mp4"), "final_sub": finfo(d, "5_dung/final_sub.mp4"),
                     "work": render_info(""), "work_sub": render_info("_sub"),
                     "final_da_xoa": (st.get("don_dep") or {}).get("final_da_xoa") or []},
            "dang": {"ok": s["dang"], "files": [f for f in ("description.txt", "tags.txt") if os.path.exists(os.path.join(dang, f))],
                     "thumbs": thumbs, "thumb_prompts": thumb_prompts(dang),
                     "mo_ta": read_txt(os.path.join(dang, "description.txt")),
                     "the": read_txt(os.path.join(dang, "tags.txt")),
                     "thumb_chon": (st.get("dang") or {}).get("thumb"),
                     "ngay_dang": (st.get("dang") or {}).get("ngay")},
        },
        "jobs": jobs_here,
        "claude": claude_prompts(kenh, ma, st),
        "phien": {b: phien.brief(rs[0], 200) for b in ("kich_ban", "prompt", "dang")
                  for rs in [phien.find(kenh=kenh, ma=ma, buoc=b)] if rs},
        "don_dep": cleanup_candidates(d),
        "tu_dung": st.get("tu_dung") or {"bat": False, "subs": True},
        "am_nen": float((st.get("render") or {}).get("clip_audio_volume") or 0),
        "am_nen_kenh": kenh_am_nen(kenh),
    }


def kenh_am_nen(kenh):
    cfg = jload(os.path.join(CHANNELS, kenh, "xuong.json"), {}) or {}
    return float((cfg.get("dung") or {}).get("clip_audio_volume", 0.2))


def read_txt(p):
    try:
        return open(p, encoding="utf-8").read().strip()
    except OSError:
        return None


def thumb_prompts(dang):
    """Prompt ảnh thumbnail Claude đã viết (6_dang/thumb/promt/*.txt), mỗi khối cách nhau dòng trống."""
    pd = os.path.join(dang, "thumb", "promt")
    out = []
    if os.path.isdir(pd):
        for f in sorted(os.listdir(pd)):
            if f.endswith(".txt") and not f.startswith((".", "~")):
                txt = open(os.path.join(pd, f), encoding="utf-8").read()
                out += [b.strip() for b in re.split(r"\n\s*\n", txt) if b.strip()]
    return out


def claude_prompts(kenh, ma, st):
    base = f"channels/{kenh}/videos/{ma}"
    fmt = f"channels/{kenh}/format-hinh.md"
    return {
        "kich_ban": (f"Dùng skill phan-tich-kenh. Kênh {kenh}, viết kịch bản video {st.get('so')} "
                     f"「{st.get('tieu_de') or ''}」 theo quy tắc kịch bản đã chốt của kênh. "
                     f"Thời lượng video BẮT BUỘC 20–25 phút, không quá 25 phút: theo số ký tự và tốc độ đọc trong "
                     f"state.json → script_rules (target, total_max, tts_chars_per_min); trình dàn ý kèm số phút ước tính. "
                     f"Duyệt dàn ý xong thì viết cả bài trong một lượt, từng phần theo đúng quy tắc, tự soát kỹ rồi trình cả bài. "
                     f"Lưu mọi file vào {base}/1_kich-ban/ (script.txt là toàn bộ lời đọc, không tiêu đề/ghi chú). "
                     f"CHỈ ghi script.txt khi mọi phần đã được người dùng duyệt (khi có file này, xưởng tự đem đi đọc giọng); "
                     f"nếu sau đó sửa kịch bản thì nhắc người dùng bấm Đọc lại."),
        "prompt": (f"/director-skills Kịch bản: {base}/1_kich-ban/script.txt — giọng đọc: {base}/2_giong-doc/giong.wav — "
                   f"phụ đề: {base}/2_giong-doc/giong.srt. Nếu có {fmt} thì đọc để đề xuất style sát đối thủ. "
                   f"Lưu toàn bộ kết quả (prompt.txt, canh.csv, prompt_muse.txt, bible, QC) vào {base}/3_prompt/ "
                   f"thay vì director_projects/."),
        "dang": (f"Dùng skill phan-tich-kenh. Kênh {kenh}, video {st.get('so')}: viết mô tả, thẻ video theo quy tắc đã chốt, "
                 f"lưu description.txt, tags.txt vào {base}/6_dang/. Thumbnail: KHÔNG tự tạo/ghép ảnh; chỉ viết prompt ảnh "
                 f"cho Muse AI theo channels/{kenh}/thumbnail-rules.md (toàn bộ: phong cách, chữ lấy từ kịch bản, điều cấm), lưu {base}/6_dang/thumb/promt/thumb_{st.get('so')}.txt "
                 f"và {base}/6_dang/thumb/prompt_thumb.md. " + ANH),
    }


LAP_KENH = ("Khi lập quy tắc kịch bản: mọi video phải dài 20–25 phút, không quá 25 phút; tính số ký tự theo tốc độ "
            "giọng ai33 của kênh (Naoki ~280–320 ký tự/phút tuỳ mật độ số) và ghi tts_chars_per_min, total_max vào state.json. "
            "Phiên này CHỈ để LẬP KÊNH (phân tích, tên, logo, 10 video, mẫu, quy tắc kịch bản). Khi quy tắc kịch bản đã được "
            "người dùng duyệt và khoá thì DỪNG HẲN: không tạo thư mục video, không thu dữ liệu, không lập dàn ý hay viết kịch bản "
            "video nào trong phiên này. Báo người dùng: phiên lập kênh đã xong, vào kênh ở cột trái, bấm '＋ Video mới' rồi làm "
            "từng video trong trang của video đó. ")


def km_kenh(rec):
    """Kênh mà phiên lập kênh đã tạo ra (đọc channels/<id>/ trong lời Claude), hoặc rec.kenh."""
    if rec.get("kenh"):
        return rec["kenh"]
    for t in rec.get("turns", []):
        for m in re.finditer(r"channels/([A-Za-z0-9][A-Za-z0-9_\-]*)/", t.get("text", "")):
            if os.path.isfile(os.path.join(CHANNELS, m.group(1), "state.json")):
                return m.group(1)
    return None


def lap_kenh_xong(kenh):
    """Đã khoá quy tắc kịch bản (giai đoạn sản xuất) → phiên lập kênh khoá lại."""
    st = jload(os.path.join(CHANNELS, kenh, "state.json"), {}) or {}
    return "DUYỆT" in str((st.get("script_rules") or {}).get("status", "")).upper()


def ph_brief(rec, n=2):
    """brief + thông tin khoá cho phiên lập kênh (kenh_moi / kenh)."""
    b = phien.brief(rec, n)
    if rec.get("buoc") in ("kenh_moi", "kenh"):
        k = km_kenh(rec)
        b["kenh_lap"] = k
        b["khoa"] = bool(k and lap_kenh_xong(k) and rec["status"] != "running")
    return b


GIONG = ("Giọng đọc: xưởng chỉ dùng ai33. Ngay sau khi chốt tên kênh, nhắc người dùng chọn giọng đọc ở trang kênh trên web "
         "(có nghe mẫu và đọc thử); có thể gợi ý 2–3 giọng hợp khán giả nhưng KHÔNG tự lưu. ")
ANH = ("Quy tắc ảnh của xưởng (thay phần tạo ảnh của skill): Claude KHÔNG tự tạo, vẽ, ghép hay chạy công cụ vẽ ảnh "
       "(logo, thumbnail, banner…; kể cả SVG/HTML/Swift/PIL hay Muse). Chỉ viết prompt ảnh (lưu file + in ra cho người dùng chép "
       "sang công cụ vẽ), rồi CHO QUA bước đó: không chờ, không yêu cầu duyệt ảnh trước khi đi tiếp. "
       "Thumbnail: <video>/6_dang/thumb/promt/thumb_<so>.txt; logo: channels/<kenh>/logo/promt/logo.txt. Xem CLAUDE.md.")


# ---------------------------------------------------------------- API: đọc
def logo_moi(c):
    """Ảnh logo mới nhất: ưu tiên logo/chot.* (bản đã chốt), rồi ảnh Muse ở logo/image/, rồi ảnh cũ trong logo/."""
    d = os.path.join(c, "logo")
    if not os.path.isdir(d):
        return None
    exts = (".png", ".jpg", ".jpeg", ".webp")
    for f in os.listdir(d):
        if f.lower().startswith("chot.") and f.lower().endswith(exts):
            return f"logo/{f}"
    found = []
    for root, _, fs in os.walk(os.path.join(d, "image")):
        found += [os.path.join(root, f) for f in fs if f.lower().endswith(exts)]
    if found:
        return "logo/" + os.path.relpath(max(found, key=os.path.getmtime), d)
    return next((f"logo/{f}" for f in sorted(os.listdir(d), reverse=True) if f.lower().endswith(exts)), None)


@app.get("/api/overview")
def overview():
    out = []
    all_ph = phien.find()   # đọc mọi phiên một lần rồi chia theo kênh/video (nhiều kênh vẫn nhẹ)

    def claude_tt(k, v):
        rs = [r for r in all_ph if r.get("kenh") == k and r.get("ma") == v]
        if any(r["status"] == "running" for r in rs):
            return "chay"
        if rs and phien.options(rs[0]):
            return "hoi"
        return None

    for k in sorted(os.listdir(CHANNELS)):
        c = os.path.join(CHANNELS, k)
        if k.startswith(".") or not os.path.isdir(c):
            continue
        state = jload(os.path.join(c, "state.json"))
        if state is None:
            continue
        brand = state.get("brand") or {}
        comp = state.get("competitor") or {}
        vids = []
        existing = {}
        for kk, v, d in xuong.video_dirs(k):
            st, s = xuong.stage_status(d)
            existing[st.get("so")] = v
            vids.append({"ma": v, "so": st.get("so"), "tieu_de": st.get("tieu_de"), "s": s,
                         "busy": any(j["ma"] == v and j["kenh"] == k and j["status"] in ("running", "queued") for j in jobs.values()),
                         "viec": [{"id": j["id"], "kind": j["kind"], "status": j["status"], "msg": j.get("msg"), "progress": j.get("progress")}
                                  for j in jobs.values() if j["ma"] == v and j["kenh"] == k and j["status"] in ("running", "queued")],
                         "tu_dung": (st.get("tu_dung") or {}).get("bat", False),
                         "ngay_dang": (st.get("dang") or {}).get("ngay"), "claude": claude_tt(k, v)})
        plan = [{"so": v.get("no"), "tieu_de": v.get("title"), "co_thu_muc": v.get("no") in existing}
                for v in state.get("videos") or []]
        out.append({"kenh": k, "ten": brand.get("name") or brand.get("chosen_name") or k, "stage": state.get("stage"),
                    "market": state.get("market"), "language": state.get("language"),
                    "doi_thu": {"name": comp.get("name"), "url": comp.get("url"), "key": comp.get("key"),
                                "stats": comp.get("stats")},
                    "format_hinh": os.path.exists(os.path.join(c, "format-hinh.md")),
                    "format_nhap": os.path.exists(os.path.join(c, "format-hinh.nhap.md")),
                    "doi_thu_n": len(doithu_list(c)),
                    "phien": [ph_brief(r, 2) for r in all_ph if r.get("kenh") == k and r.get("ma") is None],
                    "claude": claude_tt(k, None), "tu_dong": kenh_tu_dong(k),
                    "handle": brand.get("handle"), "meaning_vi": brand.get("meaning_vi"),
                    "logo": logo_moi(c),
                    "giong": (jload(os.path.join(c, "xuong.json"), {}) or {}).get("giong"),
                    "videos": vids, "plan": plan})
    return {"channels": out, "jobs": [pub(j) for j in jobs.values()],
            "kenh_moi": [ph_brief(r, 2) for r in all_ph if r.get("buoc") == "kenh_moi"],
            "claude_chay": [r["title"] for r in all_ph if r["status"] == "running"],
            "o_dia": dict(zip(("tong", "dung", "trong"), shutil.disk_usage(ROOT))),
            "hang_doi": sum(1 for j in jobs.values() if j["status"] == "queued")}


@app.get("/api/video/{kenh}/{ma}")
def api_video(kenh: str, ma: str):
    return video_detail(kenh, ma)


@app.get("/api/jobs")
def api_jobs():
    return [pub(j) for j in sorted(jobs.values(), key=lambda x: -x["started"])]


@app.get("/f/{kenh}/{ma}/{rel:path}")
def serve_file(kenh: str, ma: str, rel: str):
    d = vdir(kenh, ma)
    p = os.path.normpath(os.path.join(d, rel))
    if not p.startswith(d + os.sep) or not os.path.isfile(p):
        raise HTTPException(404)
    return FileResponse(p)


@app.get("/c/{kenh}/{rel:path}")
def serve_channel_file(kenh: str, rel: str):
    c = cdir(kenh)
    p = os.path.normpath(os.path.join(c, rel))
    if not p.startswith(c + os.sep) or not os.path.isfile(p):
        raise HTTPException(404)
    return FileResponse(p)


# ---------------------------------------------------------------- API: hành động
class NewVideo(BaseModel):
    so: str
    slug: str = ""   # tên thư mục, không bắt buộc: bỏ trống → "video" (thư mục 03-video)


@app.post("/api/channel/{kenh}/video")
def api_new_video(kenh: str, r: NewVideo):
    cdir(kenh)
    slug = re.sub(r"[^a-z0-9\-]+", "-", r.slug.strip().lower()).strip("-") or "video"
    if not r.so.strip().isdigit():
        raise HTTPException(400, "Số video phải là số")
    p = subprocess.run([sys.executable, "-I", os.path.join(TOOLS, "xuong.py"), "moi", kenh, r.so.strip(), slug],
                       capture_output=True, text=True, cwd=ROOT)
    if p.returncode != 0:
        raise HTTPException(400, (p.stderr or p.stdout).strip())
    return {"ma": f"{int(r.so):02d}-{slug}", "msg": p.stdout.strip()}


class Voice(BaseModel):
    voice: str
    engine: str = "ai33"           # chỉ còn ai33 (API ai33.pro); giọng local vox đã bỏ 2026-12-11
    voice_name: str | None = None
    speed: float | None = None     # chỉ ai33
    style: str | None = None
    seed: int = 7


@app.put("/api/channel/{kenh}/giong")
def api_set_voice(kenh: str, r: Voice):
    c = cdir(kenh)
    r.engine = "ai33"
    p = os.path.join(c, "xuong.json")
    cfg = jload(p, {}) or {}
    cfg["giong"] = r.model_dump()
    jsave(p, cfg)
    return cfg


class Force(BaseModel):
    force: bool = False
    doan: list[int] = []


@app.post("/api/video/{kenh}/{ma}/giong")
def api_tts(kenh: str, ma: str, r: Force):
    return pub(enqueue_tts(kenh, ma, r.force, r.doan))


def enqueue_tts(kenh, ma, force=False, doan=()):
    """Đoạn đã đọc luôn được giữ trong 2_giong-doc/_phan/: chạy lại chỉ đọc đoạn mới/sửa/lỗi, không bao giờ đọc lại cả bài.
    doan = các số đoạn cần đọc lại (vd. đoạn bị cảnh báo)."""
    d = vdir(kenh, ma)
    if active_job(kenh, ma, "giong"):
        raise HTTPException(409, "Đang tạo giọng cho video này")
    script = os.path.join(d, "1_kich-ban", "script.txt")
    if not os.path.exists(script):
        raise HTTPException(400, "Chưa có 1_kich-ban/script.txt")
    text = open(script, encoding="utf-8").read().strip()
    if not text:
        raise HTTPException(400, "script.txt đang trống")
    g = (jload(os.path.join(CHANNELS, kenh, "xuong.json"), {}) or {}).get("giong")
    if not g or not g.get("voice"):
        raise HTTPException(400, "Kênh chưa chọn giọng đọc (chọn ở trang Kênh)")
    if os.path.exists(os.path.join(d, "2_giong-doc", "giong.wav")) and not force:
        raise HTTPException(409, "Đã có giọng đọc. Bấm 'Đọc lại đoạn đã sửa' (chỉ đoạn mới/sửa tốn tiền; bản cũ cất vào 2_giong-doc/_cu/).")
    if g.get("engine", "ai33") != "ai33":
        raise HTTPException(400, "Kênh đang đặt giọng local (đã bỏ). Chọn lại giọng ai33 ở trang Kênh")
    cmd = ["python3", "-I", "-u", os.path.join(TOOLS, "giong_ai33.py"), "doc", d, "--dong-y"]
    if doan:
        cmd += ["--doan", ",".join(str(int(x)) for x in doan)]
    nhan = f"Đọc lại {len(doan)} đoạn · {ma}" if doan else f"Giọng đọc ai33 · {ma}"
    return new_job("giong", kenh, ma, nhan, run_tts_ai33, (cmd, d))


def run_tts_ai33(j, cmd, d):
    """Chạy tools/giong_ai33.py; câu đã đọc được lưu đệm nên dừng rồi chạy lại không tốn thêm."""
    logp = os.path.join(d, "2_giong-doc", "ai33.log")
    os.makedirs(os.path.dirname(logp), exist_ok=True)
    try:
        with open(logp, "a", encoding="utf-8") as lf:
            lf.write(f"\n=== {datetime.now():%F %T}\n")
            p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            j["proc"] = p
            for line in p.stdout:
                line = line.rstrip()
                lf.write(line + "\n"); lf.flush()
                m = re.match(r"TIEN_DO (\d+)/(\d+)", line)
                if m:
                    n, tot = int(m.group(1)), int(m.group(2))
                    j["progress"] = n / tot * 0.95
                    j["msg"] = f"ai33 đã đọc {n}/{tot} đoạn"
                    continue
                job_log(j, line)
                if line.startswith("Đang ghép"):
                    j["msg"] = "Đang ghép audio + SRT…"
            rc = p.wait()
        if j.get("stopped"):
            j.update(status="stopped", msg="Đã dừng (chạy lại sẽ đọc tiếp, câu đã đọc không tốn lại)", finished=time.time())
        elif rc == 0:
            last = next((l for l in reversed(j["log"]) if l.startswith("✓")), "Xong")
            j.update(status="done", progress=1, msg=last.lstrip("✓ "), finished=time.time())
        else:
            j.update(status="error", error="\n".join(j["log"][-6:]), msg="Lỗi", finished=time.time())
    except Exception as e:  # noqa: BLE001
        j.update(status="error", error=str(e), msg="Lỗi", finished=time.time())
    finally:
        j.pop("proc", None)


# ---------------------------------------------------------------- chọn giọng của kênh (danh sách ai33 theo ngôn ngữ)
AI33_DS = os.path.join(ROOT, "app", "ai33_giong")          # mỗi nhà cung cấp 1 file JSON (lấy danh sách: miễn phí)
AI33_NCC = ["elevenlabs", "minimax", "fishaudio", "edge"]
AI33_THU = os.path.join(ROOT, "app", "ai33_thu")
ds_dang_tai = {"chay": False, "loi": None}


def tai_ds_giong():
    ds_dang_tai.update(chay=True, loi=None)
    try:
        for ncc in AI33_NCC:
            p = subprocess.run(["python3", "-I", os.path.join(TOOLS, "giong_ai33.py"), "ds-giong", "--nha-cung-cap", ncc,
                                "--ra", os.path.join(AI33_DS, ncc + ".json")], capture_output=True, text=True, timeout=900)
            if p.returncode != 0:
                ds_dang_tai["loi"] = (p.stderr or p.stdout).strip()[-300:]
    except Exception as e:  # noqa: BLE001
        ds_dang_tai["loi"] = str(e)
    finally:
        ds_dang_tai["chay"] = False


_ds_cache = {}


def ds_ncc(ncc):
    """Danh sách giọng của 1 nhà cung cấp, giữ trong bộ nhớ theo mtime (file elevenlabs ~12 MB)."""
    p = os.path.join(AI33_DS, ncc + ".json")
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return []
    if _ds_cache.get(ncc, (None,))[0] != mt:
        _ds_cache[ncc] = (mt, jload(p, []) or [])
    return _ds_cache[ncc][1]


def ngon_ngu_kenh(kenh):
    """Ngôn ngữ kênh lấy từ hồ sơ phân tích (state.json → language, không có thì suy từ market JP/KR/US).
    Trả về (mã ngôn ngữ, locale ưu tiên) hoặc (None, None) khi kênh chưa chốt thị trường."""
    st = jload(os.path.join(CHANNELS, kenh, "state.json"), {}) or {}
    lang = (st.get("language") or "").strip()
    if not lang:
        lang = {"JP": "ja-JP", "KR": "ko-KR", "US": "en-US"}.get(str(st.get("market") or "").upper(), "")
    if not lang:
        return None, None
    return lang.split("-")[0].lower(), (lang.lower() if "-" in lang else None)


@app.get("/api/channel/{kenh}/giong-chon")
def api_voice_choices(kenh: str, lam_moi: bool = False):
    """Giọng ai33 bản xứ theo ngôn ngữ kênh, kèm link nghe mẫu của nhà cung cấp (không tốn credit)."""
    cdir(kenh)
    lang, loc_uu_tien = ngon_ngu_kenh(kenh)
    have = [n for n in AI33_NCC if os.path.exists(os.path.join(AI33_DS, n + ".json"))]
    if (lam_moi or not have) and not ds_dang_tai["chay"]:
        threading.Thread(target=tai_ds_giong, daemon=True).start()
        ds_dang_tai["chay"] = True
    out = []
    for i, ncc in enumerate(AI33_NCC):
        for v in ds_ncc(ncc):
            vl, loc = str(v.get("language") or "").lower(), str(v.get("locale") or "").lower()
            if lang and not (vl.startswith(lang) or loc.startswith(lang)):
                continue
            nghe = v.get("preview_url") or next((l.get("preview_url") for l in v.get("languages") or []
                                                 if lang and str(l.get("locale") or "").lower().startswith(lang)), None)
            uc = " ".join(v.get("use_cases") or []) + " " + str(v.get("description") or "")
            out.append({"id": v.get("voice_id") or v.get("id"), "ten": v.get("name"), "ncc": ncc,
                        "gioi": (v.get("gender") or "").lower(), "tuoi": v.get("age"), "mo_ta": (v.get("description") or "")[:220],
                        "nghe": nghe, "da_thu": os.path.exists(os.path.join(AI33_THU, f"{kenh}__{re.sub(r'[^A-Za-z0-9_-]+', '_', v.get('voice_id') or '')}.mp3")),
                        "loc": v.get("locale"),
                        # US ưu tiên giọng en-US (không lấy giọng Anh/Úc lên đầu), rồi giọng hợp đọc tài liệu/kể chuyện
                        "_k": (0 if not loc_uu_tien or loc == loc_uu_tien else 1,
                               0 if re.search(r"narrat|document|story|ナレ", uc, re.I) else 1, i)})
    out.sort(key=lambda x: x.pop("_k"))
    cfg = (jload(os.path.join(CHANNELS, kenh, "xuong.json"), {}) or {}).get("giong")
    return {"ngon_ngu": lang, "giong": out, "hien_tai": cfg, "dang_tai": ds_dang_tai["chay"], "loi": ds_dang_tai["loi"]}


class ThuGiong(BaseModel):
    voice: str


def cau_thu(kenh, lang):
    """Câu đọc thử: đoạn đầu kịch bản gần nhất của kênh (để nghe đúng giọng văn), không có thì câu mẫu."""
    vr = os.path.join(CHANNELS, kenh, "videos")
    for v in sorted(os.listdir(vr), reverse=True) if os.path.isdir(vr) else []:
        t = read_txt(os.path.join(vr, v, "1_kich-ban", "script.txt"))
        if t:
            cut = t[:90]
            m = max(cut.rfind("。"), cut.rfind(". "))
            return cut[:m + 1] if m > 20 else cut
    return {"ja": "こんにちは。このチャンネルでは、知られざる歴史の裏側を、わかりやすくお届けします。",
            "ko": "안녕하세요. 이 채널에서는 알려지지 않은 역사의 뒷이야기를 쉽게 전해 드립니다.",
            "en": "Welcome. On this channel, we uncover the untold stories behind history, one chapter at a time."}.get(lang, "Hello.")


@app.post("/api/channel/{kenh}/giong-thu")
def api_voice_try(kenh: str, r: ThuGiong):
    """Đọc thử 1 câu của kênh bằng giọng này (tốn khoảng 100 credit ≈ 20đ; đã đọc thì dùng lại, không tốn nữa)."""
    cdir(kenh)
    name = f"{kenh}__{re.sub(r'[^A-Za-z0-9_-]+', '_', r.voice)}.mp3"
    out = os.path.join(AI33_THU, name)
    if not os.path.exists(out):
        p = subprocess.run(["python3", "-I", os.path.join(TOOLS, "giong_ai33.py"), "thu", r.voice, "--cau", cau_thu(kenh, ngon_ngu_kenh(kenh)[0]),
                            "--ra", out, "--dong-y"], capture_output=True, text=True, timeout=180)
        if p.returncode != 0 or not os.path.exists(out):
            raise HTTPException(502, "Đọc thử lỗi: " + (p.stderr or p.stdout).strip()[-200:])
    return {"url": f"/api/ai33/thu/{name}"}


@app.get("/api/ai33/thu/{name}")
def api_voice_try_file(name: str):
    p = os.path.join(AI33_THU, os.path.basename(name))
    if not os.path.isfile(p):
        raise HTTPException(404)
    return FileResponse(p, media_type="audio/mpeg")


@app.get("/api/ai33/giong")
def api_ai33_voices():
    """Danh sách giọng ai33 đã lưu bởi `tools/giong_ai33.py ds-giong` (không gọi API)."""
    return jload(os.path.join(ROOT, "app", "ai33_giong.json"), []) or []


@app.post("/api/video/{kenh}/{ma}/gui-muse")
def api_gui_muse(kenh: str, ma: str, r: Force):
    d = vdir(kenh, ma)
    args = [sys.executable, "-I", os.path.join(TOOLS, "xuong.py"), "gui-muse", d] + (["--ghi-de"] if r.force else [])
    p = subprocess.run(args, capture_output=True, text=True, cwd=ROOT)
    if p.returncode != 0:
        raise HTTPException(400, (p.stderr or p.stdout).strip())
    return {"msg": p.stdout.strip()}


@app.post("/api/video/{kenh}/{ma}/dung")
def api_render(kenh: str, ma: str):
    return pub(enqueue_render(kenh, ma))


def video_subs(d):
    """Lựa chọn phụ đề của video (status.json → tu_dung.subs); không chọn = có phụ đề."""
    return (jload(os.path.join(d, "status.json"), {}).get("tu_dung") or {}).get("subs", True) is not False


def enqueue_render(kenh, ma, subs=None):
    d = vdir(kenh, ma)
    if subs is None:
        subs = video_subs(d)
    if active_job(kenh, ma, "dung"):
        raise HTTPException(409, "Đang dựng video này")
    det = video_detail(kenh, ma)["steps"]
    if not det["clip"]["ok"]:
        raise HTTPException(400, f"Chưa đủ clip ({det['clip']['have']}/{det['clip']['need']})")
    if not det["giong"]["ok"]:
        raise HTTPException(400, "Chưa có giọng đọc")
    cmd = ["python3", "-I", "-u", os.path.join(TOOLS, "render.py"), d] + (["--subs"] if subs else [])
    return new_job("dung", kenh, ma, f"Dựng {'có' if subs else 'không'} phụ đề · {ma}", run_render, (cmd, d, subs),
                   spec={"kind": "dung", "kenh": kenh, "ma": ma, "subs": subs})


def run_render(j, cmd, d, subs):
    os.makedirs(os.path.join(d, "5_dung"), exist_ok=True)
    logp = os.path.join(d, "5_dung", f"render{'_sub' if subs else ''}.log")
    try:
        with open(logp, "a", encoding="utf-8") as lf:
            lf.write(f"\n=== {datetime.now():%F %T} {' '.join(cmd[3:])}\n")
            p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            j["proc"] = p
            todo = None
            for line in p.stdout:
                line = line.rstrip()
                lf.write(line + "\n"); lf.flush()
                job_log(j, line)
                m = re.search(r"cần làm: (\d+)", line)
                if m:
                    todo = int(m.group(1))
                m = re.match(r"\[(\d+)/(\d+)\]", line)
                if m:
                    n, t = int(m.group(1)), int(m.group(2))
                    j["progress"] = n / t * 0.95
                    j["msg"] = f"Cảnh {n}/{t}"
                elif line.startswith("Vẽ "):
                    j["msg"] = "Đang vẽ ảnh phụ đề…"
                elif todo == 0 and "Tổng cảnh" in line:
                    j["msg"] = "Các cảnh đã xong, đang ghép…"
            rc = p.wait()
        if j.get("stopped"):
            j.update(status="stopped", msg="Đã dừng (chạy lại sẽ làm tiếp)", finished=time.time())
        elif rc == 0:
            last = next((l for l in reversed(j["log"]) if "lệch" in l), "")
            j.update(status="done", progress=1, msg="Xong " + last.strip(), finished=time.time())
        else:
            j.update(status="error", error="\n".join(j["log"][-8:]), msg="Lỗi", finished=time.time())
    except Exception as e:  # noqa: BLE001
        j.update(status="error", error=str(e), msg="Lỗi", finished=time.time())
    finally:
        j.pop("proc", None)


@app.post("/api/jobs/{jid}/dung-lai")
def api_stop(jid: str):
    j = jobs.get(jid)
    if j and j["status"] == "queued":
        j.update(status="cancelled", msg="Đã huỷ khỏi hàng đợi", finished=time.time())
        save_queue()
        return {"ok": True}
    if not j or j["status"] != "running":
        raise HTTPException(404)
    if "proc" not in j:
        raise HTTPException(400, "Việc này không dừng giữa chừng được")
    j["stopped"] = True
    j["proc"].terminate()
    return {"ok": True}


MUSE_PY = MAY.get("muse_python") or os.path.expanduser("~/.local/share/MuseMediaSharedRuntime/venv/bin/python")


class VeThumb(BaseModel):
    thu: bool = False      # True: chỉ vẽ 1 ảnh (chạy thử)


@app.post("/api/video/{kenh}/{ma}/ve-thumb")
def api_ve_thumb(kenh: str, ma: str, r: VeThumb | None = None):
    """Vẽ thumbnail bằng phần lõi Muse (tools/muse_anh.py), tự chọn 1 tài khoản Muse rảnh."""
    r = r or VeThumb()
    d = vdir(kenh, ma)
    tdir = os.path.join(d, "6_dang", "thumb")
    so = jload(os.path.join(d, "status.json"), {}).get("so")
    txts = sorted(f[:-4] for f in os.listdir(os.path.join(tdir, "promt"))
                  if f.endswith(".txt") and not f.startswith((".", "~"))) if os.path.isdir(os.path.join(tdir, "promt")) else []
    if not txts:
        raise HTTPException(400, "Chưa có prompt thumbnail (6_dang/thumb/promt/thumb_<so>.txt)")
    txt = f"thumb_{so}" if f"thumb_{so}" in txts else txts[0]
    if not os.path.exists(MUSE_PY):
        raise HTTPException(400, f"Chưa cài Muse: nhấp đúp cai_dat.command trong {MUSE_APP}")
    if active_job(kenh, ma, "thumb"):
        raise HTTPException(409, "Đang vẽ thumbnail cho video này")
    cmd = [MUSE_PY, "-u", os.path.join(TOOLS, "muse_anh.py"), tdir, "--txt", txt] + (["--thu"] if r.thu else [])
    return pub(new_job("thumb", kenh, ma, f"Vẽ thumbnail{' (thử 1 ảnh)' if r.thu else ''} · {ma}",
                       run_ve_thumb, (cmd, tdir)))


def run_ve_thumb(j, cmd, tdir):
    logp = os.path.join(tdir, "ve_thumb.log")
    try:
        with open(logp, "a", encoding="utf-8") as lf:
            lf.write(f"\n=== {datetime.now():%F %T} {' '.join(cmd[3:])}\n")
            p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            j["proc"] = p
            for line in p.stdout:
                line = line.rstrip()
                lf.write(line + "\n"); lf.flush()
                job_log(j, line)
                if line.startswith("Tài khoản:"):
                    j["msg"] = line
                elif re.match(r"\s*\[\d+\] ", line):
                    j["msg"] = line.strip()
                elif line.startswith(("KẾT QUẢ", "LỖI", "Không có tài khoản", "Đang có một lượt")):
                    j["msg"] = line
            rc = p.wait()
        if j.get("stopped"):
            j.update(status="stopped", msg="Đã dừng (chạy lại sẽ vẽ tiếp ảnh còn thiếu)", finished=time.time())
        elif rc == 0:
            j.update(status="done", progress=1, finished=time.time())
        else:
            j.update(status="error", error="\n".join(j["log"][-8:]), msg="Lỗi", finished=time.time())
    except Exception as e:  # noqa: BLE001
        j.update(status="error", error=str(e), msg="Lỗi", finished=time.time())
    finally:
        j.pop("proc", None)


@app.post("/api/video/{kenh}/{ma}/dang")
def api_publish(kenh: str, ma: str):
    d = vdir(kenh, ma)
    p = os.path.join(d, "status.json")
    st = jload(p, {})
    b = st.setdefault("buoc", {})
    b["dang"] = "chua" if b.get("dang") == "xong" else "xong"
    st.setdefault("dang", {})["ngay"] = datetime.now().strftime("%Y-%m-%d") if b["dang"] == "xong" else None
    jsave(p, st)
    return {"dang": b["dang"]}


class Open(BaseModel):
    sub: str = ""
    chon: bool = False     # True: mở Finder và chọn sẵn file (để kéo thả lên YouTube)


class ThumbChon(BaseModel):
    path: str | None       # đường dẫn tương đối trong 6_dang/, None = bỏ chọn


@app.post("/api/video/{kenh}/{ma}/thumb-chon")
def api_thumb_chon(kenh: str, ma: str, r: ThumbChon):
    d = vdir(kenh, ma)
    if r.path:
        f = os.path.normpath(os.path.join(d, "6_dang", r.path))
        if not f.startswith(os.path.join(d, "6_dang") + os.sep) or not os.path.isfile(f):
            raise HTTPException(400, "Không thấy ảnh")
    p = os.path.join(d, "status.json")
    st = jload(p, {})
    st.setdefault("dang", {})["thumb"] = r.path
    jsave(p, st)
    return {"ok": True}


@app.post("/api/video/{kenh}/{ma}/mo")
def api_open(kenh: str, ma: str, r: Open):
    d = vdir(kenh, ma)
    p = os.path.normpath(os.path.join(d, r.sub))
    if not (p == d or p.startswith(d + os.sep)):
        raise HTTPException(400)
    if r.chon:
        if not os.path.isfile(p):
            raise HTTPException(404, "Chưa có file này")
        subprocess.run(["open", "-R", p])
        return {"ok": True}
    if not os.path.exists(p):
        os.makedirs(p, exist_ok=True)
    subprocess.run(["open", p])
    return {"ok": True}


MUSE_SETTINGS = os.path.expanduser("~/Library/Application Support/MuseVideoParallelStudio/settings.json")


class OpenApp(BaseModel):
    kenh: str | None = None
    ma: str | None = None
    loai: str = "clip"     # clip → <video>/4_clips · thumb → <video>/6_dang/thumb · logo → channels/<kenh>/logo


@app.post("/api/mo-app/{name}")
def api_open_app(name: str, r: OpenApp | None = None):
    r = r or OpenApp()
    if name != "muse":
        raise HTTPException(404)
    py = MUSE_PY
    if not os.path.exists(py):
        raise HTTPException(400, f"Chưa cài Muse: nhấp đúp cai_dat.command trong {MUSE_APP}")
    target = None
    if r.kenh and r.loai == "logo":
        target = os.path.join(cdir(r.kenh), "logo")
    elif r.kenh and r.ma:
        target = os.path.join(vdir(r.kenh, r.ma), {"thumb": "6_dang/thumb"}.get(r.loai, "4_clips"))
    if target:
        os.makedirs(os.path.join(target, "promt" if r.loai in ("thumb", "logo") else "promt_video"), exist_ok=True)
    running = subprocess.run(["pgrep", "-f", "MuseVideoParallelStudio|Python main.py"], capture_output=True).returncode == 0
    set_dir = False
    if target and not running:
        # Muse đọc thư mục dự án lúc khởi động → đặt trước khi mở (có sao lưu một lần)
        cfg = jload(MUSE_SETTINGS, None)
        if isinstance(cfg, dict):
            if not os.path.exists(MUSE_SETTINGS + ".bak_xuong"):
                shutil.copy2(MUSE_SETTINGS, MUSE_SETTINGS + ".bak_xuong")
            cfg["source_root"] = target
            json.dump(cfg, open(MUSE_SETTINGS, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            set_dir = True
    if not running:
        log = open(os.path.expanduser("~/.local/share/MuseVideoParallelStudio/logs/xuong_launch.log"), "a")
        subprocess.Popen([py, "main.py"], cwd=MUSE_APP, stdout=log, stderr=log, start_new_session=True)
    msg = (f"Đã mở Muse với thư mục dự án {target}" if set_dir else
           f"Muse đang mở sẵn: trong Muse chọn thư mục dự án {target}" if target and running else "Đã mở Muse")
    if r.loai in ("thumb", "logo"):
        msg += (" · lưu ý: Muse Studio chỉ làm video; thumbnail hãy bấm nút «Vẽ thumbnail» trên web"
                if r.loai == "thumb" else " · lưu ý: Muse Studio chỉ làm video, chưa vẽ ảnh logo tự động được")
    return {"ok": True, "msg": msg, "thu_muc": target, "da_dat": set_dir}


# ================================================================ GIAI ĐOẠN 2
# ---------------------------------------------------------------- phiên Claude
class Msg(BaseModel):
    text: str


@app.get("/api/phien")
def api_phien_list(kenh: str | None = None, ma: str | None = None, buoc: str | None = None):
    kw = {k: v for k, v in (("kenh", kenh), ("ma", ma), ("buoc", buoc)) if v is not None}
    return [phien.brief(r, 3) for r in phien.find(**kw)]


@app.get("/api/phien/{pid}")
def api_phien(pid: str):
    try:
        r = phien.load(pid)
    except ValueError:
        raise HTTPException(400)
    if not r:
        raise HTTPException(404)
    return ph_brief(r, 200)


@app.post("/api/phien/{pid}/gui")
def api_phien_send(pid: str, m: Msg):
    if not m.text.strip():
        raise HTTPException(400, "Chưa nhập nội dung")
    try:
        r = phien.load(pid)
    except ValueError:
        raise HTTPException(400)
    if r and ph_brief(r).get("khoa"):
        raise HTTPException(409, "Kênh đã lập xong, phiên này đã khoá. Làm video trong trang video của kênh (cột trái).")
    try:
        phien.send(pid, m.text.strip())
    except (ValueError, RuntimeError) as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.post("/api/phien/{pid}/dung")
def api_phien_stop(pid: str):
    return {"ok": phien.stop(pid)}


class NewSession(BaseModel):
    moi: bool = False   # True = bỏ phiên cũ, mở phiên mới


@app.post("/api/video/{kenh}/{ma}/claude/{buoc}")
def api_video_claude(kenh: str, ma: str, buoc: str, r: NewSession):
    vdir(kenh, ma)
    prompts = claude_prompts(kenh, ma, jload(os.path.join(CHANNELS, kenh, "videos", ma, "status.json"), {}))
    if buoc not in prompts:
        raise HTTPException(400, "Bước không có phiên Claude")
    old = phien.find(kenh=kenh, ma=ma, buoc=buoc)
    if old and not r.moi:
        return phien.brief(old[0])
    rec = phien.create({"kich_ban": "Kịch bản", "prompt": "Prompt", "dang": "SEO + thumbnail"}[buoc] + f" · {ma}",
                       prompts[buoc], kenh=kenh, ma=ma, buoc=buoc)
    return phien.brief(rec)


class TuDong(BaseModel):
    giong: bool | None = None
    prompt: bool | None = None
    dang: bool | None = None


@app.post("/api/channel/{kenh}/tu-dong")
def api_tu_dong(kenh: str, r: TuDong):
    p = os.path.join(cdir(kenh), "xuong.json")
    cfg = jload(p, {}) or {}
    td = {**TU_DONG_MAC_DINH, **(cfg.get("tu_dong") or {})}
    for k2 in TU_DONG_MAC_DINH:
        if getattr(r, k2) is not None:
            td[k2] = getattr(r, k2)
    cfg["tu_dong"] = td
    jsave(p, cfg)
    return td


@app.post("/api/channel/{kenh}/ho-so")
def api_ho_so(kenh: str):
    """Tạo lại channels/<kenh>/ho-so-kenh.html từ dữ liệu mới nhất rồi mở bằng trình duyệt."""
    cdir(kenh)
    r = subprocess.run(["python3", "-I", os.path.join(TOOLS, "ho_so_kenh.py"), kenh, "--mo"], capture_output=True, text=True)
    if r.returncode != 0:
        raise HTTPException(500, (r.stderr or r.stdout).strip()[-300:])
    return {"ok": True, "path": r.stdout.strip()}


class NewChannel(BaseModel):
    url: str
    ghi_chu: str = ""


@app.post("/api/kenh-moi")
def api_new_channel(r: NewChannel):
    url = r.url.strip()
    if not re.match(r"^https?://(www\.|m\.)?youtube\.com/|^https?://youtu\.be/|^@", url):
        raise HTTPException(400, "Cần link kênh YouTube (https://www.youtube.com/@...) hoặc @handle")
    msg = (f"Dùng skill phan-tich-kenh. Đây là kênh đối thủ: {url}. "
           + (f"Ghi chú của tôi: {r.ghi_chu.strip()}. " if r.ghi_chu.strip() else "")
           + "Khi lập kênh mới, lưu hồ sơ vào channels/<channel-id>/state.json của xưởng (xem CLAUDE.md). "
           "Ở bước phân tích, liệt kê rõ 2–3 video nổi trội nhất kèm link để tôi chạy rea-video. " + LAP_KENH + GIONG + ANH)
    rec = phien.create(f"Kênh mới · {url[:60]}", msg, kenh=None, ma=None, buoc="kenh_moi")
    return phien.brief(rec)


@app.post("/api/channel/{kenh}/claude")
def api_channel_claude(kenh: str, r: NewSession):
    """Phiên chung của kênh: tiếp tục các bước lập kênh (tên, thẻ, logo, 10 video, mẫu, quy tắc)."""
    cdir(kenh)
    old = phien.find(kenh=kenh, ma=None, buoc="kenh")
    if old and not r.moi:
        return phien.brief(old[0])
    rec = phien.create(f"Kênh · {kenh}", f"Dùng skill phan-tich-kenh. Tiếp tục kênh {kenh} (hồ sơ channels/{kenh}/state.json) "
                       "từ giai đoạn hiện tại. Tóm tắt ngắn đang ở đâu và việc tiếp theo. " + LAP_KENH + GIONG + ANH, kenh=kenh, ma=None, buoc="kenh")
    return phien.brief(rec)


# ---------------------------------------------------------------- mổ xẻ đối thủ (rea-video)
REA = os.path.join(TOOLS, "rea")


def doithu_list(c):
    d = os.path.join(c, "doi-thu")
    out = []
    if not os.path.isdir(d):
        return out
    for vid in sorted(os.listdir(d)):
        vd = os.path.join(d, vid)
        if not os.path.isdir(vd):
            continue
        info = jload(os.path.join(vd, "video.info.json"), {}) or {}
        rea = os.path.join(vd, "rea")
        ans = jload(os.path.join(rea, "review_answers.json"), {}) or {}
        reviewed = sum(1 for s in ans.get("shots", []) if s.get("label_probs"))
        out.append({"id": vid, "title": info.get("title"), "url": info.get("webpage_url"),
                    "duration": info.get("duration"), "views": info.get("view_count"),
                    "phan_tich": os.path.exists(os.path.join(rea, "breakdown.json")),
                    "co_review": os.path.exists(os.path.join(rea, "review_tasks.json")),
                    "da_soat": reviewed, "tong_canh": len(ans.get("shots", [])),
                    "storyboard": f"doi-thu/{vid}/rea/storyboard.jpg" if os.path.exists(os.path.join(rea, "storyboard.jpg")) else None,
                    "report": f"doi-thu/{vid}/rea/report.html" if os.path.exists(os.path.join(rea, "report.html")) else None})
    return out


class DoiThu(BaseModel):
    urls: list[str]
    ocr: str = "ja"
    tu_soat: bool = True


@app.post("/api/channel/{kenh}/doi-thu")
def api_doithu(kenh: str, r: DoiThu):
    c = cdir(kenh)
    urls = [u.strip() for u in r.urls if u.strip()]
    if not urls or len(urls) > 5:
        raise HTTPException(400, "Nhập 1–5 link video")
    for u in urls:
        if not re.match(r"^https?://(www\.|m\.)?(youtube\.com/(watch\?v=|shorts/)|youtu\.be/)[\w\-]+", u):
            raise HTTPException(400, f"Không phải link video YouTube: {u}")
    if r.ocr not in ("", "ja", "ko", "zh"):
        raise HTTPException(400, "OCR chỉ hỗ trợ ja/ko/zh hoặc tắt")
    return pub(enqueue_rea(kenh, urls, r.ocr, r.tu_soat))


def enqueue_rea(kenh, urls, ocr, tu_soat):
    c = cdir(kenh)
    if any(j["kenh"] == kenh and j["kind"] == "rea" and j["status"] in ("queued", "running") for j in jobs.values()):
        raise HTTPException(409, "Đang mổ xẻ video cho kênh này")
    return new_job("rea", kenh, None, f"Mổ xẻ {len(urls)} video đối thủ · {kenh}", run_rea, (c, kenh, urls, ocr, tu_soat),
                   spec={"kind": "rea", "kenh": kenh, "urls": urls, "ocr": ocr, "tu_soat": tu_soat})


def _stream(j, cmd, cwd=ROOT, msg_prefix=""):
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    j["proc"] = p
    last = ""
    for line in p.stdout:
        line = line.rstrip()
        if not line:
            continue
        job_log(j, line)
        last = line
        j["msg"] = (msg_prefix + line)[:160]
    rc = p.wait()
    j.pop("proc", None)
    if j.get("stopped"):
        raise RuntimeError("Đã dừng")
    if rc != 0:
        raise RuntimeError(f"Lệnh lỗi ({rc}): {last}")


def run_rea(j, c, kenh, urls, ocr, tu_soat):
    done_dirs = []
    try:
        for i, url in enumerate(urls, 1):
            pre = f"[{i}/{len(urls)}] "
            j["progress"] = (i - 1) / len(urls)
            tpl = os.path.join(c, "doi-thu", "%(id)s", "video.%(ext)s")
            j["msg"] = pre + "Đang tải video…"
            p = subprocess.run(["uvx", "yt-dlp", "-f", "bv*[ext=mp4]+ba[ext=m4a]/b", "--merge-output-format", "mp4",
                                "--write-info-json", "--no-playlist", "-o", tpl, "--print", "after_move:filepath", url],
                               capture_output=True, text=True, cwd=ROOT)
            if p.returncode != 0:
                raise RuntimeError("Tải video lỗi: " + p.stderr.strip()[-400:])
            fp = p.stdout.strip().splitlines()[-1]
            vd = os.path.dirname(fp)
            job_log(j, f"Đã tải {fp}")
            rea = os.path.join(vd, "rea")
            if not os.path.exists(os.path.join(rea, "breakdown.json")):
                cmd = [REA, "decompose", fp, "-o", rea, "--lang", "en", "--no-vlm"] + (["--ocr-lang", ocr] if ocr else ["--no-ocr"])
                _stream(j, cmd, msg_prefix=pre)
            if not os.path.exists(os.path.join(rea, "review_tasks.json")):
                _stream(j, [REA, "review", rea], msg_prefix=pre)
            done_dirs.append(os.path.relpath(rea, ROOT))
        j.update(status="done", progress=1, msg=f"Xong {len(done_dirs)} video", finished=time.time())
        if tu_soat:
            start_rea_review(kenh, done_dirs)
            job_log(j, "Đã mở phiên Claude soát kết quả")
    except Exception as e:  # noqa: BLE001
        j.update(status="stopped" if j.get("stopped") else "error", error=str(e), msg="Lỗi" if not j.get("stopped") else "Đã dừng",
                 finished=time.time())


def start_rea_review(kenh, dirs):
    lst = "\n".join(f"- {d}" for d in dirs)
    msg = f"""Soát kết quả rea-video của kênh {kenh} theo MỨC CHUẨN (CLAUDE.md, mục rea-video). Thư mục:
{lst}

Với mỗi thư mục:
1. Đọc review_tasks.json (chỉ cần instructions một lần, và shots: id, start, end, priority, tool.label/confidence, images). Xem storyboard.jpg.
2. Xem sheet của MỌI cảnh priority=high và ~20% số cảnh còn lại chọn ngẫu nhiên. Chỉ chạy zoom_cmd khi thật sự không chắc.
3. Ghi review_answers.json, mỗi cảnh đã xem CHỈ điền: label_probs, image_source, evidence (1–2 ý ngắn, tiếng Anh), description (1 câu).
   KHÔNG điền replication, aspects, performance, packaging, cast. Cảnh chưa xem để label_probs = {{}}. Top-level story: chỉ summary + hook ngắn.
4. Nếu trong phần ngẫu nhiên có ≥30% cảnh bạn kết luận khác tool → soát thêm toàn bộ cảnh còn lại của video đó và nói rõ.
5. Chạy: tools/rea apply-review <thư mục> --by claude

Sau cùng (đường dẫn tính từ channels/{kenh}/):
- Ghi channels/{kenh}/doi-thu/can-xem.json = [{{"video": "<id>", "shot": "shot_012", "time": "12.3-15.0", "anh": "doi-thu/<id>/rea/<đường dẫn ảnh sheet>", "ly_do": "..."}}] cho các cảnh bạn KHÔNG chắc (tối đa 12).
- Ghi channels/{kenh}/format-hinh.nhap.md (≤ 1 trang, tiếng Việt): tỉ lệ kiểu hình theo thời lượng (AI/quay thật/ảnh tư liệu/đồ họa…), nhịp cắt (TB, min–max), âm thanh (giọng, nhạc nền, SFX), phụ đề (vị trí, kiểu), cách mở đầu và kết thúc, điều nên tránh, và gợi ý style cho director-skills.
Kết thúc bằng tóm tắt 3–5 dòng, nói rõ số cảnh đã soát/tổng, rồi đề nghị tôi xem các cảnh trong can-xem.json và bấm Chốt."""
    return phien.create(f"Claude soát rea-video · {kenh}", msg, kenh=kenh, ma=None, buoc="rea_soat")


@app.post("/api/channel/{kenh}/doi-thu/soat")
def api_rea_review(kenh: str):
    c = cdir(kenh)
    dirs = [os.path.relpath(os.path.join(c, "doi-thu", v["id"], "rea"), ROOT) for v in doithu_list(c) if v["co_review"]]
    if not dirs:
        raise HTTPException(400, "Chưa có video nào đã phân tích xong")
    return phien.brief(start_rea_review(kenh, dirs))


@app.get("/api/channel/{kenh}/format-hinh")
def api_format(kenh: str):
    c = cdir(kenh)
    rd = lambda f: open(os.path.join(c, f), encoding="utf-8").read() if os.path.exists(os.path.join(c, f)) else None
    can_xem = jload(os.path.join(c, "doi-thu", "can-xem.json"), []) or []
    return {"nhap": rd("format-hinh.nhap.md"), "chot": rd("format-hinh.md"), "can_xem": can_xem,
            "doi_thu": doithu_list(c)}


@app.post("/api/channel/{kenh}/format-hinh/chot")
def api_format_lock(kenh: str):
    c = cdir(kenh)
    nhap = os.path.join(c, "format-hinh.nhap.md")
    if not os.path.exists(nhap):
        raise HTTPException(400, "Chưa có bản nháp format-hinh.nhap.md")
    chot = os.path.join(c, "format-hinh.md")
    if os.path.exists(chot):
        os.makedirs(os.path.join(c, "doi-thu", "_format_cu"), exist_ok=True)
        shutil.move(chot, os.path.join(c, "doi-thu", "_format_cu", f"format-hinh_{datetime.now():%Y%m%d_%H%M%S}.md"))
    shutil.move(nhap, chot)
    return {"ok": True}


# ---------------------------------------------------------------- dọn ổ đĩa
def dir_size(p):
    if os.path.isfile(p):
        return os.path.getsize(p)
    total = 0
    for root, _, files in os.walk(p):
        for f in files:
            fp = os.path.join(root, f)
            if not os.path.islink(fp):
                total += os.path.getsize(fp)
    return total


def final_check(d, name):
    """Kiểm tra kỹ trước khi cho xoá video cuối: video đã đánh dấu Đã đăng, đúng tên file, là file thật
    (không phải liên kết) nằm ngay trong 5_dung của chính video này, có dung lượng. Trả về (được xoá, lý do)."""
    st = jload(os.path.join(d, "status.json"), {}) or {}
    if (st.get("buoc") or {}).get("dang") != "xong":
        return False, "Video chưa đánh dấu Đã đăng"
    if name not in ("final_sub.mp4", "final.mp4"):
        return False, "Không phải file video cuối"
    p = os.path.join(d, "5_dung", name)
    if os.path.islink(p) or os.path.islink(os.path.join(d, "5_dung")):
        return False, "Là liên kết, không xoá"
    if not os.path.isfile(p):
        return False, "Không có file"
    if os.path.dirname(os.path.realpath(p)) != os.path.realpath(os.path.join(d, "5_dung")):
        return False, "File nằm ngoài thư mục của video này"
    if os.path.getsize(p) <= 0:
        return False, "File rỗng"
    ngay = (st.get("dang") or {}).get("ngay")
    return True, f"Đã đăng{(' ngày ' + ngay) if ngay else ''}. Xoá rồi muốn có lại phải dựng lại"


def cleanup_candidates(d):
    final = os.path.exists(os.path.join(d, "5_dung", "final_sub.mp4")) or os.path.exists(os.path.join(d, "5_dung", "final.mp4"))
    st0 = jload(os.path.join(d, "status.json"), {}) or {}
    final = final or bool((st0.get("don_dep") or {}).get("final_da_xoa"))
    linked = os.path.islink(os.path.join(d, "4_clips"))
    out = []
    for name in ("final_sub.mp4", "final.mp4"):
        p = os.path.join(d, "5_dung", name)
        if os.path.lexists(p):
            ok, why = final_check(d, name)
            out.append({"key": "final:" + name, "path": "5_dung/" + name, "label": f"Video cuối ({name})",
                        "size": os.path.getsize(p) if os.path.isfile(p) else 0, "allowed": ok, "why": why,
                        "final": True})
    for key, rel, label in (("work", "5_dung/_work", "Cảnh dựng tạm (không phụ đề)"),
                            ("work_sub", "5_dung/_work_sub", "Cảnh dựng tạm (có phụ đề)"),
                            ("giong_cu", "2_giong-doc/_cu", "Các bản giọng đọc cũ"),
                            ("clips", "4_clips/video", "Clip Muse gốc")):
        p = os.path.join(d, rel)
        if not os.path.exists(p):
            continue
        ok, why = True, ""
        if key == "clips" and linked:
            ok, why = False, "4_clips là liên kết tới dự án Muse cũ, dọn ở chỗ gốc"
        elif key == "clips" and not final:
            ok, why = False, "Chưa có video cuối, còn cần clip"
        elif key.startswith("work") and not final:
            why = "Chưa có video cuối: xoá thì lần dựng sau phải làm lại từ đầu"
        out.append({"key": key, "path": rel, "label": label, "size": dir_size(p), "allowed": ok, "why": why})
    return out


@app.get("/api/video/{kenh}/{ma}/don-dep")
def api_cleanup_list(kenh: str, ma: str):
    return cleanup_candidates(vdir(kenh, ma))


class Cleanup(BaseModel):
    keys: list[str]


@app.post("/api/video/{kenh}/{ma}/don-dep")
def api_cleanup(kenh: str, ma: str, r: Cleanup):
    d = vdir(kenh, ma)
    if any(j["kenh"] == kenh and j["ma"] == ma and j["status"] == "running" for j in jobs.values()):
        raise HTTPException(409, "Video đang có việc chạy")
    cand = {c["key"]: c for c in cleanup_candidates(d)}
    trash = os.path.join(os.path.expanduser("~/.Trash"), f"Xuong_{kenh}_{ma}_{datetime.now():%Y%m%d_%H%M%S}")
    moved, freed, xoa_final = [], 0, []
    for k in r.keys:
        c = cand.get(k)
        if not c or not c["allowed"]:
            continue
        if c.get("final"):
            name = k.split(":", 1)[1]
            ok, why = final_check(d, name)          # kiểm tra lại ngay trước khi chuyển
            if not ok or os.path.getsize(os.path.join(d, "5_dung", name)) != c["size"]:
                continue
            xoa_final.append({"file": "5_dung/" + name, "size": c["size"], "ngay": datetime.now().strftime("%Y-%m-%d %H:%M")})
        dst = os.path.join(trash, c["path"].replace("/", "__"))
        os.makedirs(trash, exist_ok=True)
        shutil.move(os.path.join(d, c["path"]), dst)
        moved.append(c["path"]); freed += c["size"]
    if xoa_final:   # ghi lại để máy không tự dựng lại và vẫn coi bước Dựng là xong
        sp = os.path.join(d, "status.json")
        st = jload(sp, {}) or {}
        st.setdefault("don_dep", {}).setdefault("final_da_xoa", []).extend(xoa_final)
        jsave(sp, st)
    return {"moved": moved, "freed": freed, "trash": trash if moved else None}


# ================================================================ GIAI ĐOẠN 3
# ---------------------------------------------------------------- chạy hàng loạt
class Batch(BaseModel):
    action: str                      # giong | dung | gui-muse
    items: list[dict]                # [{"kenh": ..., "ma": ...}]


@app.post("/api/hang-loat")
def api_batch(r: Batch):
    if r.action not in ("giong", "dung", "gui-muse"):
        raise HTTPException(400, "Hành động không hợp lệ")
    out = []
    for it in r.items[:200]:
        kenh, ma = str(it.get("kenh", "")), str(it.get("ma", ""))
        try:
            if r.action == "giong":
                enqueue_tts(kenh, ma, False); msg = "đã xếp hàng tạo giọng"
            elif r.action == "dung":
                enqueue_render(kenh, ma); msg = "đã xếp hàng dựng"
            else:
                msg = api_gui_muse(kenh, ma, Force())["msg"].splitlines()[0]
            out.append({"kenh": kenh, "ma": ma, "ok": True, "msg": msg})
        except HTTPException as e:
            out.append({"kenh": kenh, "ma": ma, "ok": False, "msg": str(e.detail)})
    return out


# ---------------------------------------------------------------- tự dựng khi đủ clip
class AutoRender(BaseModel):
    bat: bool | None = None     # None = giữ nguyên
    subs: bool | None = None    # None = giữ nguyên (mặc định có phụ đề)


@app.post("/api/video/{kenh}/{ma}/tu-dung")
def api_auto_render(kenh: str, ma: str, r: AutoRender):
    d = vdir(kenh, ma)
    p = os.path.join(d, "status.json")
    st = jload(p, {})
    old = st.get("tu_dung") or {}
    st["tu_dung"] = {"bat": old.get("bat", False) if r.bat is None else r.bat,
                     "subs": old.get("subs", True) is not False if r.subs is None else r.subs}
    jsave(p, st)
    return st["tu_dung"]


class AmNen(BaseModel):
    bat: bool
    muc: float = 0.2           # âm lượng tiếng gốc clip khi bật (0.05–0.5)
    ca_kenh: bool = False      # True: đặt làm mặc định cho video mới của kênh (video này cũng đổi)


@app.post("/api/video/{kenh}/{ma}/am-nen")
def api_am_nen(kenh: str, ma: str, r: AmNen):
    vol = round(min(max(r.muc, 0.05), 0.5), 2) if r.bat else 0.0
    d = vdir(kenh, ma)
    p = os.path.join(d, "status.json")
    st = jload(p, {})
    st.setdefault("render", {})["clip_audio_volume"] = vol
    jsave(p, st)
    if r.ca_kenh:
        cp = os.path.join(CHANNELS, kenh, "xuong.json")
        cfg = jload(cp, {}) or {}
        cfg.setdefault("dung", {})["clip_audio_volume"] = vol
        jsave(cp, cfg)
    has_final = os.path.exists(os.path.join(d, "5_dung", "final_sub.mp4"))
    return {"am_nen": vol, "msg": ("Đã " + ("bật âm nền " + str(vol) if vol else "tắt âm nền")
                                   + (". Bấm Dựng lại để áp dụng (chỉ ghép lại tiếng, không dựng lại hình)" if has_final else ""))}


TU_DONG_MAC_DINH = {"giong": True, "prompt": True, "dang": True}


def kenh_tu_dong(kenh):
    cfg = jload(os.path.join(CHANNELS, kenh, "xuong.json"), {}) or {}
    return {**TU_DONG_MAC_DINH, **(cfg.get("tu_dong") or {})}


def tu_noi_buoc(k, v, d, s):
    """Nối bước không ảnh hưởng chất lượng: kịch bản xong → giọng; giọng xong → mở phiên prompt;
    dựng xong → mở phiên viết mô tả/thẻ/prompt thumbnail. Mỗi việc chỉ tự làm một lần."""
    td = kenh_tu_dong(k)
    phs = phien.find(kenh=k, ma=v)
    chay = any(r["status"] == "running" for r in phs)
    # 1. kịch bản đã ghép xong (script.txt đứng yên ≥ 3 phút, Claude không còn đang viết) → tạo giọng
    if td["giong"] and s["kich_ban"] and not s["giong"] and not chay and not active_job(k, v, "giong"):
        script = os.path.join(d, "1_kich-ban", "script.txt")
        cu = [j for j in jobs.values() if j["kenh"] == k and j["ma"] == v and j["kind"] == "giong"]
        mt = os.path.getmtime(script)
        # phiên Claude nào (kể cả phiên phân tích kênh chưa gắn video) vừa làm video này mà còn chạy
        # hoặc đang hỏi người dùng (vd. "duyệt kịch bản?") → chưa coi là đã duyệt, chưa đọc giọng
        cho_duyet = any(
            r["status"] == "running" or (phien.options(r) and r["turns"] and r["turns"][-1]["role"] != "user")
            for r in phien.find() if r.get("kenh") in (k, None, "") and r["turns"]
            and r["turns"][-1]["t"] >= mt - 600
            and (r.get("ma") == v or any(v in t.get("text", "") for t in r["turns"][-60:])))
        if time.time() - mt >= 180 and not cu and not cho_duyet:   # đã từng chạy (kể cả lỗi) → chờ người bấm
            try:
                enqueue_tts(k, v)
                notify("Xưởng Video", f"Kịch bản {v} xong → tự tạo giọng đọc")
            except HTTPException:
                pass
    # 2. giọng xong → mở phiên Claude làm prompt (Claude dừng ở 3 style chờ bạn chọn)
    if td["prompt"] and s["giong"] and not s["prompt"] and not chay and not any(r.get("buoc") == "prompt" for r in phs):
        api_video_claude(k, v, "prompt", NewSession())
        notify("Xưởng Video", f"Giọng {v} xong → Claude bắt đầu làm prompt, chờ bạn chọn style")
    # 3. dựng xong → mở phiên viết gói đăng
    if (td["dang"] and s["dung"] and not s["dang"] and not chay and not any(r.get("buoc") == "dang" for r in phs)
            and not os.path.exists(os.path.join(d, "6_dang", "description.txt"))):
        api_video_claude(k, v, "dang", NewSession())
        notify("Xưởng Video", f"Dựng {v} xong → Claude viết mô tả, thẻ và prompt thumbnail")


def auto_render_watcher():
    while True:
        time.sleep(60)
        try:
            for k, v, d in xuong.video_dirs():
                st, s = xuong.stage_status(d)
                try:
                    tu_noi_buoc(k, v, d, s)
                except Exception as e:  # noqa: BLE001
                    print("Tự nối bước lỗi", k, v, e, flush=True)
                ad = st.get("tu_dung") or {}
                # prompt xong mà Muse chưa có lô → tự chép sang (không ghi đè bản khác)
                if s["prompt"] and not s["clip_ok"]:
                    batch = os.path.basename(((st.get("render") or {}).get("clips") or "prompt_muse").rstrip("/"))
                    if not os.path.exists(os.path.join(d, "4_clips", "promt_video", batch + ".txt")):
                        p = subprocess.run([sys.executable, "-I", os.path.join(TOOLS, "xuong.py"), "gui-muse", d],
                                           capture_output=True, text=True, cwd=ROOT)
                        if p.returncode == 0:
                            notify("Xưởng Video", f"Prompt {v} đã sẵn trong Muse → mở Muse và chạy")
                if not ad.get("bat") or not s["clip_ok"] or not s["giong"] or s["dang"]:
                    continue   # video đã đăng (có thể đã xoá bản cuối để lấy chỗ) → không tự dựng lại
                # dựng đúng một bản theo lựa chọn phụ đề của video (mặc định có phụ đề)
                sb = ad.get("subs", True) is not False
                todo = [] if os.path.exists(os.path.join(d, "5_dung", "final_sub.mp4" if sb else "final.mp4")) else [sb]
                if not todo or active_job(k, v, "dung"):
                    continue
                last = [j for j in jobs.values() if j["kenh"] == k and j["ma"] == v and j["kind"] == "dung"]
                if last and max(last, key=lambda x: x["created"])["status"] in ("error", "stopped", "cancelled"):
                    continue   # lần trước lỗi/dừng: không tự chạy lại liên tục, chờ người bấm
                enqueue_render(k, v, todo[0])
                notify("Xưởng Video", f"Muse đủ clip → tự xếp hàng dựng {v}")
        except Exception:  # noqa: BLE001
            pass


def restore_queue():
    for spec in jload(QUEUE_FILE, []) or []:
        try:
            if spec["kind"] == "dung":
                enqueue_render(spec["kenh"], spec["ma"], spec.get("subs"))
            elif spec["kind"] == "rea":
                enqueue_rea(spec["kenh"], spec["urls"], spec.get("ocr", "ja"), spec.get("tu_soat", True))
        except Exception as e:  # noqa: BLE001
            print("Không khôi phục được việc", spec, e, flush=True)


def on_claude_idle(rec):
    notify("Xưởng Video", f"💬 Claude xong lượt: {rec.get('title', '')}")


@app.on_event("shutdown")
def _stop_children():
    """Tắt xưởng → dừng các tiến trình con (dựng, rea-video); việc dở sẽ được khôi phục và làm tiếp lần sau."""
    global SHUTTING_DOWN
    save_queue()
    SHUTTING_DOWN = True
    for j in list(jobs.values()):
        p = j.get("proc")
        if p and p.poll() is None:
            p.terminate()
    for pid, p in list(phien._procs.items()):
        if p and p.poll() is None:
            p.terminate()


@app.get("/api/hang-doi")
def api_queue():
    act = [pub(j) for j in sorted(jobs.values(), key=lambda x: x["created"]) if j["status"] in ("queued", "running")]
    done = [pub(j) for j in sorted(jobs.values(), key=lambda x: -(x.get("finished") or 0))
            if j["status"] not in ("queued", "running")][:15]
    return {"dang": act, "xong": done, "lanes": LANES}


# ---------------------------------------------------------------- giao diện
@app.get("/")
def index():
    return FileResponse(os.path.join(WEB, "index.html"), headers={"Cache-Control": "no-store"})


if __name__ == "__main__":
    phien.on_idle = on_claude_idle
    restore_queue()
    threading.Thread(target=scheduler, daemon=True).start()
    threading.Thread(target=auto_render_watcher, daemon=True).start()
    port = int(os.environ.get("XUONG_PORT", 7880))
    print(f"Xưởng Video: http://127.0.0.1:{port}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
