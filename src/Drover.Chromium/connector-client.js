const REFRESH_MARGIN_MS = 120_000;
const NETWORK_TIMEOUT_MS = 29_000;
// The Python server stores browser connectors with platform "browser" and restricts browser state and jobs by it.
export const BROWSER_PLATFORM = "browser";

export class ConnectorError extends Error {
    constructor(message, code = "refused") {
        super(message);
        this.name = "ConnectorError";
        this.code = code;
    }
}

export class ConnectorClient {
    #credential;
    #accessToken;
    #accessExpiresAt = 0;
    #refreshing;
    #generation = 0;
    #credentialWrites = Promise.resolve();

    constructor({ fetcher = fetch, storage, now = Date.now }) {
        this.fetcher = fetcher.bind(globalThis);
        this.storage = storage;
        this.now = now;
    }

    get paired() {
        return Boolean(this.#credential);
    }

    get credential() {
        if (!this.#credential) {
            return null;
        }

        const { refreshToken: _, ...publicCredential } = this.#credential;
        return publicCredential;
    }

    async load() {
        this.#credential = await this.storage.loadCredential();
        return this.credential;
    }

    async pair({ origin, code, name, version }) {
        const generation = ++this.#generation;
        const checkedOrigin = checkOrigin(origin);
        const response = await this.fetcher(`${checkedOrigin}/api/connector/pair`, {
            method: "POST",
            redirect: "error",
            credentials: "omit",
            cache: "no-store",
            signal: AbortSignal.timeout(NETWORK_TIMEOUT_MS),
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ code: pairingCode(checkedOrigin, code), name: cleanName(name), platform: BROWSER_PLATFORM, version }),
        });

        if (!response.ok) {
            throw new ConnectorError(await responseProblem(response, pairingSentence(response.status)));
        }

