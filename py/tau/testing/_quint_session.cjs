"use strict";

const readline = require("node:readline");

const cliCommandsPath = process.argv[2];
if (!cliCommandsPath) {
  process.stderr.write("Usage: node _quint_session.cjs <path-to-cliCommands.js>\n");
  process.exit(2);
}

const cliCommands = require(cliCommandsPath);
const realStdoutWrite = process.stdout.write.bind(process.stdout);
const realStderrWrite = process.stderr.write.bind(process.stderr);

/** @type {Map<string, any>} */
const typecheckedCache = new Map();

function send(payload) {
  realStdoutWrite(`${JSON.stringify(payload)}\n`);
}

function captureOutput() {
  const outChunks = [];
  const errChunks = [];
  const origStdoutWrite = process.stdout.write;
  const origStderrWrite = process.stderr.write;
  const origConsoleLog = console.log;
  const origConsoleError = console.error;
  const origConsoleWarn = console.warn;

  process.stdout.write = (chunk, encoding, cb) => {
    outChunks.push(Buffer.isBuffer(chunk) ? chunk.toString("utf8") : String(chunk));
    if (typeof encoding === "function") encoding();
    else if (typeof cb === "function") cb();
    return true;
  };
  process.stderr.write = (chunk, encoding, cb) => {
    errChunks.push(Buffer.isBuffer(chunk) ? chunk.toString("utf8") : String(chunk));
    if (typeof encoding === "function") encoding();
    else if (typeof cb === "function") cb();
    return true;
  };
  console.log = (...args) => {
    outChunks.push(`${args.map(String).join(" ")}\n`);
  };
  console.error = (...args) => {
    errChunks.push(`${args.map(String).join(" ")}\n`);
  };
  console.warn = (...args) => {
    errChunks.push(`${args.map(String).join(" ")}\n`);
  };

  return {
    stdout: () => outChunks.join(""),
    stderr: () => errChunks.join(""),
    restore: () => {
      process.stdout.write = origStdoutWrite;
      process.stderr.write = origStderrWrite;
      console.log = origConsoleLog;
      console.error = origConsoleError;
      console.warn = origConsoleWarn;
    },
  };
}

async function getTypechecked(specPath, contentHash) {
  const cacheKey = `${specPath}\0${contentHash}`;
  const cached = typecheckedCache.get(cacheKey);
  if (cached) {
    return { ok: true, stage: cached, cacheHit: true };
  }

  const baseArgs = { input: specPath, verbosity: 1 };
  const loaded = await cliCommands.load(baseArgs);
  if (loaded.isLeft()) {
    return { ok: false, error: loaded.value.msg || "load failed", stage: loaded.value.stage };
  }
  const parsed = await cliCommands.parse(loaded.value);
  if (parsed.isLeft()) {
    return { ok: false, error: parsed.value.msg || "parse failed", stage: parsed.value.stage };
  }
  const checked = await cliCommands.typecheck(parsed.value);
  if (checked.isLeft()) {
    return {
      ok: false,
      error: checked.value.msg || "typecheck failed",
      stage: checked.value.stage,
    };
  }

  typecheckedCache.set(cacheKey, checked.value);
  return { ok: true, stage: checked.value, cacheHit: false };
}

