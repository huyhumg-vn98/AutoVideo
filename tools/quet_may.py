#!/usr/bin/env python3
"""Quét máy tìm các tool xưởng cần, ghi đường dẫn vào may.json (riêng từng máy, không chép sang máy khác).

Tìm trong thư mục nhà (sâu tối đa 5 cấp):
  phan_tich_kenh  thư mục có SKILL.md "name: phan-tich-kenh"
  director_skills thư mục có SKILL.md "name: director-skills"
  rea_video       thư mục có pyproject.toml name = "rea-video"
  muse            thư mục MuseVideoParallelStudio (có main.py + engine/folder_queue.py)
Rồi: nối skill vào .claude/skills của xưởng, cài môi trường rea-video nếu thiếu, kiểm ffmpeg/claude/uv/khoá ai33.

  python3 -I tools/quet_may.py            # dùng lại may.json nếu đường dẫn còn đúng, thiếu mới quét
  python3 -I tools/quet_may.py --quet-lai # quét lại từ đầu
"""
import json, os, re, shutil, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAY = os.path.join(ROOT, 'may.json')
HOME = os.path.expanduser('~')
BO_QUA = {'Library', '.Trash', 'node_modules', '.git', '.venv', 'venv', '__pycache__', '.cache', '.npm', '.cargo',
          '.rustup', 'Applications', 'Pictures', 'Movies', 'Music', '.local', '.docker', 'go', '.gradle', '.m2',
          'channels', 'video', 'output', 'du_an'}
MUSE_PY = os.path.join(HOME, '.local/share/MuseMediaSharedRuntime/venv/bin/python')


def doc(p, n=4000):
    try:
        with open(p, encoding='utf-8', errors='ignore') as f:
            return f.read(n)
    except OSError:
        return ''


def la(loai, d):
    """d có đúng là tool loại này không."""
    if not d or not os.path.isdir(d):
        return False
    if loai in ('phan_tich_kenh', 'director_skills'):
        ten = 'phan-tich-kenh' if loai == 'phan_tich_kenh' else 'director-skills'
        return re.search(rf'^name:\s*["\']?{ten}["\']?\s*$', doc(os.path.join(d, 'SKILL.md')), re.M) is not None
    if loai == 'rea_video':
        return re.search(r'^name\s*=\s*"rea-video"', doc(os.path.join(d, 'pyproject.toml')), re.M) is not None
    if loai == 'muse':
        return os.path.isfile(os.path.join(d, 'main.py')) and os.path.isfile(os.path.join(d, 'engine', 'folder_queue.py'))
    return False


LOAI = {'phan_tich_kenh': 'Phân tích kênh (skill phan-tich-kenh)', 'director_skills': 'Prompt (skill director-skills)',
        'rea_video': 'Mổ xẻ đối thủ (rea-video)', 'muse': 'Muse Video Parallel Studio'}
# chỗ hay để, xem trước khi quét cả thư mục nhà
GOI_Y = {'phan_tich_kenh': ['~/phan-tich-kenh', '~/.claude/skills/phan-tich-kenh'],
         'director_skills': ['~/.claude/skills/director-skills', '~/director-skills-portable'],
         'rea_video': ['~/tool revest video/rea-video', '~/rea-video'],
         'muse': ['~/MuseVideoParallelStudio']}


def quet():
    thay = {k: [] for k in LOAI}
    for k, ds in GOI_Y.items():
        for p in ds:
            p = os.path.realpath(os.path.expanduser(p))
            if la(k, p) and p not in thay[k]:
                thay[k].append(p)
    if all(thay.values()):
        return thay
    print('Đang quét thư mục nhà để tìm tool (có thể mất 1–2 phút)…', flush=True)
    goc = len(HOME.rstrip(os.sep).split(os.sep))
    for d, dirs, files in os.walk(HOME):
        sau = len(d.split(os.sep)) - goc
        dirs[:] = [x for x in dirs if x not in BO_QUA and not (x.startswith('.') and x != '.claude')] if sau < 5 else []
        if os.path.realpath(d).startswith(ROOT):
            dirs[:] = []
            continue
        if 'SKILL.md' in files:
            for k in ('phan_tich_kenh', 'director_skills'):
                if la(k, d) and os.path.realpath(d) not in thay[k]:
                    thay[k].append(os.path.realpath(d))
        if 'pyproject.toml' in files and la('rea_video', d) and os.path.realpath(d) not in thay['rea_video']:
            thay['rea_video'].append(os.path.realpath(d))
        if 'main.py' in files and la('muse', d) and os.path.realpath(d) not in thay['muse']:
            thay['muse'].append(os.path.realpath(d))
    return thay