        const paired = await readJson(response, "The server's answer was not what pairing returns.");
        requireTokenResponse(paired);
        if (generation !== this.#generation) {
            throw new ConnectorError("The browser connection changed while pairing.", "changed");
        }
        const credential = {
            origin: checkedOrigin,
            refreshToken: paired.refreshToken,
            connectorId: paired.connectorId,
            connectorName: paired.connectorName,
            accountName: paired.accountName,
            spaceName: paired.spaceName,
        };
        await this.#writeCredential(generation, credential);
        if (generation !== this.#generation) {
            throw new ConnectorError("The browser connection changed while pairing.", "changed");
        }
        this.#credential = credential;
        this.#accessToken = paired.accessToken;
        this.#accessExpiresAt = this.now() + paired.expiresIn * 1000;
        return this.credential;
    }

    async sendState(browserEnabled) {
        const response = await this.#send("/api/connector/state", {
            method: "PUT",
            body: {
                folders: [],
                agents: [],
                version: globalThis.chrome?.runtime?.getManifest?.().version ?? "development",
                allowRoutines: false,
                allowShared: false,
                screen: null,
                browserEnabled,
            },
        });

        if (!response.ok) {
            throw new ConnectorError(await responseProblem(response, `The server refused this browser's state (${response.status}).`));
        }
    }

    async claim(signal) {
        const response = await this.#send("/api/connector/jobs/claim", { method: "POST", signal });
        if (response.status === 204) {
            return null;
        }
        if (!response.ok) {
            throw new ConnectorError(`The server refused a browser job (${response.status}).`);
        }
        return readJson(response, "The server's answer was not a browser job.");
    }

    async heartbeatOutcome(job, signal) {
        const response = await this.#send(`/api/connector/jobs/${encodeURIComponent(job.id)}/heartbeat`, {
            method: "POST",
            body: { claimId: job.claimId },
            signal,
        });
        if (response.ok) {
            const result = await readJson(response, "The server's heartbeat answer was invalid.");
            return { state: result.cancel === false ? "continue" : "cancelled" };
        }
        if (isTerminal(response.status)) {
            return { state: "terminal", status: response.status };
        }
        return { state: isRetryable(response.status) ? "retryable" : "failed", status: response.status };
    }

    async resultOutcome(job, result, isError = false, picture = null, signal) {
        const response = await this.#send(`/api/connector/jobs/${encodeURIComponent(job.id)}/result`, {
            method: "POST",
            body: { claimId: job.claimId, result, isError, picture },
            signal,
        });
        if (response.ok) {
            return { state: "delivered", status: response.status };
        }
        if (isTerminal(response.status)) {
            return { state: "terminal", status: response.status };
        }
        if (isRetryable(response.status)) {
            return { state: "retryable", status: response.status };
        }
        return { state: "refused", status: response.status };
    }

    async result(job, result, isError = false, picture = null, signal) {
        return (await this.resultOutcome(job, result, isError, picture, signal)).state === "delivered";
    }

    // For the person's own chat. It is one try with the token at hand, and the answer is not looked at: a picture is
    // never a reason to renew the pairing of this browser or to forget it.
    async sendFrame(job, picture, signal) {
        if (!this.#credential || !this.#accessToken || this.now() >= this.#accessExpiresAt) return;
        await this.fetcher(`${this.#credential.origin}/api/connector/jobs/${encodeURIComponent(job.id)}/frame`,
            requestOptions({ method: "POST", body: { claimId: job.claimId, picture }, signal }, this.#accessToken));
    }

    async disconnect() {
        try {
            if (this.#credential) {
                const result = await this.#send("/api/connector", { method: "DELETE" });
                if (!result.ok) throw new ConnectorError("The server could not remove this browser.");
            }
        } finally {
            await this.forget();
        }
    }

    async forget() {
        const generation = ++this.#generation;
        this.#credential = null;
        this.#accessToken = null;
        this.#accessExpiresAt = 0;
        await this.#writeCredential(generation, null);
    }

    async #refresh() {
        if (this.#refreshing) {
            return this.#refreshing;
        }

        this.#refreshing = this.#refreshNow();
        try {
            await this.#refreshing;
        } finally {
            this.#refreshing = null;
        }
    }

    async #refreshNow() {
        if (!this.#credential) {
            throw new ConnectorError("This browser is not paired.", "removed");
        }

        const credential = this.#credential;
        const generation = this.#generation;
        const response = await this.fetcher(`${credential.origin}/api/connector/refresh`, {
            method: "POST",
            redirect: "error",
            credentials: "omit",
            cache: "no-store",
            signal: AbortSignal.timeout(NETWORK_TIMEOUT_MS),
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ refreshToken: credential.refreshToken }),
        });

        this.#checkGeneration(generation, credential);

        if (response.status === 401) {
            await this.forget();
            throw new ConnectorError("This browser was removed in DroverHand.", "removed");
        }
        if (!response.ok) {
            throw new ConnectorError(`The server could not renew this browser (${response.status}).`, "network");
        }

        const refreshed = await readJson(response, "The server's refresh answer was invalid.");
        this.#checkGeneration(generation, credential);
        requireTokenResponse(refreshed);
        // The server permits the previous refresh token to retry until the new access token is used.
        // Save the replacement before using that access token so a lost reply or worker suspension
        // cannot leave the old token in storage after the server has confirmed the rotation.
        const renewed = { ...credential, refreshToken: refreshed.refreshToken };
        await this.#writeCredential(generation, renewed);
        this.#checkGeneration(generation, credential);
        this.#credential = renewed;
        this.#accessToken = refreshed.accessToken;
        this.#accessExpiresAt = this.now() + refreshed.expiresIn * 1000;
    }

    #checkGeneration(generation, credential = this.#credential) {
        if (generation !== this.#generation || credential !== this.#credential) {
            throw new ConnectorError("The browser connection changed during the request.", "changed");
        }
    }

    async #send(path, options) {
        const generation = this.#generation;
        if (!this.#credential) {
            throw new ConnectorError("This browser is not paired.", "removed");
        }
        if (!this.#accessToken || this.now() >= this.#accessExpiresAt - REFRESH_MARGIN_MS) {
            await this.#refresh();
        }

        for (let attempt = 0; attempt < 2; attempt++) {
            this.#checkGeneration(generation);
            const response = await this.fetcher(`${this.#credential.origin}${path}`, requestOptions(options, this.#accessToken));
            this.#checkGeneration(generation);
            if (response.status !== 401) {
                return response;
            }
            if (attempt === 1) {
                await this.forget();
                throw new ConnectorError("This browser was removed in DroverHand.", "removed");
            }
            await this.#refresh();
        }

        throw new ConnectorError("This browser was removed in DroverHand.", "removed");
    }

    async #writeCredential(generation, credential) {
        const before = this.#credentialWrites.catch(() => undefined);
        this.#credentialWrites = before.then(async () => {
            if (generation !== this.#generation) {
                return;
            }
            if (credential) {
                await this.storage.saveCredential(credential);
            } else {
                await this.storage.deleteCredential();
            }
        });
        await this.#credentialWrites;
    }
}

