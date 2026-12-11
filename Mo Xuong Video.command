#!/bin/zsh
# Bấm đúp để bật Xưởng Video và mở trình duyệt.
# Máy mới: lần đầu tự quét tìm các tool (phan-tich-kenh, director-skills, rea-video, Muse) và ghi vào may.json.
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if curl -s -m 1 http://127.0.0.1:7880/api/jobs >/dev/null; then
  open http://127.0.0.1:7880
  echo "Xưởng đang chạy sẵn — đã mở trình duyệt. Có thể đóng cửa sổ này."
  exit 0
fi
if ! command -v python3 >/dev/null; then
  echo "Máy chưa có python3. Chạy lệnh: xcode-select --install  rồi bấm đúp lại file này."; read -k1; exit 1
fi
python3 -I tools/quet_may.py
if ! command -v uv >/dev/null; then
  echo "\nThiếu uv (dùng để chạy web). Cài bằng: brew install uv  rồi bấm đúp lại file này."; read -k1; exit 1
fi
( for i in {1..30}; do sleep 1; curl -s -m 1 http://127.0.0.1:7880/api/jobs >/dev/null && { open http://127.0.0.1:7880; break; }; done ) &
echo "\nĐang bật Xưởng Video… (đóng cửa sổ này = tắt xưởng)"
exec uv run python app/server.py
