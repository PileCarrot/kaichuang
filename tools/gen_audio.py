#!/usr/bin/env python3
"""给「开窗」早报生成配音。

用法：python3 tools/gen_audio.py [YYYYMMDD] [--dry]
  - 默认读 data/brief.json；给出日期则读 data/briefs/YYYYMMDD.json
  - 用豆包语音（火山引擎）逐段合成，拼成一个 m4a，记录每段开始的秒数
  - 音频放进 ~/Documents/kaichuang-audio（单独的仓库，只保留最近 7 天，历史每天覆盖），推送
  - 把 audio / marks / dur 写回早报 JSON（不提交主仓库，由调用者提交）
  --dry：用 macOS 自带的 say 合成，只用于测试流程，不推送

密钥放在 ~/.kaichuang-tts.env（不在任何仓库里），格式：
  VOLC_APPID=...
  VOLC_TOKEN=...
  VOLC_VOICE=...   音色 ID，在火山引擎控制台的音色列表里复制
  VOLC_CLUSTER=volcano_tts
  VOLC_SPEED=1.0
"""
import base64, json, os, re, subprocess, sys, tempfile, time, uuid, wave, urllib.request
from datetime import datetime, timedelta

REPO = os.path.expanduser('~/Documents/kaichuang')
AUDIO_REPO = os.path.expanduser('~/Documents/kaichuang-audio')
AUDIO_URL = 'https://pilecarrot.github.io/kaichuang-audio/'
ENV = os.path.expanduser('~/.kaichuang-tts.env')
RATE = 24000          # 采样率，16 bit 单声道
GAP = 0.6             # 段落之间留白秒数
KEEP_DAYS = 7


def load_env():
    cfg = {}
    if os.path.exists(ENV):
        for line in open(ENV, encoding='utf-8'):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                cfg[k.strip()] = v.strip().strip('"\'')
    return cfg


def chunks(text, limit=280):
    """按句子切成不超过 limit 字的片段（接口单次上限约 1024 字节）。"""
    parts = re.split(r'(?<=[。！？；…])', text)
    out, cur = [], ''
    for p in parts:
        while len(p) > limit:          # 超长句子再按逗号或硬切
            k = max(p.rfind('，', 0, limit), p.rfind(',', 0, limit))
            k = k + 1 if k > 0 else limit
            if cur:
                out.append(cur); cur = ''
            out.append(p[:k]); p = p[k:]
        if len(cur) + len(p) > limit and cur:
            out.append(cur); cur = ''
        cur += p
    if cur.strip():
        out.append(cur)
    return [c for c in out if c.strip()]


def volc(text, cfg):
    body = {
        'app': {'appid': cfg['VOLC_APPID'], 'token': 'access_token', 'cluster': cfg.get('VOLC_CLUSTER', 'volcano_tts')},
        'user': {'uid': 'kaichuang'},
        'audio': {'voice_type': cfg['VOLC_VOICE'], 'encoding': 'pcm', 'rate': RATE,
                  'speed_ratio': float(cfg.get('VOLC_SPEED', '1.0'))},
        'request': {'reqid': str(uuid.uuid4()), 'text': text, 'operation': 'query'},
    }
    req = urllib.request.Request('https://openspeech.bytedance.com/api/v1/tts',
                                 data=json.dumps(body).encode(), method='POST',
                                 headers={'Content-Type': 'application/json',
                                          'Authorization': 'Bearer;' + cfg['VOLC_TOKEN']})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                res = json.load(r)
            if res.get('code') == 3000 and res.get('data'):
                return base64.b64decode(res['data'])
            raise RuntimeError(f"配音接口返回 {res.get('code')}: {res.get('message')}")
        except urllib.error.HTTPError as e:
            msg = e.read().decode('utf-8', 'replace')[:300]
            err = RuntimeError(f'HTTP {e.code}: {msg}')
        except Exception as e:  # noqa
            err = e
        time.sleep(2 * (attempt + 1))
    raise err


