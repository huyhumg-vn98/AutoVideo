# Xưởng Video YouTube

Bảng điều khiển chạy trên máy (http://127.0.0.1:7880) để làm video YouTube theo dây chuyền 6 bước:
kịch bản → giọng đọc → prompt cảnh → clip Muse → dựng → đăng. Quản lý nhiều kênh, có hàng đợi, Claude chạy ngay trên web.

Kho này **chỉ có code**. Kênh, video, trò chuyện Claude và khoá API nằm trên máy của từng người, không đưa lên GitHub.

## Cần có trên máy (macOS)

| Thứ cần | Dùng cho | Cách cài |
|---|---|---|
| `uv`, `ffmpeg` | chạy web, dựng video | `brew install uv ffmpeg` |
| Claude Code | Claude viết kịch bản, prompt, mô tả | cài Claude Code rồi đăng nhập một lần |
| `phan-tich-kenh` | skill phân tích kênh, viết kịch bản | thư mục skill, để đâu trong thư mục nhà cũng được |
| `director-skills` | skill làm prompt cảnh | thư mục skill, để đâu cũng được (hoặc `~/.claude/skills/`) |
| `rea-video` | mổ xẻ video đối thủ | thư mục project, xưởng tự cài môi trường lần đầu |
| `MuseVideoParallelStudio` | tạo clip | thư mục app, nhấp đúp `cai_dat.command` trong đó một lần |
| Khoá ai33.pro | giọng đọc | dán vào file `.env` |

## Cài đặt

```bash
git clone <địa chỉ kho này> "Xuong Video"
cd "Xuong Video"
cp .env.example .env      # mở .env, dán khoá ai33.pro sau AI33_API_KEY=
```

Rồi nhấp đúp **`Mo Xuong Video.command`**. Nếu macOS chặn thì chuột phải → Mở.

Lần đầu, file này tự làm các việc sau:
- quét thư mục nhà tìm 4 tool ở trên và ghi đường dẫn vào `may.json`;
- nối 2 skill vào xưởng và cài rea-video nếu chưa có;
- báo còn thiếu gì;
- bật web và mở trình duyệt.

Muốn tắt xưởng thì đóng cửa sổ Terminal của nó. Dời tool sang chỗ khác thì chạy `python3 -I tools/quet_may.py --quet-lai`.

## Dùng

Đọc **[QUY-TRINH.md](QUY-TRINH.md)**. Tóm tắt:

1. **Phân tích kênh mới** (cột trái): dán link kênh đối thủ. Claude phân tích, đặt tên kênh, lên 10 video, chốt quy tắc kịch bản.
2. Ở trang kênh, **chọn giọng đọc** (nghe mẫu miễn phí, đọc thử khoảng 20đ).
3. Mỗi video: bấm **Tạo** → duyệt kịch bản → chọn style hình → mở Muse bấm "Chạy tất cả các tab" → chọn thumbnail và đăng. Giọng đọc, prompt, dựng video, mô tả và thẻ do máy tự nối bước.
4. **Bảng tổng** xem mọi kênh; **Hàng đợi** xem việc máy đang làm.

Ảnh (logo, thumbnail) xưởng chỉ viết prompt; bạn tự vẽ ở công cụ ảnh. Tài khoản Muse bạn tự nạp trong Muse.

## Lệnh tay (không bắt buộc)

```bash
python3 -I tools/xuong.py trang-thai                     # tiến độ mọi video
python3 -I tools/xuong.py moi <kenh> <so> <ten-ngan>     # tạo video
python3 -I tools/render.py <thu-muc-video> --subs        # dựng (làm tiếp từ chỗ dừng)
python3 -I tools/giong_ai33.py doc <thu-muc-video> --dong-y
python3 -I tools/dong_goi.py                             # đóng gói code thành file zip (không cần nếu dùng GitHub)
```

## Cấu trúc

```
app/server.py, app/web/index.html   web xưởng (FastAPI)
app/phien.py, app/claude_quyen.json  Claude chạy từ web và quyền công cụ của nó
tools/                               tạo video, giọng ai33, dựng, quét máy, đóng gói
channels/<kenh>/videos/<SS-slug>/    dữ liệu (chỉ trên máy bạn): 1_kich-ban … 6_dang
CLAUDE.md                            quy tắc cho Claude khi làm việc trong xưởng
```
