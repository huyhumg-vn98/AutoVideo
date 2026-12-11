"""Vẽ ảnh (thumbnail/logo) bằng phần lõi Muse, tự chọn 1 tài khoản Muse đang rảnh.

Không sửa project Muse gốc: chỉ import engine của ~/MuseVideoParallelStudio.
Phải chạy bằng python của Muse (có Playwright):

  ~/.local/share/MuseMediaSharedRuntime/venv/bin/python tools/muse_anh.py <thu-muc> [--txt thumb_02] [--tk acc_11] [--thu]

<thu-muc> là thư mục dự án ảnh: có promt/<ten>.txt (các prompt cách nhau 1 dòng trống).
Ảnh ra ở <thu-muc>/image/<ten>/NNN.png (cùng quy ước với Muse).
--thu: chỉ vẽ prompt đầu tiên còn thiếu (chạy thử).
--tk : chỉ định tài khoản; bỏ trống thì tự chọn tài khoản đang bật, Chrome không bị khoá, còn hạn mức nhiều nhất.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

MUSE_APP = Path.home() / 'MuseVideoParallelStudio'
DATA_ROOT = Path.home() / 'Library' / 'Application Support' / 'MuseVideoParallelStudio'
SETTINGS = DATA_ROOT / 'settings.json'
LOCK_FILE = DATA_ROOT / 'xuong_muse_anh.lock.json'


def muse_gui_running() -> bool:
    return subprocess.run(['pgrep', '-f', 'MuseVideoParallelStudio.*main.py|Python main.py'],
                          capture_output=True).returncode == 0


def profile_locked(aid: str) -> bool:
    return os.path.lexists(DATA_ROOT / 'profiles' / aid / 'SingletonLock')


def used_percent(account: dict) -> float:
    """% đã dùng theo ảnh chụp usage gần nhất (không đọc được → 50, xếp sau tài khoản đã biết còn trống)."""
    usage = account.get('usage_snapshot') or ''
    extra = re.search(r'Token bổ sung: (\d+(?:\.\d+)?)% đã dùng', usage)
    nums = [float(x) for x in re.findall(r'(\d+(?:\.\d+)?)% đã dùng', usage)]
    if extra:
        return float(extra[1])
    return min(nums) if nums else 50.0


def pick_account(accounts: list[dict], wanted: str | None) -> dict:
    from account_picker import account_limit_active
    if wanted:
        acc = next((a for a in accounts if a['id'] == wanted), None)
        if not acc:
            sys.exit(f'Không có tài khoản {wanted}')
        if profile_locked(wanted):
            sys.exit(f'Chrome của {wanted} đang mở (bị khoá), chọn tài khoản khác.')
        return acc
    ok = [a for a in accounts if a.get('enabled', True) and not account_limit_active(a)
          and used_percent(a) < 90 and not profile_locked(a['id'])
          and (DATA_ROOT / 'profiles' / a['id']).is_dir()]
    if not ok:
        sys.exit('Không có tài khoản Muse nào rảnh (đang bật, còn hạn mức, Chrome không bị khoá).')
    return min(ok, key=lambda a: (used_percent(a), a['id']))


# ---------------------------------------------------------------- tải ảnh gốc thay vì ảnh xem trước
RESIZE_KEYS = {'w', 'h', 'width', 'height', 'q', 'quality', 'size', 'resize', 'fit', 'dpr', 'auto',
               'format', 'fm', 'thumb', 'thumbnail', 'preview', 'max_width', 'maxwidth', 's'}


def candidate_urls(src: str, info: dict) -> list[str]:
    """Các đường dẫn có thể là bản lớn hơn của cùng một ảnh (srcset, link bao quanh, URL bỏ tham số thu nhỏ)."""
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, unquote
    out = []
    for u in [info.get('href'), info.get('data_full'), *(info.get('srcset') or [])]:
        if u and not u.startswith('javascript:'):
            out.append(u)
    if not src.startswith(('data:', 'blob:')):
        sp = urlsplit(src)
        q = parse_qsl(sp.query, keep_blank_values=True)
        if sp.path.endswith('/_next/image') or sp.path.endswith('/_vercel/image'):
            inner = dict(q).get('url')
            if inner:
                out.append(unquote(inner) if inner.startswith('http') else f'{sp.scheme}://{sp.netloc}{unquote(inner)}')
        if '/cdn-cgi/image/' in sp.path:
            rest = sp.path.split('/cdn-cgi/image/', 1)[1].split('/', 1)
            if len(rest) == 2:
                out.append(urlunsplit((sp.scheme, sp.netloc, '/' + rest[1], sp.query, '')))
        kept = [(k, v) for k, v in q if k.lower() not in RESIZE_KEYS]
        if len(kept) != len(q):
            out.append(urlunsplit((sp.scheme, sp.netloc, sp.path, urlencode(kept), '')))
        # đuôi kiểu _thumb / -preview / /small/ trong đường dẫn
        p2 = re.sub(r'([_-](thumb|thumbnail|preview|small|medium|sm|md))(?=\.\w+$)', '', sp.path)
        p2 = re.sub(r'/(thumbs?|thumbnails?|previews?|small|medium)/', '/', p2)
        if p2 != sp.path:
            out.append(urlunsplit((sp.scheme, sp.netloc, p2, sp.query, '')))
    seen, res = set(), []
    for u in out:
        if u not in seen and u != src:
            seen.add(u); res.append(u)
    return res


def patch_full_size(BrowserWorker, out_dir: Path):
    """Thay hàm tải ảnh của engine (chỉ trong tiến trình này): thử các nguồn lớn hơn, giữ ảnh nhiều điểm ảnh nhất."""
    import io
    from PIL import Image
    orig = BrowserWorker._fetch_image_bytes

    def size_of(raw):
        try:
            with Image.open(io.BytesIO(raw)) as im:
                return im.size
        except Exception:
            return None

    async def fetch(page, src):
        raw = await orig(page, src)
        best, best_sz, best_from = raw, size_of(raw) or (0, 0), 'ảnh xem trước'
        try:
            info = await page.evaluate(r"""src => {
              const img = [...document.querySelectorAll('img')].find(i => (i.currentSrc || i.src) === src);
              if (!img) return {};
              const a = img.closest('a');
              const ss = (img.srcset || '').split(',').map(x => x.trim().split(/\s+/)[0]).filter(Boolean).reverse();
              return {href: a ? a.href : null, srcset: ss,
                      data_full: img.dataset.full || img.dataset.original || img.dataset.src || null,
                      natural: [img.naturalWidth, img.naturalHeight]};
            }""", src)
        except Exception:
            info = {}
        cands = candidate_urls(src, info or {})
        tried = []
        for u in cands[:8]:
            try:
                r2 = await orig(page, u)
                sz = size_of(r2)
            except Exception as exc:
                tried.append({'url': shape(u), 'loi': str(exc)[:80]}); continue
            tried.append({'url': shape(u), 'size': sz})
            if sz and sz[0] * sz[1] > best_sz[0] * best_sz[1]:
                best, best_sz, best_from = r2, sz, shape(u)
        print(f'· Ảnh: {best_sz[0]}x{best_sz[1]} (nguồn: {best_from}; đã thử {len(tried)} đường dẫn khác)', flush=True)
        if best_sz[0] < 1280:
            print('· CẢNH BÁO: ảnh nhỏ hơn 1280 px ngang. Xem image/<lô>/_nguon_anh.json', flush=True)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / '_nguon_anh.json').write_text(json.dumps(
                {'src': shape(src), 'natural': (info or {}).get('natural'), 'thu': tried,
                 'chon': best_from, 'size': best_sz}, ensure_ascii=False, indent=1), encoding='utf-8')
        except OSError:
            pass
        return best
    BrowserWorker._fetch_image_bytes = staticmethod(fetch)

    # Muse hiện bản nháp nhỏ trước rồi mới thay bằng ảnh gốc (đổi src). Hai hệ quả phải chặn:
    #  1. bắt được bản nháp nhỏ → chờ bản lớn nhất;
    #  2. ảnh CŨ của prompt trước đổi src khi nâng lên bản gốc → bị coi là "ảnh mới" (lỗi 11/12: prompt 2 nhận ảnh của
    #     prompt 1). Chặn bằng dấu vân tay hình (dHash): ảnh giống ảnh đã lưu trong thư mục ra thì bỏ qua, chờ tiếp.
    orig_wait = BrowserWorker._wait_for_new_image

    def dhash(raw):
        try:
            with Image.open(io.BytesIO(raw)) as im:
                g = im.convert('L').resize((17, 16))
                px = list(g.tobytes())
            return sum(1 << i for i in range(256) if px[(i // 16) * 17 + i % 16] > px[(i // 16) * 17 + i % 16 + 1])
        except Exception:
            return None

    def known():
        hs = []
        for f in out_dir.glob('*.png'):
            try:
                h = dhash(f.read_bytes())
                if h is not None:
                    hs.append(h)
            except OSError:
                pass
        return hs

    async def reload_for_full(self, page, selector, h0):
        import asyncio
        try:
            await page.reload(wait_until='domcontentloaded', timeout=60000)
        except Exception as exc:
            print('· Tải lại trang lỗi:', str(exc)[:120], flush=True)
            return None
        best, t = None, time.monotonic()
        while time.monotonic() - t < 45:
            await asyncio.sleep(1.5)
            try:
                cur = await self._fingerprints(page, selector)
            except Exception:
                continue
            for x in sorted(cur, key=lambda x: -((x.get('width') or 0) * (x.get('height') or 0))):
                if (x.get('width') or 0) < 1280 or (best and x['width'] * x['height'] <= best['width'] * best['height']):
                    continue
                try:
                    h = dhash(await orig(page, x['src']))
                except Exception:
                    continue
                if h is not None and bin(h ^ h0).count('1') <= 30:
                    best = x
                    break
            if best:
                print(f"· Đã lấy bản gốc {best['width']}x{best['height']} sau khi tải lại", flush=True)
                return best
        return None

    async def wait_full(self, page, selector, old, timeout_seconds):
        """Chờ ảnh MỚI của prompt vừa gửi, nhận diện theo nội dung hình (không theo src: blob đổi mỗi lần tải lại chat).

        - src có trước khi gửi, hoặc hình giống ảnh đã lưu trong thư mục ra → ảnh cũ, bỏ qua.
        - Muse hiện bản nháp nhỏ rồi thay bằng bản gốc → giữ bản lớn nhất của cùng một hình.
        - Có từ 2 hình mới KHÁC nhau → không đoán, báo lỗi để người dùng chọn (như engine gốc).
        """
        import asyncio
        from engine.browser import AmbiguousImage, SiteBlocked
        seen = {x['src'] for x in old}           # src đã xét
        hs = known()                             # dấu vân tay ảnh cũ: ảnh đã lưu + mọi ảnh có sẵn trong chat
        for x in old:
            try:
                h = dhash(await orig(page, x['src']))
                if h is not None:
                    hs.append(h)
            except Exception:
                pass
        newimgs = []                             # [{hash, best(fingerprint), area, since}]
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout_seconds:
            try:
                cur = await self._fingerprints(page, selector)
            except Exception:
                cur = []
            for x in cur:
                if not x.get('src') or x['src'] in seen:
                    continue
                seen.add(x['src'])
                try:
                    h = dhash(await orig(page, x['src']))
                except Exception:
                    seen.discard(x['src']); continue   # chưa tải được, thử lại vòng sau
                if h is None:
                    continue
                if any(bin(h ^ k).count('1') <= 30 for k in hs):
                    continue                           # ảnh cũ (nạp lại hoặc vừa đổi sang bản gốc)
                if time.monotonic() - t0 < 8:
                    hs.append(h)                       # hiện ra ngay sau khi gửi: chat cũ nạp trễ, không phải ảnh vừa vẽ
                    print('· Bỏ qua 1 ảnh cũ của chat vừa nạp lại', flush=True)
                    continue
                area = (x.get('width') or 0) * (x.get('height') or 0)
                same = next((n for n in newimgs if bin(h ^ n['hash']).count('1') <= 30), None)
                if same:
                    if area > same['area']:
                        same.update(best=x, area=area, since=time.monotonic())
                else:
                    newimgs.append({'hash': h, 'best': x, 'area': area, 'since': time.monotonic()})
            if len(newimgs) > 1:
                raise AmbiguousImage('Có nhiều ảnh mới khác nhau trong cùng cuộc trò chuyện. Cần chọn thủ công.',
                                     [n['best'] for n in newimgs])
            if newimgs:
                n = newimgs[0]
                big = (n['best'].get('width') or 0) >= 1280
                quiet = time.monotonic() - n['since']
                # bản gốc: chờ ổn định 1,5 s. Bản nháp nhỏ: Muse chỉ hiện bản gốc sau khi tải lại trang
                # → chờ 20 s, tải lại chat, tìm đúng hình đó ở bản lớn nhất.
                if big and quiet > 1.5:
                    return n['best']
                if not big and quiet > 20:
                    print(f"· Chỉ có bản nháp {n['best'].get('width')}x{n['best'].get('height')} → tải lại chat để lấy bản gốc…", flush=True)
                    found = await reload_for_full(self, page, selector, n['hash'])
                    if found:
                        return found
                    print('· CẢNH BÁO: không lấy được bản gốc, lưu bản nháp', flush=True)
                    return n['best']
            try:
                body = (await page.locator('body').inner_text(timeout=2000))[:2500].lower()
            except Exception:
                body = ''
            if any(m in body for m in ('verify you are human', 'captcha', 'daily limit reached',
                                       'you have reached your limit', 'quota exceeded', 'too many requests',
                                       'rate limit', '429 too many requests')):
                raise SiteBlocked('Muse báo hạn mức hoặc xác minh. Tạm dừng để xử lý thủ công.')
            await asyncio.sleep(0.6)
        raise TimeoutError('Không nhận thấy ảnh mới của prompt này.')
    BrowserWorker._wait_for_new_image = wait_full

    orig_field = BrowserWorker._wait_for_prompt_field

    async def field_settled(self, page, selector, *args, **kw):
        import asyncio
        field = await orig_field(self, page, selector, *args, **kw)
        sel = (self.config.get('selectors') or {}).get('image') or 'button > img'
        last, still, t = None, 0.0, time.monotonic()
        while time.monotonic() - t < 25 and still < 3:
            try:
                cur = tuple(sorted(x['src'] for x in await self._fingerprints(page, sel)))
            except Exception:
                cur = None
            still = still + 0.5 if cur == last else 0.0
            last = cur
            await asyncio.sleep(0.5)
        return field
    BrowserWorker._wait_for_prompt_field = field_settled


def shape(u: str) -> str:
    """URL rút gọn để ghi log: giữ host/đường dẫn và tên tham số, bỏ giá trị (có thể chứa mã ký)."""
    if u.startswith(('data:', 'blob:')):
        return u[:24] + '…'
    from urllib.parse import urlsplit, parse_qsl
    sp = urlsplit(u)
    return f"{sp.netloc}{sp.path[:120]}" + ('?' + '&'.join(k for k, _ in parse_qsl(sp.query)) if sp.query else '')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('thu_muc')
    ap.add_argument('--txt', help='tên file trong promt/ (không .txt); mặc định: file duy nhất')
    ap.add_argument('--tk', help='id tài khoản, vd acc_11')
    ap.add_argument('--thu', action='store_true', help='chỉ vẽ 1 prompt')
    ap.add_argument('--timeout', type=int, default=600)
    a = ap.parse_args()

    root = Path(a.thu_muc).expanduser().resolve()
    promt = root / 'promt'
    files = sorted(p for p in promt.glob('*.txt') if not p.name.startswith(('.', '~')))
    if a.txt:
        files = [p for p in files if p.stem == a.txt]
    if len(files) != 1:
        sys.exit(f'Cần đúng 1 file prompt trong {promt} (dùng --txt). Thấy: {[p.name for p in files]}')
    src = files[0]

    if LOCK_FILE.exists():
        try:
            info = json.loads(LOCK_FILE.read_text())
            os.kill(int(info['pid']), 0)
            sys.exit(f'Đang có một lượt vẽ ảnh khác chạy (pid {info["pid"]}, {info.get("tk")}).')
        except (OSError, ValueError, KeyError):
            pass

    sys.path.insert(0, str(MUSE_APP))
    from engine.browser import BrowserWorker
    from engine.core import RunOptions, JobJournal

    cfg = json.loads(SETTINGS.read_text(encoding='utf-8'))
    acc = pick_account(cfg['accounts'], a.tk)
    if muse_gui_running():
        print('Lưu ý: Muse đang mở. Đừng mở Chrome của', acc['label'], 'trong Muse khi đang vẽ ảnh.')

    sel = dict(cfg.get('selectors') or {})
    sel.setdefault('image', 'button > img')
    config = {'url': cfg.get('url') or 'https://muse.ai/', 'selectors': sel}

    out = root / 'image' / src.stem
    opts = RunOptions(file_path=src, output_root=out, direct_folder=True, media_type='image',
                      max_retries=1, timeout_seconds=a.timeout, pause_seconds=5)
    j = JobJournal(opts)
    pending = j.pending_indices()
    print(f'Tài khoản: {acc["label"]} ({acc["id"]}, ~{used_percent(acc):.0f}% đã dùng)')
    print(f'Prompt: {src} → {out}  · còn {len(pending)}/{len(j.prompts)} ảnh' + (' · CHẠY THỬ 1 ảnh' if a.thu else ''))
    if not pending:
        print('Đã đủ ảnh.'); return

    LOCK_FILE.write_text(json.dumps({'pid': os.getpid(), 'tk': acc['id'], 'thu_muc': str(root)}))
    done = threading.Event()
    errors: list[str] = []

    def on_event(event, payload):
        if event == 'log':
            print('·', payload, flush=True)
        elif event == 'error':
            errors.append(str(payload)); print('LỖI:', payload, flush=True)
        elif event == 'job_phase' and isinstance(payload, dict):
            print(f'  [{payload.get("job_id")}] {payload.get("phase")}', flush=True)
        elif event == 'action_finished' and isinstance(payload, dict) and payload.get('action') in ('run', 'test'):
            done.set()

    import signal

    def _term(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _term)   # nút Dừng trên web gửi SIGTERM → dừng gọn, đóng Chrome

    patch_full_size(BrowserWorker, out)
    w = BrowserWorker(DATA_ROOT, config, on_event)
    try:
        w.send('test' if a.thu else 'run', {'options': opts, 'accounts': [acc]})
        while not done.wait(1):
            if not w.worker.is_alive():
                break
    except KeyboardInterrupt:
        w.send('stop')
    finally:
        w.send('quit')
        w.worker.join(60)
        try:
            LOCK_FILE.unlink()
        except OSError:
            pass

    j = JobJournal(opts)
    ok = [i + 1 for i, st in enumerate(j.status) if st['state'] == 'done']
    print(f'KẾT QUẢ: {len(ok)}/{len(j.prompts)} ảnh xong {ok} · thư mục {out}')
    review = out / 'can_kiem_tra'
    if review.exists():
        print(f'Có ảnh cần xem tay: {review}')
    sys.exit(1 if errors and not ok else 0)


if __name__ == '__main__':
    main()
