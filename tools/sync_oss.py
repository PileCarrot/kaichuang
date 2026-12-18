#!/usr/bin/env python3
"""把开窗网站（和配音）同步到阿里云 OSS，给国内访问用。

只上传有变化的文件（按 MD5 比较），不删除 OSS 上多出来的旧配音以外的文件。
配音只保留最近 KEEP_DAYS 天。

环境变量：
  OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET   RAM 子账号的 AccessKey（只给这个 Bucket 的读写权限）
  OSS_BUCKET     Bucket 名
  OSS_ENDPOINT   例如 https://oss-cn-hongkong.aliyuncs.com
用法：
  python3 tools/sync_oss.py [--audio 配音文件夹] [--dry]
"""
import argparse, base64, hashlib, mimetypes, os, re, sys
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE_FILES = ['index.html', 'manifest.json', 'feed.json', 'FEED.md', 'README.md', 'sources.json',
              'icon-180.png', 'icon-192.png', 'icon-512.png']
KEEP_DAYS = 7
TYPES = {'.json': 'application/json; charset=utf-8', '.html': 'text/html; charset=utf-8',
         '.md': 'text/markdown; charset=utf-8', '.m4a': 'audio/mp4', '.png': 'image/png'}


def plan(audio_dir):
    files = [(f, os.path.join(ROOT, f)) for f in SITE_FILES if os.path.exists(os.path.join(ROOT, f))]
    for base, _, names in os.walk(os.path.join(ROOT, 'data')):
        for n in names:
            if n.endswith('.json'):
                p = os.path.join(base, n)
                files.append((os.path.relpath(p, ROOT), p))
    if audio_dir and os.path.isdir(audio_dir):
        cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).strftime('%Y%m%d')
        for n in sorted(os.listdir(audio_dir)):
            if re.fullmatch(r'\d{8}\.m4a', n) and n[:8] >= cutoff:
                files.append(('audio/' + n, os.path.join(audio_dir, n)))
    return files


def headers(key):
    ext = os.path.splitext(key)[1]
    h = {'Content-Type': TYPES.get(ext) or mimetypes.guess_type(key)[0] or 'application/octet-stream'}
    # 页面和数据每天都变，不让浏览器和 CDN 长期缓存；配音和图标可以缓存
    h['Cache-Control'] = 'public, max-age=86400' if ext in ('.m4a', '.png') else 'no-cache'
    return h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--audio', help='配音文件夹（里面是 YYYYMMDD.m4a）')
    ap.add_argument('--dry', action='store_true', help='只列出要上传的文件')
    a = ap.parse_args()
    files = plan(a.audio)
    if a.dry:
        for k, p in files:
            print(k, headers(k)['Content-Type'])
        print(f'共 {len(files)} 个文件')
        return

    need = ['OSS_ACCESS_KEY_ID', 'OSS_ACCESS_KEY_SECRET', 'OSS_BUCKET', 'OSS_ENDPOINT']
    miss = [k for k in need if not os.environ.get(k)]
    if miss:
        sys.exit('缺少环境变量：' + '、'.join(miss))
    import oss2
    bucket = oss2.Bucket(oss2.Auth(os.environ['OSS_ACCESS_KEY_ID'], os.environ['OSS_ACCESS_KEY_SECRET']),
                         os.environ['OSS_ENDPOINT'], os.environ['OSS_BUCKET'])
    up = 0
    for key, path in files:
        data = open(path, 'rb').read()
        md5 = hashlib.md5(data).hexdigest().upper()
        try:
            if bucket.head_object(key).etag.strip('"').upper() == md5:
                continue
        except oss2.exceptions.NotFound:
            pass
        h = headers(key)
        h['Content-MD5'] = base64.b64encode(hashlib.md5(data).digest()).decode()
        bucket.put_object(key, data, headers=h)
        up += 1
        print('上传', key)

    # 清理过期配音
    cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).strftime('%Y%m%d')
    for obj in oss2.ObjectIterator(bucket, prefix='audio/'):
        m = re.fullmatch(r'audio/(\d{8})\.m4a', obj.key)
        if m and m[1] < cutoff:
            bucket.delete_object(obj.key)
            print('删除过期配音', obj.key)
    print(f'完成，上传 {up} 个，共 {len(files)} 个文件')


if __name__ == '__main__':
    main()
