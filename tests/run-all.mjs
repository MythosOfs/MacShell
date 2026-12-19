// Fast batched Node test runner + runtime dependency tracker (--import preload or batch CLI).
// Tracks fs reads/listings, ESM module loads, and child_process invocations for check-cache.py.
import childProcess from "node:child_process";
import fs from "node:fs";
import moduleApi from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const SELF_PATH = path.resolve(fileURLToPath(import.meta.url));
const origWriteFileSync = fs.writeFileSync.bind(fs);
const origReadFileSync = fs.readFileSync.bind(fs);

function toAbsPath(input) {
    if (input == null || typeof input === "number") return null;
    try {
        if (input instanceof URL) {
            if (input.protocol !== "file:") return null;
            return path.resolve(fileURLToPath(input));
        }
        if (Buffer.isBuffer(input)) {
            const s = input.toString("utf8");
            return s ? path.resolve(s) : null;
        }
        if (typeof input === "string") {
            if (!input) return null;
            if (input.startsWith("file://")) return path.resolve(fileURLToPath(input));
            return path.resolve(input);
        }
    } catch {
        return null;
    }
    return null;
}

let hooksInstalled = false;
const tracked = {
    files: new Set(),
    dirs: new Set(),
    subprocesses: [],
};

function recordFile(p) {
    const abs = toAbsPath(p);
    if (abs) tracked.files.add(abs);
}

function recordDir(p) {
    const abs = toAbsPath(p);
    if (abs) tracked.dirs.add(abs);
}

function recordSubprocess(cmd, args, opts) {
    const cwd = opts && typeof opts === "object" && opts.cwd ? toAbsPath(opts.cwd) : process.cwd();
    const argList = Array.isArray(args) ? args.map((a) => String(a)) : [];
    const envPath = opts && typeof opts === "object" && opts.env && opts.env.PATH ? String(opts.env.PATH) : null;
    tracked.subprocesses.push({
        cmd: String(cmd || ""),
        args: argList,
        cwd: cwd || process.cwd(),
        path: envPath,
    });
}

function installDepHooks(depOutPath) {
    if (hooksInstalled || !depOutPath) return;
    hooksInstalled = true;
    tracked.files.add(SELF_PATH);

    if (typeof moduleApi.registerHooks === "function") {
        moduleApi.registerHooks({
            load(url, context, nextLoad) {
                if (typeof url === "string" && url.startsWith("file://")) {
                    recordFile(url);
                }
                return nextLoad(url, context);
            },
        });
    }

    const fileFns = [
        "readFileSync", "readFile",
        "openSync", "open",
        "statSync", "stat",
        "lstatSync", "lstat",
        "existsSync",
        "accessSync", "access",
        "realpathSync", "realpath",
        "createReadStream",
    ];
    for (const fnName of fileFns) {
        const orig = fs[fnName];
        if (typeof orig !== "function") continue;
        fs[fnName] = function wrappedFsFile(p, ...rest) {
            recordFile(p);
            return orig.call(this, p, ...rest);
        };
    }

    const dirFns = ["readdirSync", "readdir", "opendirSync", "opendir"];
    for (const fnName of dirFns) {
        const orig = fs[fnName];
        if (typeof orig !== "function") continue;
        fs[fnName] = function wrappedFsDir(p, ...rest) {
            recordDir(p);
            return orig.call(this, p, ...rest);
        };
    }

    // Node 22+ fs.glob* family: track the glob pattern's directory prefix and cwd so new matches invalidate cache.
    function recordGlob(pattern, options) {
        const base = options && typeof options === "object" && options.cwd
            ? toAbsPath(options.cwd) || process.cwd()
            : process.cwd();
        const patterns = Array.isArray(pattern) ? pattern : [pattern];
        for (const pat of patterns) {
            if (typeof pat !== "string" || !pat) continue;
            const firstMagic = pat.search(/[*?[\]{}]/);
            const staticPart = firstMagic >= 0 ? pat.slice(0, firstMagic) : pat;
            const sep = Math.max(staticPart.lastIndexOf("/"), staticPart.lastIndexOf("\\"));
            let dirPart = sep >= 0 ? staticPart.slice(0, sep) : ".";
            if (!dirPart) dirPart = "/";
            const abs = path.isAbsolute(dirPart) ? path.resolve(dirPart) : path.resolve(base, dirPart);
            recordDir(abs);
        }
        recordDir(base);
    }
    for (const fnName of ["globSync", "glob"]) {
        const orig = fs[fnName];
        if (typeof orig !== "function") continue;
        fs[fnName] = function wrappedFsGlob(pattern, options, ...rest) {
            recordGlob(pattern, options);
            return orig.call(this, pattern, options, ...rest);
        };
    }

    if (fs.promises) {
        for (const fnName of ["readFile", "open", "stat", "lstat", "access", "realpath"]) {
            const orig = fs.promises[fnName];
            if (typeof orig !== "function") continue;
            fs.promises[fnName] = function wrappedFsPromisesFile(p, ...rest) {
                recordFile(p);
                return orig.call(this, p, ...rest);
            };
        }
        for (const fnName of ["readdir", "opendir"]) {
            const orig = fs.promises[fnName];
            if (typeof orig !== "function") continue;
            fs.promises[fnName] = function wrappedFsPromisesDir(p, ...rest) {
                recordDir(p);
                return orig.call(this, p, ...rest);
            };
        }
        for (const fnName of ["glob"]) {
            const orig = fs.promises[fnName];
            if (typeof orig !== "function") continue;
            fs.promises[fnName] = function wrappedFsPromisesGlob(pattern, options, ...rest) {
                recordGlob(pattern, options);
                return orig.call(this, pattern, options, ...rest);
            };
        }
    }

    for (const fnName of ["spawn", "spawnSync", "execFile", "execFileSync"]) {
        const orig = childProcess[fnName];
        if (typeof orig !== "function") continue;
        childProcess[fnName] = function wrappedCp(file, args, options, ...rest) {
            if (Array.isArray(args)) {
                recordSubprocess(file, args, options);
            } else {
                recordSubprocess(file, [], args);
            }
            return orig.call(this, file, args, options, ...rest);
        };
    }

    for (const fnName of ["exec", "execSync"]) {
        const orig = childProcess[fnName];
        if (typeof orig !== "function") continue;
        childProcess[fnName] = function wrappedCpExec(command, options, ...rest) {
            recordSubprocess("sh", ["-c", String(command || "")], options);
            return orig.call(this, command, options, ...rest);
        };
    }

    if (typeof childProcess.fork === "function") {
        const origFork = childProcess.fork;
        childProcess.fork = function wrappedCpFork(modulePath, args, options, ...rest) {
            recordFile(modulePath);
            if (Array.isArray(args)) {
                recordSubprocess(process.execPath, [String(modulePath), ...args], options);
            } else {
                recordSubprocess(process.execPath, [String(modulePath)], args);
            }
            return origFork.call(this, modulePath, args, options, ...rest);
        };
    }

    if (typeof moduleApi.syncBuiltinESMExports === "function") {
        moduleApi.syncBuiltinESMExports();
    }

    let written = false;
    const flushDeps = () => {
        if (written) return;
        written = true;
        try {
            const payload = JSON.stringify({
                files: [...tracked.files].sort(),
                dirs: [...tracked.dirs].sort(),
                subprocesses: tracked.subprocesses,
            });
            origWriteFileSync(depOutPath, payload, "utf8");
        } catch {
            // Never fail a passing test just because a scratch output path disappeared.
        }
    };
    process.on("exit", flushDeps);
}

