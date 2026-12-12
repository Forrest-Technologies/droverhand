const CREDENTIAL_KEY = "connectorCredential";
const SETTINGS_KEY = "browserSettings";

// A later pause, block or disconnect must stay in effect after a worker restart.
let settingsWrites = Promise.resolve();

function writeSettings(write) {
    settingsWrites = settingsWrites.catch(() => undefined).then(write);
    return settingsWrites;
}

export const extensionStorage = {
    async protect() {
        await chrome.storage.local.setAccessLevel({ accessLevel: "TRUSTED_CONTEXTS" });
    },

    async loadCredential() {
        return (await chrome.storage.local.get(CREDENTIAL_KEY))[CREDENTIAL_KEY] ?? null;
    },

    async saveCredential(credential) {
        await chrome.storage.local.set({ [CREDENTIAL_KEY]: credential });
    },

    async deleteCredential() {
        await chrome.storage.local.remove(CREDENTIAL_KEY);
    },

    async loadSettings() {
        return (await chrome.storage.local.get(SETTINGS_KEY))[SETTINGS_KEY] ?? null;
    },

    saveSettings(settings) {
        return writeSettings(() => chrome.storage.local.set({ [SETTINGS_KEY]: settings }));
    },

    clearSettings() {
        return writeSettings(() => chrome.storage.local.remove(SETTINGS_KEY));
    },
};
