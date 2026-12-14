"""Phiên Claude chạy từ web xưởng: mỗi phiên = một cuộc trò chuyện `claude -p` có thể nối tiếp (--resume).

Lưu ở <xưởng>/phien/<id>.json để tắt web mở lại vẫn còn. Mỗi lượt người dùng gửi → chạy một tiến trình
`claude -p <tin nhắn> [--resume <session>] --output-format stream-json`, đọc sự kiện để hiện tiến trình.
"""
import json
import os
import re
import subprocess
import threading
import time
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, "phien")
CONF = os.path.join(ROOT, "app", "claude_quyen.json")
os.makedirs(DIR, exist_ok=True)

SYSTEM = (
    "Bạn đang được gọi từ web Xưởng Video (chế độ không tương tác, mỗi lượt là một lần chạy). "
    "Người dùng đọc câu trả lời trên web và trả lời ở lượt sau. Tuân thủ CLAUDE.md của xưởng về nơi lưu file. "
    "Khi cần người dùng duyệt hoặc chọn, DỪNG và kết thúc lượt bằng câu hỏi rõ ràng; nếu có các phương án, "
    "đánh số đầu dòng '1.', '2.', '3.' để web hiện nút chọn. Không tự coi là đã được duyệt. "
    "Trả lời người dùng bằng tiếng Việt, ngắn gọn. "
    "Kịch bản: chỉ có 2 lần dừng chờ người dùng: (1) duyệt dàn ý, (2) duyệt cả bài. Sau khi dàn ý được duyệt, viết CẢ BÀI "
    "trong một lượt nhưng KHÔNG viết bừa: viết lần lượt từng phần thành file riêng, mỗi phần đọc lại script-rules.md và dàn ý, "
    "đếm bằng qa.py, ngoài giới hạn thì sửa rồi đếm lại; xong cả bài thì tự soát chặt: tổng độ dài và số phút (≤25), mạch nối "
    "và câu chuyển giữa các phần, callback/vòng mở, không lặp dữ kiện hay ví dụ, mọi số liệu khớp sources.md, văn bản xứ tự "
    "nhiên, đúng lời hứa tiêu đề. Sửa hết lỗi tự tìm được rồi mới trình: bảng từng phần (mục tiêu/thực tế), kết quả tự soát, "
    "điểm chưa chắc. Người dùng yêu cầu sửa phần nào thì sửa đúng phần đó và soát lại chỗ nối. "
    "Chỉ ghi 1_kich-ban/script.txt SAU KHI người dùng đã duyệt toàn bộ lời đọc (có script.txt là xưởng tự đem đi "
    "đọc giọng, tốn tiền); trước đó chỉ lưu các phần P*/K* và trình duyệt. "
    "Không hẹn giờ chạy lại (ScheduleWakeup/Cron/Monitor) và không để agent chạy nền: chờ kết quả agent ngay trong lượt, "
    "trả lời xong thì kết thúc lượt."
)

_procs: dict[str, subprocess.Popen] = {}
IM_LANG = 20 * 60   # giây không có hoạt động thì coi lượt là treo
on_idle = None   # hàm gọi khi Claude xong một lượt (web dùng để báo thông báo macOS)
_lock = threading.Lock()


def _path(pid):
    if not re.fullmatch(r"[\w\-]+", pid):
        raise ValueError("id phiên không hợp lệ")
    return os.path.join(DIR, pid + ".json")


def load(pid):
    try:
        rec = json.load(open(_path(pid), encoding="utf-8"))
    except FileNotFoundError:
        return None
    if rec.get("status") == "running" and pid not in _procs:   # web bị tắt giữa chừng
        rec["status"] = "idle"
        rec["turns"].append({"role": "note", "text": "Lượt trước bị ngắt (web đã tắt). Gửi tiếp để tiếp tục.", "t": time.time()})
    return rec


def save(rec):
    p = _path(rec["id"])
    tmp = p + ".tmp"
    json.dump(rec, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def find(**kw):
    """Các phiên khớp điều kiện (vd kenh=..., ma=..., buoc=...), mới nhất trước."""
    out = []
    for f in os.listdir(DIR):
        if not f.endswith(".json"):
            continue
        rec = load(f[:-5])
        if rec and all(rec.get(k) == v for k, v in kw.items()):
            out.append(rec)
    return sorted(out, key=lambda r: -r["created"])


def brief(rec, n_turns=60):
    r = {k: v for k, v in rec.items() if k != "turns"}
    r["turns"] = rec["turns"][-n_turns:]
    r["options"] = options(rec)
    return r


def options(rec):
    """Số phương án trong câu trả lời cuối của Claude (dòng bắt đầu '1.', '**2.**', 'Phương án 3'...)."""
    last = next((t["text"] for t in reversed(rec["turns"]) if t["role"] == "claude"), "")
    nums = re.findall(r"^\s*(?:[-*]\s*)?(?:\*\*)?(?:Phương án|PA|Option|Style|Tên)?\s*(\d{1,2})(?:\*\*)?\s*[\.\):]",
                      last, flags=re.M | re.I)
    seen = []
    for n in nums:
        if n not in seen and len(seen) < 10:
            seen.append(n)
    return seen if len(seen) >= 2 else []


def create(title, first_message, **meta):
    rec = {"id": time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4], "title": title, "session_id": None,
           "status": "idle", "cost": 0.0, "created": time.time(), "turns": [], **meta}
    save(rec)
    send(rec["id"], first_message)
    return rec


def _conf():
    c = json.load(open(CONF, encoding="utf-8"))
    return c