def say(text, cfg):
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, 'x.wav')
        subprocess.run(['say', '-v', 'Tingting', '-o', f, f'--data-format=LEI16@{RATE}', text], check=True)
        with wave.open(f) as w:
            return w.readframes(w.getnframes())


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    dry = '--dry' in sys.argv
    cfg = load_env()
    if not dry:
        missing = [k for k in ('VOLC_APPID', 'VOLC_TOKEN', 'VOLC_VOICE') if not cfg.get(k)]
        if missing:
            sys.exit('缺少配音密钥：' + '、'.join(missing) + f'（填在 {ENV}）')
    synth = say if dry else volc

    path = os.path.join(REPO, 'data/briefs', args[0] + '.json') if args else os.path.join(REPO, 'data/brief.json')
    brief = json.load(open(path, encoding='utf-8'))
    bid = str(brief['id'])

    pcm, marks = bytearray(), []
    silence = b'\x00\x00' * int(RATE * GAP)
    for p in brief['paras']:
        text = p if isinstance(p, str) else ((p.get('h') + '。' if p.get('h') else '') + p['text'])
        marks.append(round(len(pcm) / 2 / RATE, 2))
        for c in chunks(text):
            pcm += synth(c, cfg)
        pcm += silence
    dur = round(len(pcm) / 2 / RATE, 1)

    with tempfile.TemporaryDirectory() as d:
        wav = os.path.join(d, 'a.wav')
        with wave.open(wav, 'wb') as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(bytes(pcm))
        out = os.path.join(d, bid + '.m4a')
        subprocess.run(['afconvert', '-f', 'm4af', '-d', 'aac', '-b', '48000', wav, out], check=True)
        if dry:
            dst = os.path.join(REPO, '..', 'kaichuang-dry-' + bid + '.m4a')
            os.replace(out, dst)
            print(json.dumps({'dry': os.path.abspath(dst), 'dur': dur, 'marks': marks}, ensure_ascii=False))
            return
        os.makedirs(AUDIO_REPO, exist_ok=True)
        os.replace(out, os.path.join(AUDIO_REPO, bid + '.m4a'))

    # 只保留最近 KEEP_DAYS 天的音频
    cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).strftime('%Y%m%d')
    for f in os.listdir(AUDIO_REPO):
        if re.fullmatch(r'\d{8}\.m4a', f) and f[:8] < cutoff:
            os.remove(os.path.join(AUDIO_REPO, f))
    open(os.path.join(AUDIO_REPO, '.nojekyll'), 'w').close()

    # 音频仓库不留历史：每次重建一个只有一个提交的 main 并强推
    g = lambda *a: subprocess.run(['git', '-C', AUDIO_REPO, *a], check=True, capture_output=True)
    g('checkout', '--orphan', 'tmp')
    g('add', '-A')
    g('commit', '-m', '早报音频 ' + bid)
    subprocess.run(['git', '-C', AUDIO_REPO, 'branch', '-D', 'main'], capture_output=True)
    g('branch', '-m', 'main')
    g('push', '-f', 'origin', 'main')

    brief.update({'audio': AUDIO_URL + bid + '.m4a', 'marks': marks, 'dur': dur})
    targets = {path, os.path.join(REPO, 'data/briefs', bid + '.json')}
    latest = json.load(open(os.path.join(REPO, 'data/brief.json'), encoding='utf-8'))
    if str(latest.get('id')) == bid:
        targets.add(os.path.join(REPO, 'data/brief.json'))
    for t in targets:
        with open(t, 'w', encoding='utf-8') as f:
            json.dump(brief, f, ensure_ascii=False, indent=1)
        json.load(open(t, encoding='utf-8'))
    print(f'已生成 {bid}.m4a，时长 {int(dur // 60)} 分 {int(dur % 60)} 秒')


if __name__ == '__main__':
    main()
