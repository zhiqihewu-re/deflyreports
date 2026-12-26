// Preloaded in the renderer and inherited by Node worker threads.
"use strict";
const deny = () => { throw new Error("offline"); };
if (!process.permission || ["fs.write", "child", "addons", "wasi"].some(
    scope => process.permission.has(scope))) {
  throw new Error("unexpected permissions");
}
global.fetch = global.WebSocket = deny;
for (const mod of ["node:net", "node:tls", "node:http", "node:https", "node:http2",
                   "node:dgram", "node:dns", "node:dns/promises"]) {
  const api = require(mod);
  for (const key of Object.keys(api)) {
    if (/^(connect|createConnection|createServer|createSocket|request|get|lookup.*|resolve.*|reverse|Resolver)$/.test(key)) {
      api[key] = deny;
    }
  }
}
require("node:net").Socket.prototype.connect = deny;
require("node:net").Server.prototype.listen = deny;
require("node:dgram").Socket.prototype.send = deny;
require("node:module").syncBuiltinESMExports();