export function pairingCode(origin, value) {
    const input = value.trim();
    if (!input.startsWith("drover-connector")) return input.toUpperCase();
    const command = pairingCommand(input);
    if (!command || checkOrigin(command.address) !== origin) {
        throw new ConnectorError("The pairing command must match the server address you entered.");
    }
    return command.code.toUpperCase();
}

// The whole command from Add a computer, or null.
export function pairingCommand(value) {
    const match = /^drover-connector\s+(\S+)\s+([A-Z0-9-]+)$/iu.exec(value.trim());
    return match && { address: match[1], code: match[2] };
}

// The site access this browser needs to reach its server, and on some browsers to work on shared pages.
export function permissionOrigins(origin, everyPage) {
    const { protocol, hostname } = new URL(origin);
    return everyPage ? ["https://*/*", "http://*/*"] : [`${protocol}//${hostname}/*`];
}

function isTerminal(status) {
    return status === 404 || status === 409 || status === 410;
}

function isRetryable(status) {
    return status === 408 || status === 425 || status === 429 || status >= 500;
}

export function checkOrigin(value) {
    let origin;
    try {
        const parsed = new URL(String(value).trim());
        if (parsed.username || parsed.password || (parsed.protocol !== "https:" && parsed.protocol !== "http:")) {
            throw new Error();
        }
        if (parsed.protocol === "http:" && !isLoopback(parsed.hostname)) {
            throw new ConnectorError("The server address must use https. Plain http works only on this device.");
        }
        origin = parsed.origin;
    } catch (error) {
        if (error instanceof ConnectorError) {
            throw error;
        }
        throw new ConnectorError("Enter a server address such as https://drover.example.");
    }
    return origin;
}

function requestOptions(options, accessToken) {
    const request = {
        method: options.method,
        redirect: "error",
        credentials: "omit",
        cache: "no-store",
        signal: options.signal
            ? AbortSignal.any([options.signal, AbortSignal.timeout(NETWORK_TIMEOUT_MS)])
            : AbortSignal.timeout(NETWORK_TIMEOUT_MS),
        headers: { authorization: `Bearer ${accessToken}` },
    };
    if (options.body !== undefined) {
        request.headers["content-type"] = "application/json";
        request.body = JSON.stringify(options.body);
    }
    return request;
}

function cleanName(value) {
    const name = String(value).replace(/[\u0000-\u001f\u007f]/gu, " ").replace(/\s+/gu, " ").trim().slice(0, 64);
    if (!name) {
        throw new ConnectorError("Give this browser a name.");
    }
    return name;
}

function isLoopback(hostname) {
    const host = hostname.toLowerCase().replace(/^\[|\]$/gu, "");
    return host === "localhost" || host === "::1" || host === "0:0:0:0:0:0:0:1" || /^127(?:\.\d{1,3}){3}$/u.test(host);
}

function requireTokenResponse(value) {
    if (!value || typeof value.accessToken !== "string" || typeof value.refreshToken !== "string"
        || !Number.isFinite(value.expiresIn) || value.expiresIn <= 0) {
        throw new ConnectorError("The server's token answer was invalid.");
    }
}

async function readJson(response, sentence) {
    try {
        return await response.json();
    } catch {
        throw new ConnectorError(sentence);
    }
}

async function responseProblem(response, fallback) {
    if (!["application/problem+json", "application/json"].includes(response.headers.get("content-type")?.split(";", 1)[0])) {
        return fallback;
    }
    try {
        const value = await response.json();
        return typeof value.title === "string" && value.title ? value.title : fallback;
    } catch {
        return fallback;
    }
}

function pairingSentence(status) {
    if (status === 401) {
        return "That code is wrong or has expired. Add the browser again in DroverHand for a new one.";
    }
    if (status === 429) {
        return "Too many tries. Wait a minute, then try again.";
    }
    return `The server refused to pair this browser (${status}).`;
}
