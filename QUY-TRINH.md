# Quy trình làm video

Mọi việc bấm trên web xưởng: http://127.0.0.1:7880. Nếu web chưa chạy thì gõ `uv run python app/server.py` trong thư mục xưởng.

Trong bảng dưới, cột **Bạn** là việc bạn phải làm. Các việc còn lại xưởng tự chạy hoặc Claude làm.

## A. Lập kênh: làm một lần cho mỗi kênh

| Bước | Bạn | Xưởng / Claude |
|---|---|---|
| 1. Phân tích đối thủ | Dán link kênh vào ô "Kênh mới" | Claude phân tích, tìm KEY, chỉ ra 2–3 video nổi trội |
| 2. Mổ xẻ hình ảnh | Bấm chạy rea-video cho 2–3 video đó, rồi duyệt bản `format-hinh.md` | rea-video phân tích, Claude soát mức chuẩn |
| 3. Tên, thẻ, 10 video, quy tắc | Duyệt từng mục khi Claude hỏi | Claude đề xuất |
| 4. Giọng kênh (ngay sau khi chốt tên) | Trang kênh hiện **"Bước đầu tiên: chọn giọng đọc"**: bấm ▶ nghe mẫu (miễn phí) hoặc **Đọc thử** câu của kênh (khoảng 20đ), rồi bấm **Chọn**. Chưa chọn giọng thì chưa tạo được video | Lọc sẵn các giọng ai33 bản xứ theo ngôn ngữ kênh; Claude có thể gợi ý 2–3 giọng |
| 5. Logo | Chép prompt Claude in ra, tự vẽ ở công cụ ảnh khi rảnh (không chặn các bước sau) | Claude chỉ viết prompt (`logo/promt/logo.txt`) rồi đi tiếp |

## B. Mỗi video

| Bước | Bạn | Xưởng / Claude |
|---|---|---|
| 1. Tạo video | Trang kênh → "Video mới" (số + tên ngắn) | Tạo sẵn thư mục, lô Muse đặt tên `<tên kênh> - Video <số>` (nhìn trong Muse là biết kênh nào, video mấy), âm nền clip 0.2, bật tự dựng |
| 2. Kịch bản | Bấm "Viết kịch bản với Claude", duyệt dàn ý, rồi duyệt bản viết | Claude viết theo quy tắc kênh và kiểm số ký tự |
| 3. Giọng đọc | (không phải làm gì) | Kịch bản xong khoảng 3 phút là **tự tạo giọng** (khoảng 3.000đ một video 30 phút). ai33 đọc khoảng 5–10 phút, tự làm phụ đề khớp giọng. Đoạn đã đọc được lưu lại, **không bao giờ đọc lại cả bài**: đoạn lỗi tự đọc lại riêng; sửa kịch bản thì bấm **Đọc lại đoạn đã sửa** (chỉ đoạn sửa tốn tiền); đoạn bị cảnh báo đọc sót/lặp thì bấm **Đọc lại N đoạn bị cảnh báo** |
| 4. Prompt | **Chọn 1 trong 3 style** (Claude tự bắt đầu khi giọng xong) | Claude làm bible, chia cảnh ≤10 s, viết prompt và QC. Xong là **tự gửi prompt sang Muse** và báo trên màn hình |
| 5. Clip | Bấm **Mở Muse cho video này**, rồi trong Muse bấm **"Chạy tất cả các tab"** | Muse tự đổi tài khoản khi một tài khoản hết lượt. Web hiện số clip đã có |
| 6. Dựng | (không phải làm gì) | Muse đủ clip thì **tự dựng** (mặc định có phụ đề), có thông báo khi bắt đầu và khi xong. File: `5_dung/final_sub.mp4` |
| 7. SEO + thumbnail | Đọc lại mô tả/thẻ (Claude tự viết khi dựng xong). Prompt thumbnail hiện ở bước Đăng, bấm **Chép** để vẽ ở công cụ ảnh | Claude viết mô tả, thẻ và 2–3 prompt thumbnail, không tự vẽ |
| 8. Đăng | Tải lên YouTube, bấm "Đánh dấu đã đăng" | |

