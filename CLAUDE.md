# Xưởng Video YouTube

Thư mục này điều phối quy trình làm video. Code của từng khâu nằm ở project gốc, **không sửa và không di chuyển project gốc**:

| Khâu | Project gốc |
|---|---|
| Phân tích kênh, kịch bản | `~/phan-tich-kenh` (liên kết vào `.claude/skills/phan-tich-kenh`) |
| Mổ xẻ video đối thủ | `~/tool revest video/rea-video` (chỉ dùng rea-video) |
| Giọng đọc | **Chỉ** API ai33.pro qua `tools/giong_ai33.py` (khoá `AI33_API_KEY` trong `.env`, giọng của kênh ở `xuong.json → giong`). Giọng local `~/vox speed` đã bỏ hẳn khỏi xưởng từ 2026-12-11, không dùng lại. |
| Prompt | skill `director-skills` (cài sẵn ở `~/.claude/skills`) |
| Clip | app `~/MuseVideoParallelStudio` |
| Dựng | `tools/render.py` (bản dùng chung) |

Đường dẫn thật của các tool trên máy đang chạy nằm ở `may.json` (do `tools/quet_may.py` tạo, gọi tự động khi nhấp đúp `Mo Xuong Video.command`); các đường dẫn `~/…` trong bảng trên là chỗ để trên máy gốc.

Dữ liệu **chỉ** nằm trong `channels/` của xưởng. `~/phan-tich-kenh/channels/` là bản cũ, không ghi tiếp vào đó.

## Đường dẫn bắt buộc khi chạy skill trong xưởng

- Hồ sơ kênh: `channels/<kenh>/state.json` (đúng chuẩn của phan-tich-kenh).
- Mỗi video: `channels/<kenh>/videos/<SS-slug>/`. Tạo bằng `python3 -I tools/xuong.py moi <kenh> <so> <slug>`, không tạo tay.
  - `1_kich-ban/`: phan-tich-kenh bước PRODUCTION lưu `script.txt` (toàn bộ lời đọc), các phần P*/K*, `outline.md`, `sources.md` ở đây.
  - `2_giong-doc/`: `giong.wav` và `giong.srt` (từ ai33).
  - `3_prompt/`: director-skills lưu **tại đây** thay vì `director_projects/…` (đây là nơi người dùng chỉ định): `prompt.txt`, `canh.csv`, `prompt_muse.txt`, bible, ghi chú QC.
  - `4_clips/`: thư mục dự án Muse (`promt_video/prompt_muse.txt` và `video/prompt_muse/NNN.mp4`). Đưa prompt sang bằng `tools/xuong.py gui-muse`.
  - `5_dung/`: mỗi video dựng **một bản** theo `status.json → tu_dung.subs` (mặc định true → `final_sub.mp4` qua `render.py --subs`; false → `final.mp4`), chọn bằng ô "Có phụ đề" trên web; không dựng cả hai bản. Video mới mặc định: lô Muse `<tên kênh> - Video <so>` (tên file txt trong Muse, video cũ giữ tên cũ), tiếng gốc clip làm âm nền `render.clip_audio_volume` = `xuong.json → dung.clip_audio_volume` (0.2), `tu_dung.bat` = true (Muse đủ clip → web tự dựng). Khi `3_prompt/prompt_muse.txt` xong, web tự chép sang Muse. Nếu chữ phụ đề hiển thị khác SRT (vd. số Ả Rập thay chữ Hán), lưu `cues_display.json` và khai báo trong `status.json → render.cues_display`.
  - `6_dang/`: `description.txt`, `tags.txt`, `thumb/`. **Thumbnail: chỉ prompt** (xem mục "Ảnh" bên dưới).
- Khi đổi vị trí file mà `state.json` có ghi đường dẫn, cập nhật đường dẫn trong `state.json`.

## Thời lượng video: 20–25 phút