def _tool_line(name, inp):
    inp = inp or {}
    if name == "Bash":
        return "Chạy lệnh: " + (inp.get("description") or inp.get("command", ""))[:160]
    if name in ("Read", "Write", "Edit"):
        p = inp.get("file_path", "")
        p = p.replace(ROOT + "/", "")
        return {"Read": "Đọc", "Write": "Ghi", "Edit": "Sửa"}[name] + ": " + p[-140:]
    if name == "Skill":
        return "Dùng skill: " + str(inp.get("skill") or inp.get("name") or "")
    if name == "WebSearch":
        return "Tìm web: " + str(inp.get("query", ""))[:140]
    if name == "WebFetch":
        return "Đọc trang: " + str(inp.get("url", ""))[:140]
    if name in ("Glob", "Grep"):
        return f"Tìm file: {inp.get('pattern', '')}"[:160]
    if name == "TodoWrite":
        return "Cập nhật danh sách việc"
    return name


def send(pid, message):
    with _lock:
        rec = load(pid)
        if rec is None:
            raise ValueError("Không có phiên này")
        if rec["status"] == "running":
            raise RuntimeError("Claude đang chạy lượt trước, đợi xong hoặc bấm Dừng")
        rec["status"] = "running"
        rec["turns"].append({"role": "user", "text": message, "t": time.time()})
        save(rec)
        _procs[pid] = None   # đánh dấu đang chạy (trước khi có tiến trình) để load() không coi là bị ngắt
    threading.Thread(target=_run, args=(pid, message), daemon=True).start()


def _run(pid, message):
    c = _conf()
    cmd = ["claude", "-p", message, "--output-format", "stream-json", "--verbose",
           "--permission-mode", "acceptEdits", "--append-system-prompt", SYSTEM,
           "--allowedTools", *c["allowed_tools"],
           "--disallowedTools", "ScheduleWakeup", "CronCreate", "CronDelete", "CronList", "Monitor", "RemoteTrigger"]
    try:   # đường dẫn tool trên máy này (tools/quet_may.py)
        may = json.load(open(os.path.join(ROOT, "may.json"), encoding="utf-8"))
    except (OSError, ValueError):
        may = {}
    them = [may[k] for k in ("phan_tich_kenh", "director_skills", "rea_video") if may.get(k)]
    for d in dict.fromkeys(list(c.get("add_dirs", [])) + them):
        d = os.path.expanduser(d)
        if os.path.isdir(d):
            cmd += ["--add-dir", d]
    if c.get("model"):
        cmd += ["--model", c["model"]]
    rec = load(pid)
    if rec.get("session_id"):
        cmd += ["--resume", rec["session_id"]]
    err_tail = []
    try:
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             stdin=subprocess.DEVNULL)
        _procs[pid] = p
        threading.Thread(target=lambda: err_tail.extend(p.stderr.read().splitlines()[-20:]), daemon=True).start()
        last_save = 0
        im = {"t": time.time()}
        def canh():   # lượt treo: không có dòng ra nào quá IM_LANG giây → dừng, giữ phiên để chạy tiếp
            while p.poll() is None:
                time.sleep(30)
                if p.poll() is None and time.time() - im["t"] > IM_LANG:
                    p._xuong_treo = True
                    p.terminate()
                    return
        threading.Thread(target=canh, daemon=True).start()
        for line in p.stdout:
            im["t"] = time.time()
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = e.get("type")
            changed = False
            if t == "system" and e.get("subtype") == "init" and e.get("session_id"):
                rec["session_id"] = e["session_id"]; changed = True
            elif t == "assistant":
                for b in e.get("message", {}).get("content", []):
                    if b.get("type") == "text" and b.get("text", "").strip():
                        rec["turns"].append({"role": "claude", "text": b["text"].strip(), "t": time.time()}); changed = True
                    elif b.get("type") == "tool_use":
                        rec["turns"].append({"role": "tool", "text": _tool_line(b.get("name"), b.get("input")), "t": time.time()}); changed = True
            elif t == "result":
                rec["session_id"] = e.get("session_id") or rec.get("session_id")
                rec["cost"] = round(rec.get("cost", 0) + (e.get("total_cost_usd") or 0), 4)
                for d in e.get("permission_denials") or []:
                    rec["turns"].append({"role": "note", "text": "Bị chặn (không có trong claude_quyen.json): "
                                         + _tool_line(d.get("tool_name"), d.get("tool_input")), "t": time.time()})
                if e.get("is_error"):
                    rec["turns"].append({"role": "note", "text": "Lỗi: " + str(e.get("result") or e.get("subtype")), "t": time.time()})
                changed = True
            if changed and time.time() - last_save > 0.5:
                save(rec); last_save = time.time()
        rc = p.wait()
        stopped = rec.pop("_stopped", False) or getattr(p, "_xuong_stopped", False)
        if getattr(p, "_xuong_treo", False):
            rec["turns"].append({"role": "note", "text": f"Lượt bị treo (không có hoạt động {IM_LANG // 60} phút) nên xưởng đã tự dừng. "
                                 "Câu trả lời phía trên vẫn còn; trả lời tiếp bình thường.", "t": time.time()})
        elif stopped:
            rec["turns"].append({"role": "note", "text": "Đã dừng lượt này.", "t": time.time()})
        elif rc != 0:
            rec["turns"].append({"role": "note", "text": "Claude thoát lỗi: " + " ".join(err_tail[-5:])[:600], "t": time.time()})
    except FileNotFoundError:
        rec["turns"].append({"role": "note", "text": "Không tìm thấy lệnh claude trong PATH", "t": time.time()})
    finally:
        _procs.pop(pid, None)
        rec["status"] = "idle"
        save(rec)
        if on_idle:
            try:
                on_idle(rec)
            except Exception:  # noqa: BLE001
                pass


def stop(pid):
    p = _procs.get(pid)
    if p is None:
        return False
    p._xuong_stopped = True
    p.terminate()
    return True
