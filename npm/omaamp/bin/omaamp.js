#!/usr/bin/env node
// Opens Omaamp; the first time it downloads, checks and installs it. Updates after that are Omaamp's own (omaamp/update.py),
// so this file has little to do and nothing to install at `npm install`.
"use strict";
const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline/promises");
const { spawn, spawnSync } = require("node:child_process");

const KEY = "dtf1xMzsaSOgEUifsA+nNe548R4aueTC6q4XFXNokag="; // gitleaks:allow (the public half)
const MAX_BYTES = 400 * 1024 * 1024;
const mac = process.platform === "darwin";
const other = process.env.OMAAMP_REGISTRY || "";
const registry = /^http:\/\/127\.0\.0\.1:\d+$/.test(other) ? other : "https://registry.npmjs.org"; // a stand-in, for tests
const packageName = { "linux x64": "omaamp-linux-x64", "darwin arm64": "omaamp-darwin-arm64" }[`${process.platform} ${process.arch}`];
const home = os.homedir();
const tree = path.join(process.env.XDG_DATA_HOME || path.join(home, ".local/share"), "omaamp/app");
const apps = ["/Applications/Omaamp.app", path.join(home, "Applications/Omaamp.app")];

const args = process.argv.slice(2);
const yes = args.includes("--yes");
const say = (text) => console.log(`  ${text}`);
const run = (cmd, argv, how = {}) => spawnSync(cmd, argv, { encoding: "utf8", ...how });
const has = (cmd) => run("sh", ["-c", `command -v ${cmd}`]).status === 0;

class Problem extends Error {}

function installed() {
  if (mac) {
    const app = apps.find((p) => fs.existsSync(path.join(p, "Contents/MacOS/Omaamp")));
    return app && { app, program: path.join(app, "Contents/MacOS/Omaamp") };
  }
  const own = path.join(tree, "current/bin/omaamp");
  if (fs.existsSync(own)) return { program: own };
  return fs.existsSync("/usr/lib/omaamp/omaamp/update.py") ? { program: "/usr/bin/omaamp", pacman: true } : undefined;
}

function open(found, extra = []) {
  if (mac) return run("/usr/bin/open", [found.app, ...(extra.length ? ["--args", ...extra] : [])], { stdio: "inherit" }).status ?? 1;
  const argv = has("uwsm-app") ? ["uwsm-app", "--", found.program, ...extra] : [found.program, ...extra];
  spawn(argv[0], argv.slice(1), { detached: true, stdio: "ignore" }).unref();
  return 0;
}

async function ask(question) {
  if (yes) return true;
  if (!process.stdin.isTTY || !process.stdout.isTTY) return false;
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  const answer = await rl.question(`  ${question} [Y/n] `);
  rl.close();
  return !/^n/i.test(answer.trim());
}

// ---------------------------------------------------------------------------------- fetching and checking
async function get(url) {
  if (!url.startsWith(`${registry}/`)) throw new Problem("npm named a download from somewhere else.");
  let answer;
  try {
    answer = await fetch(url, { redirect: "error" });
  } catch (e) {
    throw new Problem(`npm could not be reached: ${e.cause?.message || e.message}`);
  }
  if (!answer.ok) throw new Problem(`npm answered ${answer.status} for ${url}`);
  return answer;
}

async function download(work) {
  const latest = await (await get(`${registry}/${packageName}/latest`)).json();
  if (!/^\d+\.\d+\.\d+$/.test(latest.version)) throw new Problem("npm answered with something that is no version.");
  const answer = await get(latest.dist.tarball);
  const total = Number(answer.headers.get("content-length")) || 0;
  const file = path.join(work, "package.tgz");
  const out = fs.openSync(file, "w");
  const digest = crypto.createHash("sha512");
  let got = 0;
  for await (const chunk of answer.body) {
    got += chunk.length;
    if (got > MAX_BYTES) throw new Problem("the download is larger than Omaamp could be.");
    digest.update(chunk);
    fs.writeSync(out, chunk);
    if (process.stdout.isTTY) process.stdout.write(`\r  ${latest.version}, ${got >> 20}${total ? ` of ${total >> 20}` : ""} MB `);
  }
  fs.closeSync(out);
  if (process.stdout.isTTY) process.stdout.write("\n");
  if (`sha512-${digest.digest("base64")}` !== latest.dist.integrity) throw new Problem("the download is damaged. Try again.");
  return { file, version: latest.version };
}

