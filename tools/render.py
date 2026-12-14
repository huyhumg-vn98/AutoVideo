#!/usr/bin/env python3
"""Dựng video cuối cho MỘT video của xưởng: ghép clip Muse khớp canh.csv + giọng đọc, tuỳ chọn đốt phụ đề.
Tiếng gốc của clip: mặc định tắt; đặt status.json → render.clip_audio_volume > 0 (vd. 0.3) để giữ làm âm nền nhỏ. Có resume. Mọi đường dẫn đọc từ <thư mục video>/status.json → mục "render".

Chạy (từ thư mục xưởng):
  python3 -I tools/render.py channels/<kenh>/videos/<ma>            # dựng/tiếp tục, không phụ đề
  python3 -I tools/render.py channels/<kenh>/videos/<ma> --subs     # có phụ đề
  ... --check            chỉ kiểm tra cảnh nào chưa xong, không render
  ... --redo 49 50       ép làm lại các cảnh này
  ... --only 1-3         chỉ render các cảnh này (thử nghiệm), không ghép video cuối

Kết quả: 5_dung/final.mp4 hoặc 5_dung/final_sub.mp4. File làm việc ở 5_dung/_work[_sub]/.

Cơ chế resume (giữ nguyên bản gốc ở MuseVideoParallelProjects/Batch_01/render/render.py):
  - Mỗi cảnh render thành segments/NNN.mp4 (ghi .tmp rồi mới đổi tên), kiểm tra đúng số frame.
  - state.json lưu dấu vân tay từng cảnh (sha256 clip nguồn, số frame, tham số).
    Lần sau chỉ render cảnh chưa xong / lỗi / nguồn đã đổi.
  - Chỉ ghép cuối khi TẤT CẢ cảnh đạt.
"""
import csv, fcntl, hashlib, json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed

TOOLS = os.path.dirname(os.path.abspath(__file__))

# ---------- cấu hình mặc định (status.json → "render" ghi đè được) ----------
DEFAULTS = {
    'canh': '3_prompt/canh.csv',
    'clips': '4_clips/video/prompt_muse',
    'audio': '2_giong-doc/giong.wav',
    'srt': '2_giong-doc/giong.srt',
    'cues_display': None,        # JSON [{"id","text"}] chữ hiển thị khác chữ trong SRT (vd. số Ả Rập)
    'font': 'HiraginoSans-W6',
    'font_size': 54,
    'sub_margin': 60,
    'fps': 24,
    'width': 1920,
    'height': 1080,
    'max_slow': 1.25,            # clip ngắn hơn cảnh: làm chậm tối đa 1.25x, còn thiếu thì giữ khung cuối
    'workers': 4,
    'clip_audio_volume': 0.0,    # > 0: giữ tiếng gốc clip làm âm nền (hệ số âm lượng, 1 = nguyên bản)
}


def usage(msg=''):
    print(__doc__)
    sys.exit(msg or 1)


ARGV = sys.argv[1:]
if not ARGV or ARGV[0].startswith('-'):
    usage('Thiếu thư mục video.')
VDIR = os.path.abspath(ARGV[0])
STATUS = os.path.join(VDIR, 'status.json')
if not os.path.exists(STATUS):
    usage(f'Không thấy {STATUS}')
CFG = dict(DEFAULTS)
CFG.update(json.load(open(STATUS, encoding='utf-8')).get('render') or {})


def vpath(key):
    p = CFG.get(key)
    if not p:
        return None
    return p if os.path.isabs(p) else os.path.join(VDIR, p)


CANH, CLIPS, AUDIO, SRT = vpath('canh'), vpath('clips'), vpath('audio'), vpath('srt')
CUES_DISPLAY = vpath('cues_display')
FPS, W, H = int(CFG['fps']), int(CFG['width']), int(CFG['height'])
MAX_SLOW, WORKERS, SUB_MARGIN = float(CFG['max_slow']), int(CFG['workers']), int(CFG['sub_margin'])
BGVOL = float(CFG.get('clip_audio_volume') or 0)
SR = 48000                      # âm nền: PCM 48 kHz mono, đúng frames*SR/FPS mẫu mỗi cảnh → ghép không trôi

SUBS = '--subs' in ARGV
_sfx = '_sub' if SUBS else ''
OUTDIR = os.path.join(VDIR, '5_dung')
WORK = os.path.join(OUTDIR, '_work' + _sfx)
SEG = os.path.join(WORK, 'segments')
STATE = os.path.join(WORK, 'state.json')
ERRLOG = os.path.join(WORK, 'errors.log')
FINAL = os.path.join(OUTDIR, f'final{_sfx}.mp4')
SUBDIR = None   # đặt trong prepare_subs()
PARAMS = None


