const { contextBridge, ipcRenderer } = require("electron");
const call = (channel, ...args) => ipcRenderer.invoke(channel, ...args);
const listen = (channel, fn) => {
  const listener = (_, data) => fn(data);
  ipcRenderer.on(channel, listener);
  return () => ipcRenderer.removeListener(channel, listener);
};
contextBridge.exposeInMainWorld("mtslink", {
  bootstrap: () => call("app:bootstrap"),
  preferences: (patch) => call("preferences:save", patch),
  clipboard: () => call("clipboard:read"),
  pickOutput: () => call("output:pick"),
  add: (urls) => call("queue:add", { urls }),
  start: () => call("queue:start"),
  cancel: () => call("queue:cancel"),
  retry: (id) => call("queue:retry", { id }),
  remove: (id) => call("queue:remove", { id }),
  clear: () => call("queue:clear"),
  snapshot: () => call("state:snapshot"),
  reveal: (id, index = 0) => call("result:show", id, index),
  openOutput: () => call("output:open"),
  onState: (fn) => listen("state:changed", fn),
  onError: (fn) => listen("backend:error", fn),
});
