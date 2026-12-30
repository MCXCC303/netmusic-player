import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { setTimeout as sleep } from 'node:timers/promises';

const CHROME = '/usr/bin/chromium';
const PORT = process.env.CDP_PORT || '9333';

export async function launchChromium({ width = 1440, height = 900, colorScheme = 'dark', userDataDir = null, port = PORT } = {}) {
  const args = [
    '--headless=new',
    '--remote-debugging-port=' + port,
    '--remote-allow-origins=*',
    '--no-sandbox',
    '--disable-gpu',
    '--disable-dev-shm-usage',
    '--no-first-run',
    '--no-default-browser-check',
    '--hide-scrollbars',
    '--disable-extensions',
    '--disable-background-networking',
    '--mute-audio',
    '--autoplay-policy=no-user-gesture-required',
    '--window-size=' + width + ',' + height,
    '--user-data-dir=' + (userDataDir || '/home/thf/Programme/Web/NetMusic-Player/web/.tmp/chrome-' + port),
    'about:blank',
  ];
  const proc = spawn(CHROME, args, { stdio: ['ignore', 'ignore', 'pipe'] });
  let wsUrl = null;
  for (let i = 0; i < 80; i += 1) {
    try {
      const res = await fetch('http://127.0.0.1:' + port + '/json/list');
      const targets = await res.json();
      const page = targets.find((t) => t.type === 'page');
      if (page && page.webSocketDebuggerUrl) {
        wsUrl = page.webSocketDebuggerUrl;
        break;
      }
    } catch {
      /* not ready */
    }
    await sleep(150);
  }
  if (!wsUrl) {
    proc.kill('SIGKILL');
    throw new Error('Chromium CDP did not start on port ' + port);
  }
  const ws = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', () => resolve(), { once: true });
    ws.addEventListener('error', (e) => reject(new Error('ws error')), { once: true });
  });
  let nextId = 1;
  const pending = new Map();
  const consoleErrors = [];
  const exceptions = [];
  const failedRequests = [];
  const httpErrors = [];
  ws.addEventListener('message', (event) => {
    const msg = JSON.parse(typeof event.data === 'string' ? event.data : event.data.toString());
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(msg.error.message || JSON.stringify(msg.error)));
      else resolve(msg.result);
      return;
    }
    if (msg.method === 'Runtime.consoleAPICalled') {
      if (msg.params.type === 'error' || msg.params.type === 'warning') {
        const text = (msg.params.args || []).map((a) => a.value ?? a.description ?? '').join(' ');
        consoleErrors.push({ type: msg.params.type, text });
      }
    }
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params.exceptionDetails;
      exceptions.push(d.exception?.description || d.text || 'exception');
    }
    if (msg.method === 'Network.responseReceived') {
      const r = msg.params.response;
      if (r.status >= 400) httpErrors.push({ status: r.status, url: r.url });
    }
    if (msg.method === 'Network.loadingFailed') {
      const p = msg.params;
      if (!p.canceled) failedRequests.push({ error: p.errorText, type: p.type });
    }
  });
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = nextId++;
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });

  await send('Page.enable');
  await send('Runtime.enable');
  await send('Network.enable');
  await send('Page.bringToFront');
  try {
    await send('Emulation.setFocusEmulationEnabled', { enabled: true });
  } catch {
    /* optional */
  }
  try {
    await send('Browser.grantPermissions', {
      origin: 'http://127.0.0.1:1945',
      permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite'],
    });
  } catch {
    /* optional */
  }
  await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width < 600 });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: colorScheme }] });

  async function evaluate(expression, { awaitPromise = true } = {}) {
    const result = await send('Runtime.evaluate', {
      expression,
      awaitPromise,
      returnByValue: true,
      userGesture: true,
    });
    if (result.exceptionDetails) {
      throw new Error('Eval error: ' + (result.exceptionDetails.exception?.description || result.exceptionDetails.text));
    }
    return result.result.value;
  }

  async function navigate(url) {
    await send('Page.navigate', { url });
    for (let i = 0; i < 100; i += 1) {
      await sleep(80);
      try {
        const state = await evaluate('document.readyState', { awaitPromise: false });
        if (state === 'complete') break;
      } catch {
        /* navigating */
      }
    }
    await sleep(350);
  }

  async function screenshot(filePath, { fullPage = false } = {}) {
    let params = { format: 'png', captureBeyondViewport: false };
    if (fullPage) {
      const metrics = await send('Page.getLayoutMetrics');
      const w = Math.ceil(metrics.cssContentSize.width);
      const h = Math.ceil(metrics.cssContentSize.height);
      params = { format: 'png', captureBeyondViewport: true, clip: { x: 0, y: 0, width: w, height: Math.min(h, 6000), scale: 1 } };
    }
    const shot = await send('Page.captureScreenshot', params);
    mkdirSync(filePath.substring(0, filePath.lastIndexOf('/')), { recursive: true });
    writeFileSync(filePath, Buffer.from(shot.data, 'base64'));
  }

  async function setViewport(w, h, { mobile = false, colorScheme = null } = {}) {
    await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile });
    if (colorScheme) {
      await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: colorScheme }] });
    }
    await sleep(250);
  }

  async function waitFor(selector, timeout = 8000) {
    const start = Date.now();
    while (Date.now() - start < timeout) {
      const found = await evaluate('Boolean(document.querySelector(' + JSON.stringify(selector) + '))', { awaitPromise: false });
      if (found) return true;
      await sleep(100);
    }
    throw new Error('waitFor timeout: ' + selector);
  }

  async function click(selector) {
    const ok = await evaluate(
      '(function(){var el=document.querySelector(' + JSON.stringify(selector) + '); if(!el) return false; el.click(); return true;})()',
      { awaitPromise: false },
    );
    if (!ok) throw new Error('click: not found ' + selector);
    await sleep(160);
  }

  async function setValue(selector, value) {
    const ok = await evaluate(
      '(function(){var el=document.querySelector(' + JSON.stringify(selector) + '); if(!el) return false;' +
        'var proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;' +
        'var setter = Object.getOwnPropertyDescriptor(proto, "value").set;' +
        'setter.call(el, ' + JSON.stringify(value) + ');' +
        'el.dispatchEvent(new Event("input", {bubbles:true}));' +
        'el.dispatchEvent(new Event("change", {bubbles:true}));' +
        'return true;})()',
      { awaitPromise: false },
    );
    if (!ok) throw new Error('setValue: not found ' + selector);
    await sleep(120);
  }

  async function text(selector) {
    return evaluate(
      '(function(){var el=document.querySelector(' + JSON.stringify(selector) + '); return el ? (el.textContent || "") : null;})()',
      { awaitPromise: false },
    );
  }

  async function close() {
    try {
      ws.close();
    } catch {
      /* ignore */
    }
    try {
      await fetch('http://127.0.0.1:' + port + '/json/close/' + (await (await fetch('http://127.0.0.1:' + port + '/json/list')).json()).find((t) => t.type === 'page')?.id, { method: 'PUT' });
    } catch {
      /* ignore */
    }
    proc.kill('SIGKILL');
  }

  async function exists(selector, timeout = 250) {
    const start = Date.now();
    while (Date.now() - start < timeout) {
      const found = await evaluate('Boolean(document.querySelector(' + JSON.stringify(selector) + '))', { awaitPromise: false });
      if (found) return true;
      await sleep(60);
    }
    return false;
  }

  return { send, evaluate, navigate, screenshot, setViewport, waitFor, exists, click, setValue, text, close, consoleErrors, exceptions, failedRequests, httpErrors };
}