Mọi video (từ 2026-12-13, video đã đọc giọng trước đó giữ nguyên) dài **20–25 phút, không quá 25 phút**. Số ký tự kịch bản tính theo tốc độ đọc thật của giọng kênh, ghi ở `state.json → script_rules` (`target`, `total_max`, `tts_chars_per_min`) và mục "CẬP NHẬT 2026-12-13" trong `script-rules.md`. Kênh mới: lập quy tắc theo giới hạn này. `giong_ai33.py` cảnh báo khi `giong.wav` quá 25 phút.

## Ảnh: Claude chỉ viết prompt rồi cho qua

Mọi ảnh của xưởng (logo, thumbnail, banner, ảnh minh hoạ…) **Claude không tự tạo, vẽ, ghép hay chạy công cụ vẽ ảnh**: không SVG, HTML, Swift, PIL, không Muse, không `tools/muse_anh.py`. Quy tắc này thay phần "tạo ảnh / tạo logo" trong skill phan-tich-kenh. Claude chỉ viết prompt ảnh tiếng Anh (2–3 phương án, chữ cần hiện trên ảnh để trong ngoặc kép), lưu file, **in prompt ra cho người dùng chép** sang công cụ vẽ, rồi **cho qua bước đó ngay**: không chờ ảnh, không đòi duyệt ảnh trước khi đi tiếp. Người dùng tự vẽ và chọn ảnh. Chỉ chấm ảnh khi người dùng gửi ảnh và yêu cầu.

- **Logo kênh:** `channels/<kenh>/logo/promt/logo.txt` (+ giải thích `logo/prompt_logo.md`). Bước LOGO coi là xong khi đã có prompt; chuyển sang bước sau.
- **Thumbnail:** `videos/<ma>/6_dang/thumb/promt/thumb_<so>.txt` + `thumb/prompt_thumb.md`; web hiện prompt kèm nút Chép ở bước Đăng.
- Ảnh có từ trước (vd. `logo-v*.svg`, `thumb_A/B.jpg`, `thumb/image/`) được giữ nguyên.

## rea-video (mổ xẻ video đối thủ)

Chỉ chạy **một lần mỗi kênh**, lúc phân tích, trên 2–3 video nổi trội nhất. Claude soát lại theo **mức chuẩn**: xem tất cả cảnh priority=high và khoảng 20% số cảnh còn lại, chọn ngẫu nhiên; chỉ mở rộng phạm vi khi phần ngẫu nhiên lệch nhiều. Claude xem ảnh ghép (sheet) của từng cảnh, chỉ phóng to khi thật sự không chắc. Mỗi kết luận phải kèm bằng chứng nhìn thấy được. Cảnh nào không chắc thì đánh dấu để người dùng xem. Sau khi người dùng chốt, nén kết quả thành `channels/<kenh>/format-hinh.md` (khoảng 1 trang). Dữ liệu gốc lưu ở `channels/<kenh>/doi-thu/<video-id>/`. Các video sau chỉ đọc `format-hinh.md` và không chạy lại rea-video, trừ khi người dùng yêu cầu.

## Lệnh

Quy trình cho người dùng: `QUY-TRINH.md`. Web xưởng: `uv run python app/server.py` → http://127.0.0.1:7880 (code ở `app/server.py`, `app/web/index.html`). Giọng đọc của từng kênh lưu ở `channels/<kenh>/xuong.json`. Thông tin bản giọng đã tạo lưu ở `2_giong-doc/giong.json`. Phiên Claude của web: `app/phien.py`, lưu ở `phien/`. Quyền công cụ: `app/claude_quyen.json`. rea-video gọi qua `tools/rea`. Video đối thủ: `channels/<kenh>/doi-thu/<id>/` (video.mp4, video.info.json, rea/). Ảnh cần người xem: `channels/<kenh>/doi-thu/can-xem.json`.


```bash
python3 -I tools/xuong.py trang-thai                 # tiến độ mọi video
python3 -I tools/render.py <thu-muc-video> [--subs]  # dựng, có resume; --check, --redo N, --only 1-3
```
