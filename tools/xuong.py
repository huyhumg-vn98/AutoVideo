#!/usr/bin/env python3
"""Công cụ xưởng video (giai đoạn 0, chưa có web).

Chạy từ thư mục xưởng:
  python3 -I tools/xuong.py trang-thai [kenh]          # bảng tiến độ mọi video
  python3 -I tools/xuong.py moi <kenh> <so> <slug>     # tạo khung video mới, vd: moi ten-kenh 02 ten-ngan
  python3 -I tools/xuong.py gui-muse <thu-muc-video>   # chép 3_prompt/prompt_muse.txt sang 4_clips/promt_video/

Trạng thái suy ra từ file có thật, không cần sửa tay (trừ bước "dang" ghi trong status.json).
"""
import csv, filecmp, json, os, re, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHANNELS = os.path.join(ROOT, 'channels')
STAGES = ['1_kich-ban', '2_giong-doc', '3_prompt', '4_clips', '5_dung', '6_dang']
MUSE_TXT = 'prompt_muse'   # Muse lưu clip vào 4_clips/video/<tên file txt>/NNN.mp4


def load_json(p, default=None):
    try:
        return json.load(open(p, encoding='utf-8'))
    except FileNotFoundError:
        return default


def video_dirs(kenh=None):
    for k in sorted(os.listdir(CHANNELS)):
        if kenh and k != kenh:
            continue
        vroot = os.path.join(CHANNELS, k, 'videos')
        if not os.path.isdir(vroot):
            continue
        for v in sorted(os.listdir(vroot)):
            d = os.path.join(vroot, v)
            if os.path.exists(os.path.join(d, 'status.json')):
                yield k, v, d


def count_rows(path):
    try:
        return len(list(csv.DictReader(open(path, encoding='utf-8-sig'))))
    except FileNotFoundError:
        return 0


def stage_status(d):
    st = load_json(os.path.join(d, 'status.json'), {})
    r = st.get('render', {})
    j = lambda p: p if os.path.isabs(p) else os.path.join(d, p)
    ex = lambda p: os.path.exists(j(p))
    canh = r.get('canh', '3_prompt/canh.csv')
    clips = j(r.get('clips', f'4_clips/video/{MUSE_TXT}'))
    n_canh = count_rows(j(canh))
    n_clip = len([f for f in os.listdir(clips) if f.endswith('.mp4') and f[:3].isdigit()]) if os.path.isdir(clips) else 0
    out = {
        'kich_ban': ex('1_kich-ban/script.txt'),
        'giong': ex(r.get('audio', '2_giong-doc/giong.wav')) and ex(r.get('srt', '2_giong-doc/giong.srt')),
        'prompt': ex(canh) and ex(f'3_prompt/{MUSE_TXT}.txt'),
        'clip': f'{n_clip}/{n_canh}' if n_canh else '-',
        'clip_ok': n_canh > 0 and n_clip >= n_canh,
        'dung': ex('5_dung/final_sub.mp4' if (st.get('tu_dung') or {}).get('subs', True) is not False else '5_dung/final.mp4')
                or bool((st.get('don_dep') or {}).get('final_da_xoa')),   # đã đăng rồi xoá bản cuối để lấy chỗ
        'dang': (st.get('buoc') or {}).get('dang') == 'xong',
    }
    return st, out


def cmd_trang_thai(args):
    kenh = args[0] if args else None
    mark = lambda b: '✅' if b else '⬜'
    rows = list(video_dirs(kenh))
    if not rows:
        print('Chưa có video nào.'); return
    print(f"{'KÊNH':28} {'VIDEO':26} KỊCH-BẢN GIỌNG PROMPT  CLIP       DỰNG ĐĂNG  →  VIỆC TIẾP")
    for k, v, d in rows:
        st, s = stage_status(d)
        nxt = ('Viết kịch bản' if not s['kich_ban'] else 'Tạo giọng đọc' if not s['giong']
               else 'Làm prompt' if not s['prompt'] else 'Chạy Muse' if not s['clip_ok']
               else 'Dựng video' if not s['dung'] else 'Đăng' if not s['dang'] else 'Xong')
        clip = ('✅ ' if s['clip_ok'] else '⏳ ') + s['clip'] if s['clip'] != '-' else '⬜ -'
        print(f"{k[:28]:28} {v[:26]:26} {mark(s['kich_ban']):8} {mark(s['giong']):5} {mark(s['prompt']):6}"
              f"  {clip:10} {mark(s['dung']):4} {mark(s['dang']):4}  →  {nxt}")


