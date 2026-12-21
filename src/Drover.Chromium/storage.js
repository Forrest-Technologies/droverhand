const CREDENTIAL_KEY = "connectorCredential";
const SETTINGS_KEY = "browserSettings";
const ATTEMPTED_JOBS_KEY = "attemptedJobs";

// A later pause, block or disconnect must stay in effect after a worker restart.
let settingsWrites = Promise.resolve();
let jobWrites = Promise.resolve();

function writeSettings(write) {
    settingsWrites = settingsWrites.catch(() => undefined).then(write);
    return settingsWrites;
}

function writeJob(write) {
    jobWrites = jobWrites.catch(() => undefined).then(write);
    return jobWrites;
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

    async loadAttemptedJobs() {
        const value = (await chrome.storage.local.get(ATTEMPTED_JOBS_KEY))[ATTEMPTED_JOBS_KEY];
        return Array.isArray(value) ? value : [];
    },

    saveAttemptedJobs(jobs) {
        return writeJob(() => chrome.storage.local.set({ [ATTEMPTED_JOBS_KEY]: jobs }));
    },

    clearAttemptedJobs() {
        return writeJob(() => chrome.storage.local.remove(ATTEMPTED_JOBS_KEY));
    },
};