async function handleRequest(req) {
  const cap = captureOutput();
  try {
    if (req.op === "warmup") {
      let warmed = 0;
      let cacheHits = 0;
      const errors = [];
      for (const spec of req.specs || []) {
        const res = await getTypechecked(spec.path, spec.hash);
        if (!res.ok) {
          errors.push({ path: spec.path, error: res.error });
        } else if (res.cacheHit) {
          cacheHits += 1;
        } else {
          warmed += 1;
        }
      }
      return {
        id: req.id,
        ok: errors.length === 0,
        status: errors.length === 0 ? "ok" : "error",
        warmed,
        cacheHits,
        cached: typecheckedCache.size,
        errors,
        stdout: cap.stdout(),
        stderr: cap.stderr(),
      };
    }

    const tc = await getTypechecked(req.path, req.hash);
    if (!tc.ok) {
      return {
        id: req.id,
        ok: false,
        status: "error",
        error: tc.error,
        cacheHit: false,
        stdout: cap.stdout(),
        stderr: cap.stderr(),
      };
    }

    if (req.op === "typecheck") {
      return {
        id: req.id,
        ok: true,
        status: "ok",
        cacheHit: tc.cacheHit,
        stdout: cap.stdout(),
        stderr: cap.stderr(),
      };
    }

    if (req.op === "run") {
      const args = {
        ...tc.stage.args,
        input: req.path,
        verbosity: req.verbosity ?? 1,
        maxSamples: req.maxSamples ?? 1000,
        maxSteps: req.maxSteps ?? 20,
        nTraces: req.nTraces ?? 1,
        nThreads: req.nThreads ?? 1,
        mbt: false,
        witnesses: [],
        observation: [],
        init: req.init ?? "init",
        step: req.step ?? "step",
      };
      if (req.main !== undefined && req.main !== null) args.main = req.main;
      if (req.invariant !== undefined && req.invariant !== null) {
        args.invariant = [req.invariant];
      }
      if (req.seed !== undefined && req.seed !== null) args.seed = Number(req.seed);
      if (req.backend !== undefined && req.backend !== null) args.backend = req.backend;

      const stage = { ...tc.stage, args };
      const sim = await cliCommands.runSimulator(stage);
      if (sim.isLeft()) {
        const status = (sim.value.stage && sim.value.stage.status) || "error";
        return {
          id: req.id,
          ok: false,
          status,
          error: sim.value.msg || "simulation failed",
          cacheHit: tc.cacheHit,
          stdout: cap.stdout(),
          stderr: cap.stderr(),
        };
      }
      const status = sim.value.status || "ok";
      return {
        id: req.id,
        ok: status === "ok",
        status,
        cacheHit: tc.cacheHit,
        stdout: cap.stdout(),
        stderr: cap.stderr(),
      };
    }

    if (req.op === "test") {
      const args = {
        ...tc.stage.args,
        input: req.path,
        verbosity: req.verbosity ?? 1,
        maxSamples: req.maxSamples ?? 1000,
        nThreads: req.nThreads ?? 1,
      };
      if (req.main !== undefined && req.main !== null) args.main = req.main;
      if (req.match !== undefined && req.match !== null) args.match = req.match;
      if (req.seed !== undefined && req.seed !== null) args.seed = Number(req.seed);
      if (req.backend !== undefined && req.backend !== null) args.backend = req.backend;

      const stage = { ...tc.stage, args };
      const tested = await cliCommands.runTests(stage);
      if (tested.isLeft()) {
        const status = (tested.value.stage && tested.value.stage.status) || "error";
        return {
          id: req.id,
          ok: false,
          status,
          error: tested.value.msg || "tests failed",
          passed: (tested.value.stage && tested.value.stage.passed) || [],
          failed: (tested.value.stage && tested.value.stage.failed) || [],
          ignored: (tested.value.stage && tested.value.stage.ignored) || [],
          cacheHit: tc.cacheHit,
          stdout: cap.stdout(),
          stderr: cap.stderr(),
        };
      }
      const passed = tested.value.passed || [];
      const failed = tested.value.failed || [];
      const ignored = tested.value.ignored || [];
      const ok = failed.length === 0;
      return {
        id: req.id,
        ok,
        status: ok ? "ok" : "failure",
        passed,
        failed,
        ignored,
        cacheHit: tc.cacheHit,
        stdout: cap.stdout(),
        stderr: cap.stderr(),
      };
    }

    return {
      id: req.id,
      ok: false,
      status: "error",
      error: `Unknown op: ${req.op}`,
      stdout: cap.stdout(),
      stderr: cap.stderr(),
    };
  } catch (err) {
    return {
      id: req.id,
      ok: false,
      status: "error",
      error: err && err.stack ? err.stack : String(err),
      stdout: cap.stdout(),
      stderr: cap.stderr(),
    };
  } finally {
    cap.restore();
  }
}

const rl = readline.createInterface({
  input: process.stdin,
  crlfDelay: Infinity,
});

let queue = Promise.resolve();
rl.on("line", (line) => {
  const trimmed = line.trim();
  if (!trimmed) return;
  queue = queue.then(async () => {
    try {
      const req = JSON.parse(trimmed);
      const resp = await handleRequest(req);
      send(resp);
    } catch (err) {
      realStderrWrite(`_quint_session.cjs error: ${err}\n`);
      send({ id: null, ok: false, status: "error", error: String(err) });
    }
  });
});

rl.on("close", () => {
  queue.finally(() => process.exit(0));
});