def ts(s):
    h, m, rest = s.strip().split(':'); sec, ms = rest.replace('.', ',').split(',')
    return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def probe(path):
    o = subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v:0',
                        '-show_entries', 'stream=nb_read_frames,width,height:format=duration',
                        '-of', 'json', path], capture_output=True, text=True)
    j = json.loads(o.stdout or '{}')
    st = (j.get('streams') or [{}])[0]
    return {'frames': int(st.get('nb_read_frames', 0) or 0), 'w': st.get('width'),
            'h': st.get('height'), 'dur': float(j.get('format', {}).get('duration', 0) or 0)}


def load_scenes():
    rows = list(csv.DictReader(open(CANH, encoding='utf-8-sig')))
    out = []
    for i, r in enumerate(rows, 1):
        a, b = round(ts(r['start']) * FPS), round(ts(r['end']) * FPS)  # khung tuyệt đối → không trôi
        out.append({'idx': i, 'id': r['clip_id'], 'frames': b - a, 'start_f': a,
                    'clip': os.path.join(CLIPS, f'{i:03d}.mp4')})
    for p, n in zip(out, out[1:]):
        assert p['start_f'] + p['frames'] == n['start_f'], f"Hở/chồng giữa {p['id']} và {n['id']}"
    return out


def read_srt():
    cues = []
    for b in open(SRT, encoding='utf-8-sig').read().strip().replace('\r\n', '\n').split('\n\n'):
        i, tm, text = b.strip().split('\n', 2)
        a, z = [ts(x) for x in tm.split('-->')]
        cues.append({'id': int(i), 'a': a, 'z': z, 'text': ' '.join(text.split('\n'))})
    return cues


def prepare_subs():
    """Tạo ảnh PNG phụ đề (nếu chưa có) và trả về [(a, z, png)]."""
    global SUBDIR
    cues = read_srt()
    if CUES_DISPLAY:
        disp = {c['id']: c['text'] for c in json.load(open(CUES_DISPLAY, encoding='utf-8'))}
        missing = [c['id'] for c in cues if c['id'] not in disp]
        if missing:
            sys.exit(f'cues_display thiếu dòng: {missing[:10]}…')
        for c in cues:
            c['text'] = disp[c['id']]
    payload = [{'id': c['id'], 'text': c['text']} for c in cues]
    key = hashlib.sha256(json.dumps([payload, CFG['font'], CFG['font_size']], ensure_ascii=False)
                         .encode()).hexdigest()[:10]
    SUBDIR = os.path.join(WORK, f'subs_{key}')   # chữ/font đổi → thư mục mới → cảnh được render lại
    os.makedirs(SUBDIR, exist_ok=True)
    if any(not os.path.exists(os.path.join(SUBDIR, f"{c['id']:03d}.png")) for c in cues):
        cj = os.path.join(SUBDIR, 'cues.json')
        json.dump(payload, open(cj, 'w', encoding='utf-8'), ensure_ascii=False)
        print(f'Vẽ {len(cues)} ảnh phụ đề → {SUBDIR}', flush=True)
        subprocess.run(['swift', os.path.join(TOOLS, 'subpng.swift'), cj, SUBDIR,
                        str(CFG['font']), str(CFG['font_size'])], check=True)
    return [(c['a'], c['z'], os.path.join(SUBDIR, f"{c['id']:03d}.png")) for c in cues]


CUES = []


def sub_overlay(sc, vf_main):
    """Ghép chuỗi lọc chính + đè các dòng phụ đề rơi vào khoảng thời gian của cảnh."""
    s0 = sc['start_f'] / FPS; s1 = (sc['start_f'] + sc['frames']) / FPS
    hit = [(max(0, a - s0), min(s1, z) - s0, png) for a, z, png in CUES if a < s1 and z > s0]
    inputs, chain, last = [], [f'[0:v]{vf_main}[v0]'], 'v0'
    for k, (a, b, png) in enumerate(hit, 1):
        inputs += ['-i', png]
        chain.append(f"[{last}][{k}:v]overlay=0:H-h-{SUB_MARGIN}:enable='gte(t,{a:.4f})*lt(t,{b:.4f})'[v{k}]")
        last = f'v{k}'
    return inputs, ';'.join(chain), last, len(hit)


def load_state():
    return json.load(open(STATE)) if os.path.exists(STATE) else {}