STATUS_TEMPLATE = {
    'schema': 1,
    'kenh': None, 'so': None, 'ma': None, 'tieu_de': None, 'ngon_ngu': None,
    'buoc': {'dang': 'chua'},
    'render': {
        'canh': '3_prompt/canh.csv',
        'clips': f'4_clips/video/{MUSE_TXT}',
        'audio': '2_giong-doc/giong.wav',
        'srt': '2_giong-doc/giong.srt',
        'cues_display': None,
        'font': 'HiraginoSans-W6', 'font_size': 54,
    },
    'ghi_chu': [],
}


def ten_lo_muse(cstate, kenh, so):
    """Tên file txt/lô Muse: tên kênh + số video. Bỏ ký tự cấm trong tên file."""
    import unicodedata
    brand = cstate.get('brand') or {}
    ten = brand.get('name') or brand.get('chosen_name') or kenh
    ten = unicodedata.normalize('NFC', re.sub(r'[\\/:*?"<>|\x00-\x1f]+', ' ', str(ten))).strip(' .') or kenh
    return f'{ten} - Video {so}'


def cmd_moi(args):
    if len(args) != 3:
        sys.exit('Dùng: moi <kenh> <so> <slug>')
    kenh, so, slug = args
    so = f'{int(so):02d}'
    cdir = os.path.join(CHANNELS, kenh)
    cstate = load_json(os.path.join(cdir, 'state.json'))
    if cstate is None:
        sys.exit(f'Chưa có hồ sơ kênh {cdir}/state.json')
    ma = f'{so}-{slug}'
    d = os.path.join(cdir, 'videos', ma)
    if os.path.exists(d):
        sys.exit(f'Đã tồn tại: {d}')
    same = [v for v in os.listdir(os.path.join(cdir, 'videos')) if v.startswith(so + '-')] \
        if os.path.isdir(os.path.join(cdir, 'videos')) else []
    if same:
        sys.exit(f'Số {so} đã dùng cho: {same}')
    title = next((v.get('title') for v in cstate.get('videos', []) if v.get('no') == so), None)
    for s in STAGES:
        os.makedirs(os.path.join(d, s))
    os.makedirs(os.path.join(d, '4_clips', 'promt_video'))
    st = json.loads(json.dumps(STATUS_TEMPLATE))
    st.update({'kenh': kenh, 'so': so, 'ma': ma, 'tieu_de': title, 'ngon_ngu': cstate.get('language')})
    # mặc định của xưởng: lô Muse đặt tên "<tên kênh> - Video <so>" (Muse hiện tên file txt, nhìn là biết kênh/video),
    # tiếng gốc clip làm nền nhỏ, tự dựng bản có phụ đề
    cfg = load_json(os.path.join(cdir, 'xuong.json'), {}) or {}
    st['render']['clips'] = f'4_clips/video/{ten_lo_muse(cstate, kenh, so)}'
    st['render']['clip_audio_volume'] = (cfg.get('dung') or {}).get('clip_audio_volume', 0.2)
    st['tu_dung'] = {'bat': True, 'subs': True}
    json.dump(st, open(os.path.join(d, 'status.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f'Đã tạo {d}\n  tiêu đề: {title or "(chưa có trong state.json)"}')


def cmd_gui_muse(args):
    if not args:
        sys.exit('Dùng: gui-muse <thu-muc-video>')
    d = os.path.abspath(args[0])
    src = os.path.join(d, '3_prompt', f'{MUSE_TXT}.txt')
    dst_dir = os.path.join(d, '4_clips', 'promt_video')
    # tên lô Muse = tên thư mục clip trong status.json → render.clips (mặc định prompt_muse)
    st = json.load(open(os.path.join(d, 'status.json'), encoding='utf-8')) if os.path.exists(os.path.join(d, 'status.json')) else {}
    batch = os.path.basename(((st.get('render') or {}).get('clips') or f'4_clips/video/{MUSE_TXT}').rstrip('/'))
    dst = os.path.join(dst_dir, f'{batch}.txt')
    if not os.path.exists(src):
        sys.exit(f'Chưa có {src}')
    os.makedirs(dst_dir, exist_ok=True)
    if os.path.exists(dst):
        if filecmp.cmp(src, dst, shallow=False):
            print('Muse đã có đúng bản prompt này, không cần chép.'); return
        if '--ghi-de' not in args:
            sys.exit(f'{dst} đã có bản KHÁC. Kiểm tra rồi chạy lại với --ghi-de nếu muốn thay.')
        shutil.copy2(dst, dst + '.cu')
    shutil.copy2(src, dst)
    print(f'Đã chép prompt sang Muse: {dst}\n→ Mở MuseVideoParallelStudio, chọn thư mục dự án: {os.path.join(d, "4_clips")}')


CMDS = {'trang-thai': cmd_trang_thai, 'moi': cmd_moi, 'gui-muse': cmd_gui_muse}

if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] not in CMDS:
        print(__doc__); sys.exit(1)
    CMDS[sys.argv[1]](sys.argv[2:])
