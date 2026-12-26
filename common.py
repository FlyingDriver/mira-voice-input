#!/usr/bin/env python3
import os
import sys
import json
import shutil
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TRANSCRIBE = os.path.join(HERE, 'transcribe.mjs')
CONFIG_PATH = os.path.expanduser('~/.config/mira-voice-mic.json')
DEFAULT_CFG = {'right': 262, 'bottom': 78, 'dx': 0, 'dy': 0}
if sys.platform.startswith('linux'):
    DEFAULT_CFG = {'right': 155, 'bottom': 40, 'dx': 0, 'dy': 0}
LOCK_PATH = os.path.join(os.path.dirname(CONFIG_PATH), 'mira-voice-mic.lock')
LOG_PATH = os.path.join(HERE, 'voice-mic.log')


def log(msg):
    try:
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + str(msg) + '\n')
    except Exception:
        pass


def load_cfg():
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict):
            return {k: int(data.get(k, DEFAULT_CFG[k])) for k in DEFAULT_CFG}
    except Exception:
        pass
    return dict(DEFAULT_CFG)


def save_cfg(cfg):
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _js_runtime():
    node = shutil.which('node')
    if node:
        return [node], None
    candidates = []
    if sys.platform == 'win32':
        local = os.environ.get('LOCALAPPDATA', '')
        pfiles = os.environ.get('ProgramFiles', '')
        for base in (local, pfiles):
            if not base:
                continue
            candidates.append(os.path.join(base, 'Programs', 'Mira', 'Mira.exe'))
            candidates.append(os.path.join(base, 'Mira', 'Mira.exe'))
    elif sys.platform.startswith('linux'):
        candidates.append('/opt/Mira/mirasim-desktop.bin')
    for exe in candidates:
        if os.path.isfile(exe):
            env = dict(os.environ)
            env['ELECTRON_RUN_AS_NODE'] = '1'
            return [exe], env
    return None, None


def transcribe(raw_path, timeout=90):
    cmd, env = _js_runtime()
    if not cmd:
        return {'ok': False, 'error': '找不到 node 或 Mira 程序，无法运行语音识别'}
    kwargs = {'capture_output': True, 'text': True, 'timeout': timeout, 'env': env}
    if sys.platform == 'win32':
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        res = subprocess.run(cmd + [TRANSCRIBE, raw_path], **kwargs)
        out = (res.stdout or '').strip()
        if out:
            return json.loads(out.splitlines()[-1])
        if res.stderr:
            return {'ok': False, 'error': res.stderr.strip()[:200]}
    except Exception as exc:
        return {'ok': False, 'error': str(exc)}
    return {'ok': False, 'error': '识别失败'}


def mira_runtime_running():
    home = (os.environ.get('MIRASIM_HOME') or '').strip() or os.path.expanduser('~/.mirasim')
    run_dir = os.path.join(home, 'run')
    try:
        for name in os.listdir(run_dir):
            if name.startswith('local-') and name.endswith('.token'):
                return True
    except Exception:
        pass
    return False


def acquire_single_instance():
    try:
        os.makedirs(os.path.dirname(LOCK_PATH), exist_ok=True)
        f = open(LOCK_PATH, 'w')
    except Exception:
        return None
    try:
        if sys.platform == 'win32':
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception:
        try:
            f.close()
        except Exception:
            pass
        return None
    try:
        f.write(str(os.getpid()))
        f.flush()
    except Exception:
        pass
    return f