function check({ file, version }, work) {
  const names = ["release.json", "release.json.sig", "omaamp.tar.xz"];
  const got = run("tar", ["-xzf", file, "-C", work, ...names.map((n) => `package/${n}`)]);
  if (got.status) throw new Problem("the package is not one of Omaamp's.");
  const [note, signature, archive] = names.map((n) => path.join(work, "package", n));
  const raw = fs.readFileSync(note);
  const key = crypto.createPublicKey({
    key: Buffer.concat([Buffer.from("302a300506032b6570032100", "hex"), Buffer.from(KEY, "base64")]), format: "der", type: "spki",
  });
  if (!crypto.verify(null, raw, key, Buffer.from(fs.readFileSync(signature, "utf8"), "base64"))) {
    throw new Problem("the download is not signed by Omaamp.");
  }
  const release = JSON.parse(raw);
  if (release.package !== packageName || release.version !== version) throw new Problem("the download is signed for something else.");
  const digest = crypto.createHash("sha256").update(fs.readFileSync(archive)).digest("hex");
  if (digest !== release.sha256) throw new Problem("the archive is not the one that was signed.");
  return { archive, release };
}

function unpack(archive, into) {
  fs.mkdirSync(into, { recursive: true });
  const done = run("tar", ["-xJf", archive, "-C", into]);
  if (done.status) throw new Problem(`it could not be unpacked: ${done.stderr.trim().slice(-200)}`);
}

function starts(program, version) {
  const done = run(program, ["--self-check"], { timeout: 120000 });
  if (done.status || !done.stdout.includes(`omaamp ${version} ok`)) {
    throw new Problem(`${version} does not start here:\n${(done.stderr || done.stdout || String(done.error)).trim().slice(-400)}`);
  }
}

// ------------------------------------------------------------------------------------------ installing
function sudo(argv, why) {
  if (run("sudo", argv, { stdio: "inherit" }).status) throw new Problem(why);
}

async function onOmarchy(archive, release, replaces) {
  const needs = (release.requires || []).filter((n) => /^[a-z0-9@._+-]+$/.test(n));
  const missing = run("pacman", ["-T", ...needs]).stdout.split(/\s+/).filter(Boolean);
  if (missing.length) {
    say(`System libraries: ${missing.join(" ")}`);
    if (!(await ask("Install them with pacman?"))) throw new Problem(`Omaamp needs them: omarchy pkg add ${missing.join(" ")}`);
    sudo(["pacman", "-S", "--needed", "--noconfirm", ...missing], "pacman could not install them. Try: omarchy update   and start again.");
  }
  fs.mkdirSync(tree, { recursive: true });
  const fresh = path.join(tree, `.new-${process.pid}`);
  try {
    unpack(archive, fresh);
    starts(path.join(fresh, "bin/omaamp"), release.version);
    if (replaces) {
      sudo(["pacman", "-R", "--noconfirm", "omaamp"], "pacman could not take the old copy out.");
      const loose = new Set(run("pacman", ["-Qdtq"]).stdout.split(/\s+/)); // or a clean-up would remove them
      const keep = needs.filter((n) => loose.has(n));
      if (keep.length) sudo(["pacman", "-D", "--asexplicit", ...keep], "pacman could not keep the libraries.");
    }
    const place = path.join(tree, release.version);
    fs.rmSync(place, { recursive: true, force: true });
    fs.renameSync(fresh, place);
  } finally {
    fs.rmSync(fresh, { recursive: true, force: true });
  }
  const link = path.join(tree, `.current-${process.pid}`);
  fs.symlinkSync(release.version, link);
  fs.renameSync(link, path.join(tree, "current"));
  const program = path.join(tree, "current/bin/omaamp");
  if (run(program, ["setup"], { stdio: "inherit" }).status) throw new Problem("the desktop setup failed; try: omaamp setup");
  if (!has("spotify") && run("pacman", ["-Si", "spotify"]).status === 0
      && (await ask("Omaamp plays through the Spotify app. Install it too?"))) {
    if (run("sudo", ["pacman", "-S", "--needed", "--noconfirm", "spotify"], { stdio: "inherit" }).status) say("Later: omarchy pkg add spotify");
  }
  return { program };
}

