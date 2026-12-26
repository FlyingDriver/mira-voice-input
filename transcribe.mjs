import { createRequire } from 'node:module';
import path from 'node:path';
import fs from 'node:fs';
import os from 'node:os';

const RATE = 16000;
const HOME = process.env.MIRASIM_HOME || path.join(os.homedir(), '.mirasim');
const VOICE = path.join(HOME, 'voice');

function runtimeDir() {
  const candidates = [];
  try {
    for (const name of fs.readdirSync(VOICE)) {
      if (name.startsWith('runtime-')) candidates.push(path.join(VOICE, name, 'node_modules'));
    }
  } catch {}
  candidates.push(path.join(VOICE, 'runtime-1', 'node_modules'));
  for (const dir of candidates) {
    try {
      if (fs.existsSync(path.join(dir, 'sherpa-onnx', 'package.json'))) return dir;
    } catch {}
  }
  throw new Error('Mira 本机语音运行时未安装（~/.mirasim/voice/runtime-*）');
}

function modelId() {
  try {
    const settings = JSON.parse(fs.readFileSync(path.join(HOME, 'chat', 'talk-settings.json'), 'utf8'));
    if (settings?.engine?.kind === 'local' && typeof settings.engine.model === 'string') return settings.engine.model;
  } catch {}
  try {
    const dirs = fs.readdirSync(path.join(VOICE, 'models')).filter((d) => fs.existsSync(path.join(VOICE, 'models', d, 'ok.json')));
    if (dirs.length) return dirs[0];
  } catch {}
  return null;
}

function pick(dir, pattern) {
  const name = fs.readdirSync(dir).find((f) => pattern.test(f));
  if (!name) throw new Error('模型文件缺失: ' + pattern);
  return path.join(dir, name);
}

function getRecognizer() {
  const runtime = runtimeDir();
  const require = createRequire(path.join(runtime, 'noop.js'));
  const sherpa = require('sherpa-onnx');
  const id = modelId();
  if (!id) throw new Error('没有可用的本机语音模型');
  const dir = path.join(VOICE, 'models', id);
  const tokens = path.join(dir, 'tokens.txt');
  const mc = { tokens, numThreads: 1, debug: 0 };
  const files = fs.readdirSync(dir);
  if (files.some((f) => /joiner.*\.onnx$/i.test(f))) {
    mc.transducer = {
      encoder: pick(dir, /^encoder.*\.onnx$/i),
      decoder: pick(dir, /^decoder.*\.onnx$/i),
      joiner: pick(dir, /^joiner.*\.onnx$/i),
    };
  } else if (id.startsWith('whisper')) {
    mc.whisper = {
      encoder: pick(dir, /encoder.*\.onnx$/i),
      decoder: pick(dir, /decoder.*\.onnx$/i),
      language: '',
      task: 'transcribe',
      tailPaddings: -1,
    };
  } else if (id.startsWith('paraformer')) {
    mc.paraformer = { model: pick(dir, /model.*\.onnx$/i) };
  } else {
    mc.senseVoice = { model: pick(dir, /model.*\.onnx$/i), language: '', useInverseTextNormalization: 1 };
  }
  return sherpa.createOfflineRecognizer({ modelConfig: mc, decodingMethod: 'greedy_search' });
}

function main() {
  const file = process.argv[2];
  if (!file) return { ok: false, error: 'missing audio file' };
  const pcm = fs.readFileSync(file);
  const n = Math.floor(pcm.length / 2);
  if (n < RATE * 0.2) return { ok: false, error: '录得太短了' };
  const samples = new Float32Array(n);
  let sum = 0;
  for (let i = 0; i < n; i++) {
    const v = pcm.readInt16LE(i * 2) / 32768;
    samples[i] = v;
    sum += v * v;
  }
  if (Math.sqrt(sum / n) < 0.0015) return { ok: false, error: '没有录到声音' };
  const rec = getRecognizer();
  const stream = rec.createStream();
  try {
    stream.acceptWaveform(RATE, samples);
    rec.decode(stream);
    const text = String(rec.getResult(stream).text || '').trim();
    if (!text) return { ok: false, error: '没有识别到语音' };
    return { ok: true, text };
  } finally {
    try { stream.free(); } catch {}
  }
}

try {
  process.stdout.write(JSON.stringify(main()) + '\n');
} catch (err) {
  process.stdout.write(JSON.stringify({ ok: false, error: String(err?.message || err) }) + '\n');
  process.exitCode = 1;
}