**Bạn chỉ phải ngồi máy ở 5 điểm dừng:** tạo video, duyệt kịch bản, chọn style, chạy Muse clip, chọn thumbnail và đăng.

**Máy tự nối bước** (bật sẵn, tắt được ở trang kênh → "Máy tự nối bước"): kịch bản xong → tạo giọng; giọng xong → Claude làm prompt; dựng xong → Claude viết mô tả, thẻ, prompt thumbnail. Mỗi việc chỉ tự làm một lần; lần trước lỗi thì chờ bạn bấm lại. Xem việc cần bạn ở **Bảng tổng**, việc máy đang làm ở **Hàng đợi**.

## Làm nhiều video cùng lúc

- Vào **Bảng tổng**, tick nhiều video rồi bấm "Tạo giọng đọc" hoặc "Dựng video". Các việc sẽ xếp hàng và chạy lần lượt.
- Nên làm theo cách gối đầu: khi Muse đang chạy clip video N, bạn duyệt kịch bản và prompt của video N+1.

## Quy tắc cố định

- **Phụ đề:** mỗi video chỉ dựng **một bản**. Mặc định là bản có phụ đề (`final_sub.mp4`). Muốn bản không phụ đề thì bỏ tick ô **"Có phụ đề"** ở bước Dựng, xưởng sẽ dựng `final.mp4`.
- **Âm nền:** mỗi video có ô **"Giữ tiếng gốc của clip làm âm nền"** ở bước Dựng, kèm chọn mức 0.1–0.3. Tick thêm ô "áp dụng làm mặc định" thì các video mới của kênh cũng theo. Nếu video đã dựng xong mà đổi âm nền, bấm **Dựng lại**: xưởng chỉ ghép lại phần tiếng, không dựng lại hình, nên xong trong vài phút.
- Claude **không tự làm ảnh** (logo, thumbnail, banner): chỉ in prompt rồi cho qua bước đó; bạn tự vẽ ở công cụ ảnh.
- Bạn tự nhập tài khoản và cookie vào Muse. Claude không đụng vào mật khẩu hay cookie.
- Muse báo hết lượt mà không chạy tiếp: kiểm tra xem có đang bấm "Chạy Tab" (chạy tay) không. Chạy tay sẽ dừng hết khi một tài khoản bị giới hạn. Hãy dùng "Chạy tất cả các tab".

## Cài xưởng sang máy khác

Máy mới **dùng dữ liệu của chính máy đó**: kênh, video, trò chuyện Claude, khoá ai33 của máy này không đi theo.

1. **Đóng gói ở máy này:** chạy `python3 -I tools/dong_goi.py`, sẽ ra file `~/Desktop/Xuong-Video-<ngày>.zip` (khoảng 100 KB). Gói chỉ có code; không có `channels/`, `phien/`, `.env`, `may.json`.
2. **Máy mới cần có sẵn:** 4 tool `phan-tich-kenh`, `director-skills`, `rea-video`, `MuseVideoParallelStudio`, để ở đâu trong thư mục nhà cũng được. Cài thêm một lần: Homebrew, `brew install uv ffmpeg`, Claude Code (đăng nhập), và nhấp đúp `cai_dat.command` trong thư mục Muse.
3. **Giải nén**, mở file `.env`, dán khoá ai33.pro của máy đó sau `AI33_API_KEY=`.
4. **Nhấp đúp `Mo Xuong Video.command`.** Nếu macOS chặn thì chuột phải → Mở. Lần đầu nó tự quét tìm 4 tool, ghi vào `may.json`, nối skill, cài rea-video nếu thiếu, báo còn thiếu gì, rồi mở http://127.0.0.1:7880 với xưởng trống. Từ đó bấm "Phân tích kênh mới" để bắt đầu.

- Dời tool sang chỗ khác thì chạy `python3 -I tools/quet_may.py --quet-lai`.