def save_state(st):
    tmp = STATE + '.tmp'
    json.dump(st, open(tmp, 'w'), ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


def render_scene(sc):
    """Trả về dict kết quả. Không ném lỗi ra ngoài."""
    need = sc['frames']; need_s = need / FPS
    out = os.path.join(SEG, f"{sc['idx']:03d}.mp4"); tmp = out + '.tmp.mp4'
    base = f"scale={W}:{H}:flags=lanczos,setsar=1,fps={FPS},setpts=PTS-STARTPTS"
    method, src_hash = 'clip', None
    try:
        if not os.path.exists(sc['clip']):
            raise FileNotFoundError('thiếu clip nguồn')
        src_hash = sha(sc['clip'])
        p = probe(sc['clip'])
        if p['frames'] < 2:
            raise ValueError('clip nguồn hỏng/không có khung hình')
        # thời lượng thật của clip (clip Muse có thể 30 fps: frames/FPS sẽ sai)
        have_s = p['dur'] if p['dur'] > 0 else p['frames'] / FPS
        if have_s >= need_s:
            # giữ khung cuối thêm chút để chắc chắn đủ frame khi clip chỉ dài hơn cảnh vài ms
            vf = f"{base},tpad=stop_mode=clone:stop_duration=0.2"; method = 'cắt'
        elif need_s / have_s <= MAX_SLOW:
            k = need_s / have_s
            vf = f"setpts={k:.5f}*PTS,{base},tpad=stop_mode=clone:stop_duration=0.2"; method = f'chậm {k:.3f}x'
        else:
            pad = need_s - have_s * MAX_SLOW
            vf = f"setpts={MAX_SLOW}*PTS,{base},tpad=stop_mode=clone:stop_duration={pad + 0.2:.3f}"
            method = f'chậm {MAX_SLOW}x + giữ khung cuối {pad:.2f}s'
        cmd = ['ffmpeg', '-v', 'error', '-y', '-i', sc['clip']]
    except Exception as e:
        # Bù bằng ảnh tĩnh: khung cuối của cảnh trước, zoom chậm (Ken Burns)
        prev = os.path.join(CLIPS, f"{sc['idx'] - 1:03d}.mp4")
        if not os.path.exists(prev):
            return {'ok': False, 'error': f'{e}; không có cảnh trước để bù'}
        method = f'ẢNH BÙ (khung cuối cảnh trước) vì: {e}'
        cmd = ['ffmpeg', '-v', 'error', '-y', '-sseof', '-0.1', '-i', prev]
        vf = f"scale={W*2}:{H*2},zoompan=z='min(zoom+0.0006,1.15)':d={need}:s={W}x{H}:fps={FPS},setsar=1"
    sin, graph, last, nsub = sub_overlay(sc, vf) if SUBS else ([], f'[0:v]{vf}[v0]', 'v0', 0)
    cmd += sin + ['-filter_complex', graph, '-map', f'[{last}]', '-an', '-frames:v', str(need),
                  '-c:v', 'libx264', '-preset', 'fast', '-crf', '18', '-pix_fmt', 'yuv420p',
                  '-r', str(FPS), '-video_track_timescale', '12288', '-movflags', '+faststart', tmp]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return {'ok': False, 'error': r.stderr.strip()[-500:], 'method': method}
    q = probe(tmp)
    if q['frames'] != need or (q['w'], q['h']) != (W, H):
        os.remove(tmp)
        return {'ok': False, 'method': method,
                'error': f"sai số frame: có {q['frames']} cần {need}, {q['w']}x{q['h']}"}
    os.replace(tmp, out)
    if BGVOL > 0:
        err = render_scene_audio(sc, src_ok=(method != 'clip' and not method.startswith('ẢNH BÙ')))
        if err:
            return {'ok': False, 'method': method, 'error': 'âm nền: ' + err}
        method += ' | âm nền'
    if SUBS:
        method += f' | {nsub} dòng phụ đề'
    return {'ok': True, 'method': method, 'frames': need, 'src': src_hash, 'params': PARAMS}


def has_audio(path):
    o = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream=index',
                        '-of', 'csv=p=0', path], capture_output=True, text=True)
    return bool(o.stdout.strip())


