#!/usr/bin/env node
// `npx peerbus ...` runs the Python package of the same version through uv's uvx.
// If uv is missing it offers to install it with uv's official installer, and asks first.
"use strict";
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { version } = require("../package.json");

const localBin = path.join(os.homedir(), ".local", "bin");
const env = { ...process.env, PATH: `${process.env.PATH}${path.delimiter}${localBin}` };
const found = (cmd) => spawnSync(cmd, ["--version"], { stdio: "ignore", env }).status === 0;

function ask(question) {
  try {
    const fd = fs.openSync("/dev/tty", "r+"); // stdin may be an MCP pipe, so ask on the terminal
    fs.writeSync(fd, question);
    const buf = Buffer.alloc(64);
    const n = fs.readSync(fd, buf, 0, buf.length, null);
    fs.closeSync(fd);
    return /^y/i.test(buf.toString("utf8", 0, n).trim());
  } catch {
    return false;
  }
}

if (!found("uvx")) {
  const q = "peerbus runs on uv (https://docs.astral.sh/uv). Install uv with its official installer? [y/N] ";
  if (!ask(q)) {
    console.error("peerbus needs uv: https://docs.astral.sh/uv/getting-started/installation/");
    process.exit(1);
  }
  const r = spawnSync("sh", ["-c", "curl -LsSf https://astral.sh/uv/install.sh | sh"], { stdio: "inherit" });
  if (r.status !== 0 || !found("uvx")) process.exit(r.status || 1);
}

const run = spawnSync("uvx", [`peerbus==${version}`, ...process.argv.slice(2)], { stdio: "inherit", env });
process.exit(run.status ?? 1);
