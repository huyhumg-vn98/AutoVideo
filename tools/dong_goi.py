#!/usr/bin/env python3
"""Đóng gói xưởng để cài sang máy khác: CHỈ code, không kèm dữ liệu của máy này.

Không kèm: channels/ (kênh, video), phien/ (trò chuyện Claude), .env (khoá ai33), may.json (đường dẫn máy này),
bộ nhớ đệm giọng ai33, log, .venv. Máy mới tự tạo thư mục trống và dùng dữ liệu, khoá của họ.

  python3 -I tools/dong_goi.py            # → ~/Desktop/Xuong-Video-<ngày>.zip
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ['CLAUDE.md', 'QUY-TRINH.md', 'README.md', 'Mo Xuong Video.command', 'pyproject.toml', 'uv.lock', '.gitignore', '.env.example',
         'app/server.py', 'app/phien.py', 'app/claude_quyen.json', 'app/web/index.html',
         'tools/xuong.py', 'tools/render.py', 'tools/giong_ai33.py', 'tools/quet_may.py', 'tools/dong_goi.py',
         'tools/rea', 'tools/subpng.swift']


def main():
    ten = f'Xuong-Video-{time.strftime("%Y%m%d")}'
    tmp = tempfile.mkdtemp()
    dst = os.path.join(tmp, ten)
    for f in FILES:
        src = os.path.join(ROOT, f)
        if not os.path.exists(src):
            print('  (bỏ qua, không có)', f)
            continue
        os.makedirs(os.path.dirname(os.path.join(dst, f)), exist_ok=True)
        shutil.copy2(src, os.path.join(dst, f))
    for d in ('channels', 'phien'):
        os.makedirs(os.path.join(dst, d))
        open(os.path.join(dst, d, '.gitkeep'), 'w').close()
    with open(os.path.join(dst, '.env'), 'w') as f:
        f.write('# Dán khoá ai33.pro của bạn sau dấu =\nAI33_API_KEY=\n')
    os.chmod(os.path.join(dst, '.env'), 0o600)
    out = os.path.join(os.path.expanduser('~/Desktop'), ten + '.zip')
    if os.path.exists(out):
        os.remove(out)
    subprocess.run(['ditto', '-c', '-k', '--keepParent', dst, out], check=True)   # giữ quyền chạy của file .command
    shutil.rmtree(tmp)
    print(f'Đã đóng gói (chỉ code, không có dữ liệu kênh/khoá): {out}  ({os.path.getsize(out) // 1024} KB)')


if __name__ == '__main__':
    sys.exit(main())
