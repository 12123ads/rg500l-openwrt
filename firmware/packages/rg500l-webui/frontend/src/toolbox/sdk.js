/* FWA Toolbox API v1: runs only in the plugin's opaque-origin iframe. */
(() => {
  let channel, origin, serial = 0, context = {}, resolveReady;
  const requests = new Map(), listeners = new Set();
  const ready = new Promise(resolve => { resolveReady = resolve; });
  const api = {
    ready,
    get language() { return context.language || 'en'; },
    get theme() { return context.theme || 'light'; },
    onContext(callback) { listeners.add(callback); return () => listeners.delete(callback); },
    async call(method, params = {}) {
      await ready;
      return new Promise((resolve, reject) => {
        const id = ++serial, timer = setTimeout(() => { requests.delete(id); reject(new Error('Request timed out')); }, 22000);
        requests.set(id, { resolve, reject, timer });
        parent.postMessage({ type: 'fwa-toolbox:request', channel, id, method, params }, origin);
      });
    },
  };
  Object.defineProperty(window, 'FWA', { value: Object.freeze(api), writable: false });
  addEventListener('message', event => {
    const data = event.data;
    if (event.source !== parent || !data || typeof data !== 'object') return;
    if (data.type === 'fwa-toolbox:context') {
      if (channel && (data.channel !== channel || event.origin !== origin)) return;
      if (typeof data.channel !== 'string' || !/^[0-9a-f]{64}$/.test(data.channel)) return;
      channel = data.channel; origin = event.origin; context = { language: data.language, theme: data.theme };
      document.documentElement.lang = api.language;
      document.documentElement.dataset.theme = api.theme;
      for (const name of ['text', 'muted', 'surface', 'border', 'accent', 'error']) {
        const value = data.colors && data.colors[name];
        if (typeof value === 'string' && value.length < 200) document.documentElement.style.setProperty('--fwa-' + name, value);
      }
      resolveReady(context); for (const listener of listeners) listener(context);
    } else if (data.type === 'fwa-toolbox:response' && data.channel === channel && event.origin === origin) {
      const request = requests.get(data.id); if (!request) return;
      clearTimeout(request.timer); requests.delete(data.id);
      if (data.error) request.reject(new Error(data.error)); else request.resolve(data.result);
    }
  });
})();
