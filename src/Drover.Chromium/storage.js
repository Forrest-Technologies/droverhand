const CREDENTIAL_KEY = "connectorCredential";
const SETTINGS_KEY = "browserSettings";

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

    async saveSettings(settings) {
        await chrome.storage.local.set({ [SETTINGS_KEY]: settings });
    },

    async clearSettings() {
        await chrome.storage.local.remove(SETTINGS_KEY);
    },
};
