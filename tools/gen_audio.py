#!/usr/bin/env python3
"""给「开窗」早报生成配音。

用法：python3 tools/gen_audio.py [YYYYMMDD] [--dry]
  - 默认读 data/brief.json；给出日期则读 data/briefs/YYYYMMDD.json
  - 用豆包语音（火山引擎）逐段合成，拼成一个 m4a，记录每段开始的秒数
  - 音频放进 ~/Documents/kaichuang-audio（单独的仓库，只保留最近 7 天，历史每天覆盖），推送
  - 把 audio / marks / dur 写回早报 JSON（不提交主仓库，由调用者提交）
  --dry：用 macOS 自带的 say 合成，只用于测试流程，不推送

密钥放在 ~/.kaichuang-tts.env（不在任何仓库里），格式：
  VOLC_API_KEY=...   豆包语音新版控制台的 API Key
  VOLC_VOICE=multi_male_m191_v3_uranus_bigtts   音色 ID（云舟 3.0）
  VOLC_SPEED=1.0     语速 0.5–2.0
"""
import base64, json, os, re, subprocess, sys, tempfile, time, uuid, wave, urllib.request, urllib.parse, urllib.error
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


def chunks(text, limit=1500):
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
    """豆包语音合成大模型 3.0，HTTP 流式（JSONL 事件，audio 为 base64）。"""
    voice = cfg['VOLC_VOICE']
    body = {
        'text': text,
        'model_id': 'doubao-seed-tts-3.0',
        'output_format': {'format': 'pcm', 'sample_rate': RATE},
        'voice_settings': {'speed': float(cfg.get('VOLC_SPEED', '1.0'))},
    }
    url = 'https://voice.cn-beijing.volces.com/api/v3/text-to-speech/' + urllib.parse.quote(voice, safe='') + '/streaming'
    # 用系统自带的 curl 发请求：它走 macOS 钥匙串的证书，网络环境有代理或自签根证书时也能用
    err = None
    with tempfile.TemporaryDirectory() as d:
        hdr = os.path.join(d, 'h')
        with open(hdr, 'w') as f:
            f.write('Content-Type: application/json\nX-Api-Key: ' + cfg['VOLC_API_KEY'] + '\n')
        os.chmod(hdr, 0o600)
        for attempt in range(3):
            r = subprocess.run(['curl', '-sS', '-N', '--max-time', '180', '-w', '\n__HTTP__%{http_code}', '-H', '@' + hdr,
                                '-H', 'X-Request-Id: ' + str(uuid.uuid4()), '--data-binary', '@-', url],
                               input=json.dumps(body, ensure_ascii=False).encode(), capture_output=True)
            out = r.stdout.decode('utf-8', 'replace')
            code = out.rsplit('__HTTP__', 1)[-1].strip() if '__HTTP__' in out else '000'
            out = out.rsplit('__HTTP__', 1)[0]
            if r.returncode != 0:
                err = RuntimeError('网络请求失败：' + r.stderr.decode('utf-8', 'replace')[:200])
            elif code != '200':
                err = RuntimeError(f'配音接口返回 HTTP {code}：' + out[:300])
                if code in ('400', '401', '403', '404'):
                    raise err
            else:
                pcm, done = bytearray(), False
                for line in out.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    ev = json.loads(line)
                    if ev.get('event') == 'audio' and ev.get('audio'):
                        pcm += base64.b64decode(ev['audio'])
                    elif ev.get('event') == 'final':
                        done = True
                    elif ev.get('event') == 'error' or 'error' in ev:
                        raise RuntimeError('配音接口出错：' + json.dumps(ev.get('error', ev), ensure_ascii=False)[:300])
                if pcm and done:
                    return bytes(pcm)
                err = RuntimeError('配音接口没有返回完整音频')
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
        missing = [k for k in ('VOLC_API_KEY',) if not cfg.get(k)]
        if missing:
            sys.exit('缺少配音密钥：' + '、'.join(missing) + f'（填在 {ENV}）')
    synth = say if dry else volc
    # 多个声音按天轮换：VOLC_VOICES=名字:音色ID,名字:音色ID,...
    voice_name = ''
    if not dry and cfg.get('VOLC_VOICES'):
        pairs = [v.split(':', 1) for v in cfg['VOLC_VOICES'].split(',') if ':' in v]
        if pairs:
            day = datetime.now().toordinal()
            voice_name, cfg['VOLC_VOICE'] = [x.strip() for x in pairs[day % len(pairs)]]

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
    for attempt in range(3):   # 网络偶尔抖动，重试几次
        r = subprocess.run(['git', '-C', AUDIO_REPO, 'push', '-f', 'origin', 'main'], capture_output=True)
        if r.returncode == 0:
            break
        time.sleep(5 * (attempt + 1))
    else:
        sys.exit('音频推送失败：' + r.stderr.decode('utf-8', 'replace')[-300:])

    brief.update({'audio': AUDIO_URL + bid + '.m4a?v=' + str(int(time.time())), 'marks': marks, 'dur': dur, 'voice': voice_name})
    targets = {path, os.path.join(REPO, 'data/briefs', bid + '.json')}
    latest = json.load(open(os.path.join(REPO, 'data/brief.json'), encoding='utf-8'))
    if str(latest.get('id')) == bid:
        targets.add(os.path.join(REPO, 'data/brief.json'))
    for t in targets:
        with open(t, 'w', encoding='utf-8') as f:
            json.dump(brief, f, ensure_ascii=False, indent=1)
        json.load(open(t, encoding='utf-8'))
    print(f'已生成 {bid}.m4a（{voice_name or cfg.get("VOLC_VOICE")}），时长 {int(dur // 60)} 分 {int(dur % 60)} 秒')


if __name__ == '__main__':
    main()
