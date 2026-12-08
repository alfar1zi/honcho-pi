// Install and update logic.
//
// Strategy: a virtualenv in the install dir, pip install from the repository
// pinned to an exact commit. Cross-platform because everything runs through
// the venv python executable, never a shell.

import { spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { IS_WINDOWS, findGit, findPython, venvBin, venvPython } from "./platform.js";
import { isValidSha, latestSha, repoUrl } from "./version.js";

function fetchSource(sha, target) {
  if (!isValidSha(sha)) throw new Error(`refusing invalid commit sha: ${sha}`);
  rmSync(target, { recursive: true, force: true });
  const clone = spawnSync("git", ["clone", "--quiet", "--filter=blob:none", repoUrl(), target], { stdio: "inherit" });
  if (clone.status !== 0) throw new Error("git clone failed");
  const co = spawnSync("git", ["-C", target, "checkout", "--quiet", sha], { stdio: "inherit" });
  if (co.status !== 0) throw new Error(`git checkout ${sha} failed`);
}

function makeVenv(py, venvDir) {
  rmSync(venvDir, { recursive: true, force: true });
  const created = spawnSync(py.cmd, ["-m", "venv", venvDir], { stdio: "inherit", shell: IS_WINDOWS });
  if (created.status !== 0) throw new Error("venv creation failed (on Debian/Ubuntu install the python3-venv package)");
}

function pipInstall(venvDir, srcDir) {
  const py = venvPython(venvDir);
  const run = spawnSync(py, ["-m", "pip", "install", "--quiet", "--disable-pip-version-check", srcDir], { stdio: "inherit" });
  if (run.status !== 0) throw new Error("pip install failed");
}

function smokeTest(venvDir) {
  const cli = path.join(venvBin(venvDir), process.platform === "win32" ? "omp-memory.exe" : "omp-memory");
  if (!existsSync(cli)) throw new Error(`console script missing after install: ${cli}`);
  const health = spawnSync(cli, ["health"], { encoding: "utf8" });
  if (health.status !== 0) throw new Error(`omp-memory health failed:\n${health.stdout}\n${health.stderr}`);
}

function shellSingleQuote(value) {
  return "'" + String(value).replace(/'/g, "'\\''") + "'";
}

// The venv bin dir is not on PATH, so a bare "omp-memory-mcp" in an MCP
// config never resolves. Write env.sh (or env.ps1 on Windows) safely.
function writeEnv(installDir, venvDir) {
  const bin = venvBin(venvDir);
  if (IS_WINDOWS) {
    const envPs1 = path.join(installDir, "env.ps1");
    writeFileSync(envPs1, `$env:PATH = "${bin.replace(/"/g, '`"')};$env:PATH"\n`);
    return envPs1;
  }
  const envSh = path.join(installDir, "env.sh");
  writeFileSync(envSh, `export PATH=${shellSingleQuote(bin)}:"$PATH"\n`);
  return envSh;
}

function mcpConfigBlock(venvDir) {
  const mcp = path.join(venvBin(venvDir), IS_WINDOWS ? "omp-memory-mcp.exe" : "omp-memory-mcp");
  return JSON.stringify({ mcpServers: { memory: { command: mcp } } }, null, 2);
}

// The graph UI ships no dist in the pip package; build it when npm exists.
// Best-effort: the memory engine works without the UI.
function buildWebUi(srcDir, installDir, log) {
  const npm = IS_WINDOWS ? "npm.cmd" : "npm";
  const webDir = path.join(srcDir, "web");
  if (!existsSync(path.join(webDir, "package.json"))) return;
  const subcmd = existsSync(path.join(webDir, "package-lock.json")) ? "ci" : "install";
  const inst = spawnSync(npm, ["--prefix", webDir, subcmd, "--silent"], {
    stdio: "inherit",
    shell: IS_WINDOWS,
  });
  if (inst.status !== 0) { log("web UI deps failed; skipping the graph view (memory engine unaffected)"); return; }
  const build = spawnSync(npm, ["--prefix", webDir, "run", "build"], {
    stdio: "inherit",
    shell: IS_WINDOWS,
  });
  if (build.status !== 0) { log("web UI build failed; skipping the graph view"); return; }
  const dest = path.join(installDir, "web");
  mkdirSync(dest, { recursive: true });
  rmSync(path.join(dest, "dist"), { recursive: true, force: true });
  cpSync(path.join(webDir, "dist"), path.join(dest, "dist"), { recursive: true });
  log(`web UI deployed to ${dest}/dist (OMP_MEMORY_WEB_DIR=${dest})`);
}

function markerPath(installDir) {
  return path.join(installDir, "install.json");
}

function readSha(installDir) {
  try {
    return JSON.parse(readFileSync(markerPath(installDir), "utf8")).sha;
  } catch {
    return null;
  }
}

export function setup({ installDir }, log) {
  const py = findPython();
  if (!py) throw new Error("Python 3.10+ not found on PATH. Install Python, then re-run.");
  if (!findGit()) throw new Error("git not found on PATH. Install git, then re-run.");
  log(`python: ${py.cmd}`);

  const sha = latestSha();
  if (!sha) throw new Error("cannot reach github.com to pin the install. Check the network and re-run.");
  log(`installing honcho-pi @ ${sha.slice(0, 10)}`);

  mkdirSync(installDir, { recursive: true });
  const src = mkdtempSync(path.join(os.tmpdir(), "honcho-pi-src-"));
  const venvDir = path.join(installDir, "venv");
  const backupVenv = path.join(installDir, `venv.bak.${process.pid}`);
  const hadVenv = existsSync(venvDir);
  let envFile;
  try {
    fetchSource(sha, src);
    // Preserve any existing working venv until the new install passes smokeTest.
    if (hadVenv) {
      rmSync(backupVenv, { recursive: true, force: true });
      renameSync(venvDir, backupVenv);
    }
    try {
      makeVenv(py, venvDir);
      pipInstall(venvDir, src);
      smokeTest(venvDir);
    } catch (err) {
      rmSync(venvDir, { recursive: true, force: true });
      if (hadVenv && existsSync(backupVenv)) {
        renameSync(backupVenv, venvDir);
      }
      throw err;
    }
    if (existsSync(backupVenv)) rmSync(backupVenv, { recursive: true, force: true });
    envFile = writeEnv(installDir, venvDir);
    buildWebUi(src, installDir, log);
    writeFileSync(markerPath(installDir), JSON.stringify({ sha, venv: venvDir }, null, 2) + "\n");
  } finally {
    rmSync(src, { recursive: true, force: true });
  }
  log(`installed to ${venvDir}`);
  log(`shell PATH: ${IS_WINDOWS ? `. ${envFile}` : `source ${envFile}`}`);
  log("MCP config (absolute path, works without PATH changes):");
  log(mcpConfigBlock(venvDir));
  return { sha, venvDir };
}

export function update({ installDir }, log) {
  if (!findGit()) throw new Error("git not found on PATH. Install git, then re-run.");
  const current = readSha(installDir);
  const newest = latestSha();
  if (!newest) throw new Error("cannot reach github.com to check for updates");
  if (current === newest) {
    log(`already at ${newest.slice(0, 10)}, nothing to do`);
    return { updated: false, sha: newest };
  }
  log(current ? `upgrading ${current.slice(0, 10)} -> ${newest.slice(0, 10)}` : `no local marker, installing ${newest.slice(0, 10)}`);
  setup({ installDir }, log);
  return { updated: true, sha: newest };
}

export function status({ installDir }, log) {
  const current = readSha(installDir);
  const newest = latestSha();
  log(`installed: ${current ? current.slice(0, 10) : "none"}`);
  log(`newest:    ${newest ? newest.slice(0, 10) : "unreachable"}`);
  if (current && newest) log(current === newest ? "up to date" : "update available: npx honcho-pi@latest update");
  return { current, newest };
}
