#!/usr/bin/env python3
"""Tạo trang hồ sơ kênh: channels/<kenh>/ho-so-kenh.html (mở bằng trình duyệt, có nút Chép).

    python3 -I tools/ho_so_kenh.py <kenh> [--mo]

Gom mọi thông tin đã chốt để lập kênh trên YouTube: tên, handle, mô tả, từ khoá, logo (ảnh + prompt),
giọng đọc, 10 video, đối thủ, quy tắc kịch bản / thumbnail. Chỉ đọc dữ liệu, không sửa gì.
"""
import glob, html, json, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def jload(p, d=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return d


def doc(p):
    try:
        return open(p, encoding="utf-8").read().strip()
    except OSError:
        return ""


e = lambda s: html.escape(str(s if s is not None else ""))


def chep(text, nhan="Chép"):
    return f'<button class="chep" data-t="{e(text)}" onclick="chep(this)">{nhan}</button>'


def khoi(tieu_de, noi_dung, chep_text=None, pre=False):
    nut = chep(chep_text) if chep_text else ""
    body = f"<pre>{e(noi_dung)}</pre>" if pre else noi_dung
    return f'<section><div class="h"><h2>{tieu_de}</h2>{nut}</div>{body}</section>'


def trang_thai_video(c, no):
    ds = sorted(glob.glob(os.path.join(c, "videos", f"{no}-*")))
    if not ds:
        return "Chưa tạo", ""
    d = ds[0]
    st = jload(os.path.join(d, "status.json"), {}) or {}
    ngay = (st.get("dang") or {}).get("ngay")
    if ngay:
        return f"Đã đăng {ngay}", d
    co = lambda *p: any(os.path.exists(os.path.join(d, *p[:-1], f)) for f in p[-1].split("|"))
    if co("5_dung", "final.mp4|final_sub.mp4"):
        return "Đã dựng, chờ đăng", d
    if co("4_clips", "video") and glob.glob(os.path.join(d, "4_clips", "video", "*", "*.mp4")):
        return "Đang làm clip", d
    if co("3_prompt", "prompt_muse.txt"):
        return "Có prompt, chờ clip", d
    if co("2_giong-doc", "giong.wav"):
        return "Có giọng, làm prompt", d
    if co("1_kich-ban", "script.txt"):
        return "Có kịch bản, đọc giọng", d
    return "Đang viết kịch bản", d


def tao(kenh):
    c = os.path.join(ROOT, "channels", kenh)
    s = jload(os.path.join(c, "state.json"))
    if not s:
        sys.exit(f"Không thấy channels/{kenh}/state.json")
    b = s.get("brand") or {}
    cp = s.get("competitor") or {}
    xg = (jload(os.path.join(c, "xuong.json"), {}) or {}).get("giong") or {}
    sr = s.get("script_rules") or {}
    ten = b.get("name") or b.get("chosen_name") or kenh
    tags = b.get("keywords") or [t.strip() for t in doc(os.path.join(c, "channel-tags.txt")).split(",") if t.strip()]
    tags_txt = ",".join(tags)

    parts = []
    # 1. Thông tin cơ bản
    rows = [("Tên kênh", ten, ten), ("Nghĩa", b.get("meaning_vi"), None), ("Handle", b.get("handle"), b.get("handle")),
            ("Thị trường", s.get("market"), None), ("Ngôn ngữ", s.get("language"), None),
            ("Giai đoạn", s.get("stage"), None),
            ("Thư mục", f"channels/{kenh} (tên thư mục chỉ để quản lý trên máy, không phải tên kênh)", None)]
    parts.append(khoi("Thông tin kênh", "<table>" + "".join(
        f"<tr><th>{k}</th><td>{e(v)}</td><td>{chep(cv) if cv else ''}</td></tr>" for k, v, cv in rows if v) + "</table>"))
    # 2. Mô tả
    if b.get("description"):
        parts.append(khoi("Mô tả kênh (dán vào YouTube → Tuỳ chỉnh kênh → Thông tin cơ bản)", b["description"], b["description"], pre=True))
    # 3. Từ khoá
    if tags:
        parts.append(khoi(f"Từ khoá kênh ({len(tags)})", '<div class="tags">' + "".join(f"<span>{e(t)}</span>" for t in tags)
                          + f'</div><div class="note">{len(tags_txt)} ký tự (YouTube cho tối đa 500)</div>', tags_txt))
    # 4. Logo
    anh = sorted(glob.glob(os.path.join(c, "logo", "image", "*.*"))) + sorted(glob.glob(os.path.join(c, "logo", "*.png")))
    anh = [a for a in anh if a.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
    lp = doc(os.path.join(c, "logo", "promt", "logo.txt"))
    lg = ('<div class="logos">' + "".join(f'<figure><img src="{e(os.path.relpath(a, c))}"><figcaption>{e(os.path.relpath(a, c))}</figcaption></figure>'
                                          for a in anh) + "</div>") if anh else '<div class="note">Chưa có ảnh logo trong logo/image/.</div>'
    if lp:
        blocks = [x.strip() for x in lp.split("\n\n") if x.strip()]
        lg += "".join(f'<div class="h sub"><b>Prompt logo {i + 1}</b>{chep(t, "Chép prompt")}</div><pre>{e(t)}</pre>' for i, t in enumerate(blocks))
    parts.append(khoi("Logo", lg))
    # 5. Giọng đọc
    if xg:
        parts.append(khoi("Giọng đọc", f"<table><tr><th>Giọng</th><td>{e(xg.get('voice_name') or xg.get('voice'))}</td></tr>"
                          f"<tr><th>Tốc độ</th><td>{e(xg.get('speed') or 1.0)}</td></tr><tr><th>Mã</th><td>{e(xg.get('voice'))}</td></tr></table>"))
    # 6. Danh sách video
    vrows = ""
    for v in s.get("videos") or []:
        no = str(v.get("no", "")).zfill(2)
        tt, _ = trang_thai_video(c, no)
        vrows += f"<tr><td>{e(no)}</td><td>{e(v.get('title'))}</td><td>{chep(v.get('title') or '')}</td><td class='tt'>{e(tt)}</td></tr>"
    if vrows:
        parts.append(khoi(f"Danh sách video ({len(s.get('videos') or [])})", f"<table class='vids'><tr><th>STT</th><th>Tiêu đề</th><th></th><th>Tiến độ</th></tr>{vrows}</table>"))
    # 7. Quy tắc
    q = []
    if sr:
        q.append(f"<tr><th>Kịch bản</th><td>{e(sr.get('status'))} · mục tiêu {e(sr.get('target'))} ký tự "
                 f"({e(sr.get('total_min'))}–{e(sr.get('total_max'))}) · ~{e(sr.get('tts_chars_per_min'))} ký tự/phút"
                 + (f" · video {sr['duration_min'][0]}–{sr['duration_min'][1]} phút" if sr.get("duration_min") else "") + "</td></tr>")
    for f, nhan in (("script-rules.md", "Quy tắc kịch bản"), ("thumbnail-rules.md", "Quy tắc thumbnail"), ("format-hinh.md", "Format hình (đối thủ)")):
        if os.path.exists(os.path.join(c, f)):
            q.append(f"<tr><th>{nhan}</th><td><a href='{f}'>{f}</a></td></tr>")
    if q:
        parts.append(khoi("Quy tắc đã chốt", "<table>" + "".join(q) + "</table>"))
    # 8. Đối thủ
    if cp:
        drows = [("Kênh", cp.get("name")), ("Link", f"<a href='{e(cp.get('url'))}'>{e(cp.get('url'))}</a>" if cp.get("url") else None),
                 ("KEY", cp.get("key")), ("Ngách", cp.get("niche")), ("Khán giả", cp.get("audience")),
                 ("Công thức tiêu đề", cp.get("title_formula"))]
        parts.append(khoi("Đối thủ đã phân tích", "<table>" + "".join(
            f"<tr><th>{k}</th><td>{v if k == 'Link' else e(v)}</td></tr>" for k, v in drows if v) + "</table>"))
    # 9. Tên đã cân nhắc
    no_ = s.get("name_options") or []
    if no_:
        parts.append(khoi("Các tên đã đề xuất", "<table>" + "".join(
            f"<tr><td>{e(o.get('name'))}</td><td>{e(o.get('handle'))}</td><td>{e(o.get('meaning_vi'))}</td></tr>" for o in no_) + "</table>"))

    out = os.path.join(c, "ho-so-kenh.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(f"""<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><title>Hồ sơ kênh · {e(ten)}</title>
<style>
body{{font:14px/1.6 -apple-system,"Hiragino Sans",sans-serif;max-width:960px;margin:30px auto;padding:0 20px;color:#222;background:#f6f6f4}}
h1{{margin:0}} .sub1{{color:#777;margin-bottom:20px}}
section{{background:#fff;border:1px solid #e3e3e0;border-radius:10px;padding:14px 18px;margin:14px 0}}
.h{{display:flex;align-items:center;gap:10px;justify-content:space-between}} .h h2{{font-size:16px;margin:0 0 8px}} .h.sub{{margin-top:10px}}
table{{border-collapse:collapse;width:100%}} th,td{{text-align:left;padding:6px 8px;border-top:1px solid #eee;vertical-align:top}}
th{{width:150px;color:#555;font-weight:600}} .vids th{{width:auto}} td.tt{{color:#555;white-space:nowrap}}
pre{{white-space:pre-wrap;background:#fafaf8;border:1px solid #eee;border-radius:6px;padding:10px;margin:6px 0}}
.tags span{{display:inline-block;background:#eef3ee;border-radius:12px;padding:2px 10px;margin:3px}}
.note{{color:#888;font-size:12px}} .logos{{display:flex;gap:14px;flex-wrap:wrap}} .logos img{{width:140px;height:140px;object-fit:contain;border:1px solid #eee;border-radius:8px;background:#fff}}
figure{{margin:0}} figcaption{{font-size:11px;color:#888}}
button.chep{{border:1px solid #2d5a4a;background:#fff;color:#2d5a4a;border-radius:6px;padding:2px 10px;cursor:pointer;font-size:12px;white-space:nowrap}}
button.chep.ok{{background:#2d5a4a;color:#fff}}
</style></head><body>
<h1>{e(ten)}</h1><div class="note" style="font-size:13px">Kênh MỚI của bạn (đã chốt). Thông tin đối thủ chỉ nằm ở mục "Đối thủ đã phân tích" cuối trang.</div><div class="sub1">{e(b.get('handle') or '')} · Hồ sơ kênh, tạo lúc {e(__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M'))}</div>
{''.join(parts)}
<script>
function chep(b){{const t=b.dataset.t;const done=()=>{{b.classList.add('ok');const o=b.textContent;b.textContent='Đã chép';setTimeout(()=>{{b.classList.remove('ok');b.textContent=o}},1200)}};
if(navigator.clipboard&&window.isSecureContext){{navigator.clipboard.writeText(t).then(done)}}else{{const a=document.createElement('textarea');a.value=t;document.body.appendChild(a);a.select();document.execCommand('copy');a.remove();done()}}}}
</script></body></html>""")
    return out


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    p = tao(sys.argv[1])
    print(p)
    if "--mo" in sys.argv:
        subprocess.run(["open", p])
