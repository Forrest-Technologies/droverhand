import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));
const source = path.join(root, "src", "Drover.Chromium");
const python = findPython();

test("the verified ZIP contains only the extension runtime and matches its checksum and manifest", async () => {
    const first = await mkdtemp(path.join(tmpdir(), "drover-zip-a-"));
    const second = await mkdtemp(path.join(tmpdir(), "drover-zip-b-"));
    try {
        const built = runPackage(first);
        runPackage(second);
        const zipPath = path.join(first, "droverhand-chromium.zip");
        const secondPath = path.join(second, "droverhand-chromium.zip");
        const archive = await readFile(zipPath);
        const checksum = createHash("sha256").update(archive).digest("hex");
        assert.equal(built.checksum, checksum);
        assert.equal(await readFile(`${zipPath}.sha256`, "utf8"), `${checksum}  droverhand-chromium.zip\n`);
        assert.equal(createHash("sha256").update(await readFile(secondPath)).digest("hex"), checksum, "the ZIP build is reproducible");

        const entries = zipEntries(zipPath);
        const expected = (await readdir(source)).filter(name => name !== "package.json").sort();
        assert.deepEqual(Object.keys(entries).sort(), expected, "the ZIP holds every runtime source file and nothing else");
        for (const name of expected) {
            assert.deepEqual(entries[name], await readFile(path.join(source, name)), name);
        }

        const manifest = JSON.parse(entries["manifest.json"].toString("utf8"));
        const packageJson = JSON.parse(await readFile(path.join(source, "package.json"), "utf8"));
        assert.equal(manifest.manifest_version, 3);
        assert.equal(manifest.version, packageJson.version);
        assert.equal(manifest.update_url, undefined);
        assert.equal(manifest.host_permissions, undefined);
        assert(manifest.permissions.includes("debugger"));
        assert(manifest.optional_host_permissions.includes("https://*/*"));
        assert(entries[manifest.background.service_worker], "the service worker entry is present");
        assert(entries[manifest.action.default_popup], "the popup entry is present");
        for (const icon of Object.values(manifest.icons)) {
            assert(entries[icon], `the icon ${icon} is present`);
        }
        assert.deepEqual(manifest.action.default_icon, manifest.icons);
    } finally {
        await rm(first, { recursive: true, force: true });
        await rm(second, { recursive: true, force: true });
    }
});

function findPython() {
    for (const command of [process.env.PYTHON, "python", "python3", "py"].filter(Boolean)) {
        const probe = spawnSync(command, ["--version"], { encoding: "utf8" });
        if (probe.status === 0) return command;
    }
    throw new Error("Python is required to run scripts/package-chromium.py.");
}

function runPackage(destination) {
    const result = spawnSync(python, [path.join(root, "scripts", "package-chromium.py"), destination], {
        cwd: root,
        encoding: "utf8",
    });
    assert.equal(result.status, 0, result.stderr || result.stdout);
    const match = /droverhand-chromium\.zip\s+([0-9a-f]{64})/u.exec(result.stdout);
    assert(match, `the packager printed no checksum: ${result.stdout}`);
    return { checksum: match[1] };
}

function zipEntries(zipPath) {
    const script = "import base64, json, sys, zipfile\n"
        + "with zipfile.ZipFile(sys.argv[1]) as archive:\n"
        + "    names = archive.namelist()\n"
        + "    assert len(names) == len(set(names))\n"
        + "    assert all(info.external_attr >> 16 == 0o100644 for info in archive.infolist())\n"
        + "    assert all(info.create_system == 3 for info in archive.infolist())\n"
        + "    print(json.dumps({name: base64.b64encode(archive.read(name)).decode() for name in names}))\n";
    const result = spawnSync(python, ["-c", script, zipPath], { encoding: "utf8" });
    assert.equal(result.status, 0, result.stderr || result.stdout);
    return Object.fromEntries(Object.entries(JSON.parse(result.stdout)).map(([name, value]) => [name, Buffer.from(value, "base64")]));
}