const invokedAsMain = process.argv[1] && path.resolve(process.argv[1]) === SELF_PATH;

if (!invokedAsMain) {
    // Loaded via `node --import ./tests/run-all.mjs ...`
    if (process.env.MACSHELL_NODE_DEP_OUT) {
        installDepHooks(process.env.MACSHELL_NODE_DEP_OUT);
    }
} else {
    let depOut = process.env.MACSHELL_NODE_DEP_OUT || "";
    const testFiles = [];
    const argv = process.argv.slice(2);
    for (let i = 0; i < argv.length; i++) {
        const a = argv[i];
        if (a === "--dep-out" && i + 1 < argv.length) {
            depOut = argv[++i];
        } else if (a === "--files-from" && i + 1 < argv.length) {
            const listPath = argv[++i];
            const lines = origReadFileSync(listPath, "utf8").split(/\r?\n/);
            for (const line of lines) {
                const t = line.trim();
                if (t) testFiles.push(t);
            }
        } else if (a === "--") {
            testFiles.push(...argv.slice(i + 1));
            break;
        } else if (a.startsWith("-")) {
            console.error(`unknown option: ${a}`);
            process.exit(2);
        } else {
            testFiles.push(a);
        }
    }

    if (depOut) {
        installDepHooks(depOut);
    }

    const initialCwd = process.cwd();
    const initialEnv = { ...process.env };
    const initialGlobals = new Set(Object.getOwnPropertyNames(globalThis));
    const origDate = globalThis.Date;
    const origMath = globalThis.Math;

    function restoreEnvAndCwd() {
        if (process.cwd() !== initialCwd) {
            process.chdir(initialCwd);
        }
        for (const k of Object.keys(process.env)) {
            if (!(k in initialEnv)) delete process.env[k];
        }
        for (const [k, v] of Object.entries(initialEnv)) {
            if (process.env[k] !== v) process.env[k] = v;
        }
    }

    const failures = [];
    let ranCount = 0;

    for (const file of testFiles) {
        const absFile = path.resolve(file);
        const relFile = path.relative(initialCwd, absFile) || file;
        tracked.files.add(absFile);
        restoreEnvAndCwd();
        process.exitCode = 0;
        try {
            await import(pathToFileURL(absFile).href);
            if (process.exitCode && process.exitCode !== 0) {
                throw new Error(`test set non-zero process.exitCode=${process.exitCode}`);
            }
            if (globalThis.Date !== origDate || globalThis.Math !== origMath) {
                throw new Error("test mutated globalThis.Date or globalThis.Math in batched runner");
            }
            for (const key of Object.getOwnPropertyNames(globalThis)) {
                if (!initialGlobals.has(key)) {
                    try {
                        delete globalThis[key];
                    } catch {
                        // non-configurable global
                    }
                }
            }
        } catch (err) {
            const msg = err && err.stack ? err.stack : String(err);
            console.error(`FAILED: ${relFile}\n${msg}`);
            failures.push({ file: relFile, error: msg });
        } finally {
            ranCount++;
            restoreEnvAndCwd();
        }
    }

    console.log(`NODE_BATCH_RAN ${ranCount} files`);
    if (failures.length > 0) {
        console.error(`FAILED node batch (${failures.length}/${ranCount} failed): ${failures.map((f) => f.file).join(", ")}`);
        process.exitCode = 1;
    } else {
        process.exitCode = 0;
    }
}