def render_scene_audio(sc, src_ok):
    """segments/NNN.wav: tiếng gốc của clip (không chỉnh tốc độ), độn lặng/cắt cho đúng độ dài cảnh, fade 80 ms.
    Thiếu clip hoặc clip không có tiếng → khoảng lặng."""
    n = sc['frames'] * SR // FPS
    dur = n / SR
    wav = os.path.join(SEG, f"{sc['idx']:03d}.wav"); tmp = wav + '.tmp.wav'
    fade = min(0.08, dur / 4)
    if src_ok and has_audio(sc['clip']):
        cmd = ['ffmpeg', '-v', 'error', '-y', '-i', sc['clip'], '-vn', '-af',
               f"aresample={SR},aformat=sample_fmts=s16:channel_layouts=mono,afade=t=in:d={fade:.3f},"
               f"apad=whole_len={n},atrim=end_sample={n},afade=t=out:st={dur - fade:.4f}:d={fade:.3f}"]
    else:
        cmd = ['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'anullsrc=r={SR}:cl=mono',
               '-af', f'atrim=end_sample={n}']
    r = subprocess.run(cmd + ['-c:a', 'pcm_s16le', tmp], capture_output=True, text=True)
    if r.returncode != 0:
        return r.stderr.strip()[-300:]
    import wave
    with wave.open(tmp) as w:
        got = w.getnframes()
    if abs(got - n) > 2:
        os.remove(tmp)
        return f'sai số mẫu: {got} cần {n}'
    os.replace(tmp, wav)
    return None


def bu_am_nen(scenes, st):
    """Cảnh đã dựng xong nhưng chưa có WAV âm nền (vd. lúc dựng đang tắt âm nền) → chỉ tách tiếng, không dựng lại hình."""
    if BGVOL <= 0:
        return []
    need = [s for s in scenes if is_done(s, st) and not os.path.exists(os.path.join(SEG, f"{s['idx']:03d}.wav"))]
    if not need:
        return []
    print(f'Bổ sung âm nền cho {len(need)} cảnh…', flush=True)

    def one(sc):
        m = (st[str(sc['idx'])].get('method') or '').split(' | ')[0]
        return sc, render_scene_audio(sc, src_ok=(m != 'clip' and not m.startswith('ẢNH BÙ')))
    bad = []
    with ThreadPoolExecutor(WORKERS) as ex:
        for sc, err in ex.map(one, need):
            if err:
                bad.append(sc['id']); log_err(f"{sc['id']}: âm nền: {err}")
    return bad


def is_done(sc, st):
    e = st.get(str(sc['idx']))
    out = os.path.join(SEG, f"{sc['idx']:03d}.mp4")
    if not e or not e.get('ok') or not os.path.exists(out):
        return False
    # âm nền không ảnh hưởng hình: bật/tắt âm nền không làm lại cảnh, chỉ bổ sung WAV thiếu (xem bu_am_nen)
    if (e.get('params') or '').replace('|bgaudio1', '') != PARAMS or e.get('frames') != sc['frames']:
        return False
    if e.get('src') and os.path.exists(sc['clip']) and e['src'] != sha(sc['clip']):
        return False  # clip nguồn đã được thay → render lại
    return True


def log_err(msg):
    with open(ERRLOG, 'a') as f:
        f.write(time.strftime('%F %T ') + msg + '\n')


def parse_only(scenes):
    if '--only' not in ARGV:
        return None
    want = set()
    for tok in ARGV[ARGV.index('--only') + 1:]:
        if tok.startswith('-'):
            break
        for part in tok.split(','):
            if '-' in part:
                a, b = part.split('-'); want.update(range(int(a), int(b) + 1))
            elif part.isdigit():
                want.add(int(part))
    return [s for s in scenes if s['idx'] in want]


