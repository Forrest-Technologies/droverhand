import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("the extension and toolbar use the platform artwork at each size", async () => {
    const extension = new URL("../../src/Drover.Chromium/", import.meta.url);
    const kit = new URL("../../assets/brandkit/03-platforms/", import.meta.url);
    const manifest = JSON.parse(await readFile(new URL("manifest.json", extension), "utf8"));
    assert.deepEqual(manifest.action.default_icon, manifest.icons);

    for (const [size, source] of Object.entries({
        16: "web/favicon-16.png",
        48: "web/favicon-48.png",
        128: "macos/DroverHand.iconset/icon_128x128.png",
    })) {
        const icon = await readFile(new URL(manifest.icons[size], extension));
        assert.deepEqual(icon, await readFile(new URL(source, kit)), source);
    }
});