def noi_skill(ten, dich):
    """Nối skill vào .claude/skills của xưởng (chỉ trong xưởng, không đụng ~/.claude)."""
    sk = os.path.join(ROOT, '.claude', 'skills')
    os.makedirs(sk, exist_ok=True)
    lk = os.path.join(sk, ten)
    if os.path.realpath(os.path.join(HOME, '.claude', 'skills', ten)) == dich:
        if os.path.islink(lk):
            os.remove(lk)          # đã có sẵn ở ~/.claude/skills, không nối trùng
        return 'có sẵn ở ~/.claude/skills'
    if os.path.islink(lk) and os.path.realpath(lk) == dich:
        return 'đã nối'
    if os.path.lexists(lk):
        if not os.path.islink(lk):
            return f'BỎ QUA: {lk} là thư mục thật, không ghi đè'
        os.remove(lk)
    os.symlink(dich, lk)
    return 'vừa nối'


def cai_rea(d):
    exe = os.path.join(d, '.venv', 'bin', 'rea-video')
    if os.path.exists(exe):
        return 'đã cài'
    if not shutil.which('uv'):
        return 'CHƯA CÀI (cần uv)'
    print('Đang cài môi trường cho rea-video (một lần, vài phút)…', flush=True)
    ok = subprocess.run(['uv', 'venv', '--python', '3.11', '.venv'], cwd=d).returncode == 0 and \
        subprocess.run(['uv', 'pip', 'install', '--python', '.venv/bin/python', '-e', '.'], cwd=d).returncode == 0
    return 'vừa cài' if ok and os.path.exists(exe) else 'CÀI LỖI, xem chữ phía trên'


def main():
    lai = '--quet-lai' in sys.argv
    for d in ('channels', 'phien'):   # máy mới: dữ liệu riêng của máy đó, bắt đầu trống
        os.makedirs(os.path.join(ROOT, d), exist_ok=True)
    env_p = os.path.join(ROOT, '.env')
    if not os.path.exists(env_p) and os.path.exists(os.path.join(ROOT, '.env.example')):
        shutil.copy(os.path.join(ROOT, '.env.example'), env_p)   # tạo .env trống để dán khoá
        os.chmod(env_p, 0o600)
    cu = {}
    if os.path.exists(MAY) and not lai:
        try:
            cu = json.load(open(MAY, encoding='utf-8'))
        except ValueError:
            cu = {}
    may = {k: cu.get(k) for k in LOAI if la(k, cu.get(k))}
    if len(may) < len(LOAI):
        thay = quet()
        for k in LOAI:
            if k not in may and thay[k]:
                may[k] = max(thay[k], key=lambda p: os.path.getmtime(p))   # nhiều bản → lấy bản sửa gần nhất
                if len(thay[k]) > 1:
                    print(f'  {LOAI[k]}: thấy {len(thay[k])} bản, dùng bản mới nhất {may[k]}')
    may['muse_python'] = MUSE_PY
    may['cap_nhat'] = time.strftime('%Y-%m-%d %H:%M')
    with open(MAY, 'w', encoding='utf-8') as f:
        json.dump(may, f, ensure_ascii=False, indent=1)

    thieu = []
    print('\n=== Máy này ===')
    for k, ten in LOAI.items():
        p = may.get(k)
        if not p:
            thieu.append(ten)
            print(f'  ✗ {ten}: KHÔNG TÌM THẤY')
            continue
        them = ''
        if k == 'phan_tich_kenh':
            them = ' · ' + noi_skill('phan-tich-kenh', p)
        elif k == 'director_skills':
            them = ' · ' + noi_skill('director-skills', p)
        elif k == 'rea_video':
            them = ' · ' + cai_rea(p)
        elif k == 'muse' and not os.path.exists(MUSE_PY):
            them = f' · CHƯA CÀI: nhấp đúp cai_dat.command trong {p}'
            thieu.append('Muse chưa cài')
        print(f'  ✓ {ten}: {p}{them}')
    for cmd, vi in [('ffmpeg', 'ffmpeg (dựng video): brew install ffmpeg'), ('ffprobe', 'ffprobe (đi kèm ffmpeg)'),
                    ('claude', 'Claude Code (Claude trên web xưởng): cài Claude Code rồi đăng nhập một lần'),
                    ('uv', 'uv (chạy web): brew install uv')]:
        if shutil.which(cmd):
            print(f'  ✓ {cmd}')
        else:
            thieu.append(cmd)
            print(f'  ✗ thiếu {vi}')
    env = doc(os.path.join(ROOT, '.env'))
    if re.search(r'^AI33_API_KEY[ \t]*=[ \t]*\S+', env, re.M):
        print('  ✓ khoá ai33 trong .env')
    else:
        thieu.append('khoá ai33')
        print('  ✗ chưa có khoá ai33: mở file .env trong thư mục xưởng, dán khoá ai33.pro của bạn sau AI33_API_KEY=')
    print('\n' + ('Đủ hết, sẵn sàng.' if not thieu else 'Còn thiếu: ' + ', '.join(thieu) +
                  '. Web vẫn mở được, các bước dùng tới phần thiếu sẽ báo lỗi.'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
