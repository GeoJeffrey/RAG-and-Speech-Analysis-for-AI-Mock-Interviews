// Runs inside the sandbox (a throwaway container or a limited subprocess), never in the API process.
// Reads {"code", "function", "tests": [args, ...], "token"} as JSON on stdin and prints one line per
// test as it finishes: <token> {"i", "got" | "error", "ms", "stdout"}. The code runs in a fresh vm
// context with no require, process or network; expected outputs never enter the sandbox.
"use strict";
const vm = require("vm");

let input = "";
process.stdin.on("data", (d) => { input += d; });
process.stdin.on("end", () => {
  const spec = JSON.parse(input);
  const emit = (rec) => process.stdout.write(spec.token + " " + JSON.stringify(rec) + "\n");
  let logs = [];
  const sandbox = {
    console: { log: (...a) => logs.push(a.map(String).join(" ")), error: (...a) => logs.push(a.map(String).join(" ")) },
  };
  const context = vm.createContext(sandbox);
  let fn;
  try {
    vm.runInContext(spec.code, context, { filename: "solution.js", timeout: 5000 });
    fn = vm.runInContext(`typeof ${spec.function} === "function" ? ${spec.function} : undefined`, context);
  } catch (e) {
    emit({ fatal: String(e && e.stack ? e.stack.split("\n")[0] : e).slice(0, 800) });
    return;
  }
  if (!fn) { emit({ fatal: `define a function named ${spec.function}` }); return; }
  context.__fn = fn;
  spec.tests.forEach((args, i) => {
    logs = [];
    context.__args = JSON.parse(JSON.stringify(args));
    const started = process.hrtime.bigint();
    let rec;
    try {
      const got = vm.runInContext("__fn(...__args)", context, { timeout: 5000 });
      rec = { i, got: got === undefined ? null : JSON.parse(JSON.stringify(got)) };
    } catch (e) {
      rec = { i, error: String(e && e.message ? `${e.name}: ${e.message}` : e).slice(0, 500) };
    }
    rec.ms = Number(process.hrtime.bigint() - started) / 1e6;
    rec.stdout = logs.join("\n").slice(0, 1000);
    emit(rec);
  });
});
