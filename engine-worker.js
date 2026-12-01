let runtime;
const progress = message => self.postMessage({ progress: message });
async function startEngine() {
  progress('首次使用正在加载绘图引擎和中文字体，请稍候；图片不会上传。');
  importScripts('runtime/pyodide.js');
  const python = await loadPyodide({ indexURL: new URL('runtime/', self.location.href).href });
  await python.loadPackage(['numpy', 'pillow']);
  const assets = ['scripts/make_bead_pattern.py', 'assets/palettes/mard221.json', 'assets/palettes/mard221_red_black.json', 'fonts/Regular.otf', 'fonts/Bold.otf'];
  await Promise.all(assets.map(async asset => {
    const response = await fetch(`engine/${asset}`);
    if (!response.ok) throw new Error('绘图资源加载失败，请检查网络后重试。');
    const path = `/engine/${asset}`;
    python.FS.mkdirTree(path.substring(0, path.lastIndexOf('/')));
    python.FS.writeFile(path, new Uint8Array(await response.arrayBuffer()));
  }));
  python.FS.mkdirTree('/job');
  return python;
}
self.onmessage = async ({ data }) => {
  try {
    runtime ||= startEngine().catch(error => { runtime = null; throw error; });
    const python = await runtime;
    python.FS.writeFile('/job/input', new Uint8Array(data.image));
    python.globals.set('config_json', JSON.stringify(data.config));
    progress('正在识别主体、匹配色号并绘制完整图纸，大规格需要更长时间…');
    const summary = JSON.parse(await python.runPythonAsync(`
import contextlib, io, json, runpy, sys, gc
from PIL import Image
c = json.loads(config_json)
if c['palette'] == 'mard221_red_black':
    c['maxColors'] = '2'
    c['economyColors'] = '2'
with Image.open('/job/input') as check:
    if check.width * check.height > 28_000_000:
        raise ValueError('图片超过 2800 万像素，请先缩小图片。')
args = ['/engine/scripts/make_bead_pattern.py', '/job/input', '/job/拼豆图纸.png',
    '--grid', c['grid'], '--bead-mm', '2.6', '--max-colors', c['maxColors'],
    '--minimum-max-colors', c['economyColors'], '--auto-max-cm', c['maxCm'],
    '--white-threshold', '240' if c['removeWhite'] == 'true' else '256',
    '--rare-color-min', '8' if c['clearEdges'] == 'true' else '5',
    '--title', c['title'] or '我的拼豆图纸', '--locale', 'zh',
    '--palette', '/engine/assets/palettes/' + c['palette'] + '.json',
    '--font', '/engine/fonts/Regular.otf', '--font-bold', '/engine/fonts/Bold.otf']
if c['includeEconomy'] != 'true':
    args.append('--no-include-minimum-version')
sys.argv = args
captured = io.StringIO()
with contextlib.redirect_stdout(captured):
    runpy.run_path(args[0], run_name='__main__')
captured.getvalue()
`));
    const primary = python.FS.readFile(summary.output);
    const economy = summary.minimum_52_version ? python.FS.readFile(summary.minimum_52_version.output) : null;
    const colorTable = JSON.parse(python.FS.readFile(`/engine/assets/palettes/${data.config.palette}.json`, { encoding: 'utf8' })).colors;
    self.postMessage({ summary, primary, economy, colorTable }, economy ? [primary.buffer, economy.buffer] : [primary.buffer]);
    for (const name of python.FS.readdir('/job')) if (name !== '.' && name !== '..') python.FS.unlink(`/job/${name}`);
    python.runPython('gc.collect()');
  } catch (error) {
    const lastLine = String(error.message || error).trim().split('\n').filter(Boolean).pop();
    self.postMessage({ error: `生成未完成：${lastLine}` });
  }
};