function onMac(archive, release, work) {
  const fresh = path.join(work, "fresh");
  unpack(archive, fresh);
  const app = path.join(fresh, "Omaamp.app");
  if (run("/usr/bin/codesign", ["--verify", "--deep", "--strict", app]).status) throw new Problem("the app's signature is broken.");
  starts(path.join(app, "Contents/MacOS/Omaamp"), release.version);
  const place = apps[1];
  fs.mkdirSync(path.dirname(place), { recursive: true });
  if (run("/bin/mv", [app, place]).status) throw new Problem(`it could not be put in ${path.dirname(place)}.`);
  if (!["/Applications/Spotify.app", path.join(home, "Applications/Spotify.app")].some((p) => fs.existsSync(p))) {
    say("To play on this Mac, and not only on speakers, get the Spotify app: https://www.spotify.com/download/mac/");
  }
  return { app: place, program: path.join(place, "Contents/MacOS/Omaamp") };
}

async function install(replaces) {
  if (!packageName) throw new Problem(`Omaamp is made for Omarchy (x64) and Macs with Apple Silicon, not for ${process.platform} ${process.arch}.`);
  if (process.getuid() === 0) throw new Problem("Run this as yourself, not as root.");
  if (!mac && !has("pacman")) throw new Problem("Omaamp is made for Omarchy; it needs pacman.");
  console.log("\nOMAAMP");
  const work = fs.mkdtempSync(path.join(os.tmpdir(), "omaamp-"));
  let found;
  try {
    const { archive, release } = check(await download(work), work);
    say("Signed by Omaamp.");
    found = mac ? onMac(archive, release, work) : await onOmarchy(archive, release, replaces);
    say(`Omaamp ${release.version} is installed. It keeps itself up to date; \`omaamp uninstall\` takes it out again.`);
  } finally {
    fs.rmSync(work, { recursive: true, force: true });
  }
  if (args.includes("--no-open")) return 0;
  if (mac || (process.env.WAYLAND_DISPLAY && (await ask("Open it now?")))) return open(found);
  return 0;
}

async function main() {
  const found = installed();
  const wantsOwn = args.includes("--switch");
  const rest = args.filter((a) => !["--yes", "--no-open", "--switch"].includes(a));
  if (found && !(found.pacman && wantsOwn)) {
    if (found.pacman && !rest.length) say("Opening the copy pacman installed. For one that updates itself: omaamp --switch");
    if (!rest.length) return args.includes("--no-open") ? 0 : open(found);
    return run(found.program, rest, { stdio: "inherit" }).status ?? 1;
  }
  if (rest.length) {
    console.error("Omaamp is not installed yet. Start with: omaamp");
    return ["--help", "-h", "help"].includes(rest[0]) ? 0 : 1;
  }
  return install(Boolean(found));
}

main().then((code) => { process.exitCode = code; }, (e) => {
  console.error(`\nomaamp: ${e instanceof Problem ? e.message : e.stack}`);
  process.exitCode = 1;
});