def main():
    global PARAMS
    for p, name in [(CANH, 'canh.csv'), (CLIPS, 'thư mục clip'), (AUDIO, 'giọng đọc')]:
        if not p or not os.path.exists(p):
            sys.exit(f'Thiếu {name}: {p}')
    os.makedirs(SEG, exist_ok=True)
    # Khoá thư mục làm việc: không cho 2 tiến trình cùng dựng một video (khoá tự nhả khi tiến trình kết thúc)
    global _LOCK
    _LOCK = open(os.path.join(WORK, '.lock'), 'w')
    try:
        fcntl.flock(_LOCK, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit('Video này đang được dựng ở một tiến trình khác. Đợi xong hoặc dừng tiến trình đó trước.')
    if SUBS:
        CUES.extend(prepare_subs())
    PARAMS = (f'x1|{FPS}|{W}x{H}|crf18|fast|slow{MAX_SLOW}'
              + (f'|subs{SUB_MARGIN}|{os.path.basename(SUBDIR)}' if SUBS else ''))
    scenes = load_scenes()
    st = load_state()
    if '--redo' in ARGV:
        for n in ARGV[ARGV.index('--redo') + 1:]:
            if n.isdigit():
                st.pop(str(int(n)), None)
        save_state(st)
    only = parse_only(scenes)
    pool = only if only is not None else scenes
    todo = [s for s in pool if not is_done(s, st)]
    print(f'Video: {VDIR}\nTổng cảnh: {len(scenes)} | phạm vi: {len(pool)} | đã xong: {len(pool) - len(todo)}'
          f' | cần làm: {len(todo)}', flush=True)
    if '--check' in ARGV:
        missing = [s['id'] for s in scenes if not os.path.exists(s['clip'])]
        if missing:
            print(f'  thiếu clip nguồn ({len(missing)}):', ', '.join(missing[:30]))
        for s in todo:
            print('  chưa xong:', s['id'])
        return
    with ThreadPoolExecutor(WORKERS) as ex:
        futs = {ex.submit(render_scene, s): s for s in todo}
        for n, f in enumerate(as_completed(futs), 1):
            s = futs[f]; res = f.result()
            st[str(s['idx'])] = res; save_state(st)
            tag = 'OK ' if res['ok'] else 'LỖI'
            print(f"[{n}/{len(todo)}] {tag} {s['id']} {res.get('method', '')} {res.get('error', '')}", flush=True)
            if not res['ok']:
                log_err(f"{s['id']}: {res.get('error')}")
    if only is not None:
        print('Chế độ --only: không ghép video cuối.')
        return
    failed = [s['id'] for s in scenes if not is_done(s, st)] + bu_am_nen(scenes, st)
    if failed:
        print('CHƯA GHÉP: còn cảnh lỗi →', failed, '\nSửa xong chạy lại lệnh, chỉ các cảnh này được làm lại.')
        sys.exit(1)

    # Ghép: concat copy (không encode lại) rồi gắn audio
    lst = os.path.join(WORK, 'concat.txt')
    with open(lst, 'w') as f:
        for s in scenes:
            f.write(f"file 'segments/{s['idx']:03d}.mp4'\n")
    silent = os.path.join(WORK, 'video_noaudio.mp4')
    total = sum(s['frames'] for s in scenes)
    # dấu vân tay của toàn bộ cảnh: cảnh nào đổi (nguồn/tham số/mtime) thì ghép lại
    fp = hashlib.sha256(json.dumps([[st[str(s['idx'])].get('src'), st[str(s['idx'])].get('params'),
                         os.path.getmtime(os.path.join(SEG, f"{s['idx']:03d}.mp4"))] for s in scenes]).encode()).hexdigest()
    ok_silent = os.path.exists(silent) and st.get('_concat') == fp
    if not ok_silent:
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', lst,
                        '-c', 'copy', silent + '.tmp.mp4'], check=True, cwd=WORK)
        got = probe(silent + '.tmp.mp4')['frames']
        if got != total:
            sys.exit(f'Ghép sai: {got} frame, cần {total}')
        os.replace(silent + '.tmp.mp4', silent)
        st['_concat'] = fp; save_state(st)
    if BGVOL > 0:
        # âm nền = nối PCM từng cảnh (chính xác từng mẫu), hạ âm lượng rồi trộn dưới giọng đọc
        alst = os.path.join(WORK, 'concat_audio.txt')
        with open(alst, 'w') as f:
            for s in scenes:
                f.write(f"file 'segments/{s['idx']:03d}.wav'\n")
        bg = os.path.join(WORK, 'am_nen.wav')
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', alst,
                        '-c', 'copy', bg], check=True, cwd=WORK)
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', silent, '-i', AUDIO, '-i', bg, '-filter_complex',
                        f'[1:a]aresample={SR},aformat=channel_layouts=mono[n];'
                        f'[2:a]volume={BGVOL}[b];[n][b]amix=inputs=2:duration=longest:normalize=0,'
                        'alimiter=limit=0.95:level=false[a]',
                        '-map', '0:v:0', '-map', '[a]', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '256k',
                        '-ar', '48000', '-movflags', '+faststart', FINAL + '.tmp.mp4'], check=True)
    else:
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', silent, '-i', AUDIO, '-map', '0:v:0',
                        '-map', '1:a:0', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '256k', '-ar', '48000',
                        '-movflags', '+faststart', FINAL + '.tmp.mp4'], check=True)
    os.replace(FINAL + '.tmp.mp4', FINAL)   # nếu FINAL là symlink tới bản cũ, chỉ link bị thay, bản cũ giữ nguyên
    adur = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                 '-of', 'csv=p=0', AUDIO], capture_output=True, text=True).stdout)
    print(f'XONG: {FINAL}\n  video {total / FPS:.3f}s | audio {adur:.3f}s | lệch {total / FPS - adur:+.3f}s')


if __name__ == '__main__':
    main()
