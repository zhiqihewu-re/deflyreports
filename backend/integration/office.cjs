// One document in memory per isolated process. No desktop Office or user profile.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
if (!process.permission || !require.cache[require.resolve("./office_guard.cjs")]) {
  throw new Error("missing converter guard");
}
console.log = console.warn = () => {};
const [lib, font, ext, target] = process.argv.slice(2);
// Emscripten exposes argv[1] to its ASCII-only virtual environment.
process.argv.splice(1, process.argv.length-1, "office.cjs");
const {createConverter} = require(path.join(lib,"dist/server.cjs"));
const wasmLoader = require(path.join(lib,"wasm/loader.cjs"));

async function main() {
  const input = fs.readFileSync(0);
  const converter = await createConverter({
    wasmLoader,
    fonts: [{filename:path.basename(font), data:fs.readFileSync(font)}]
  });
  const result = await converter.convert(input, {outputFormat:target}, "source"+ext);
  const data = Buffer.from(result.data);
  await converter.destroy();
  if (data.length > 100 * 1024 ** 2) throw new Error("output too large");
  process.stdout.write(data, () => process.exit(0));
}
main().catch(err => {console.error(String(err).slice(0,250)); process.exit(1);});
